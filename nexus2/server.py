import json
import logging
import mimetypes
import re
import secrets
import socketserver
import ssl
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from . import __version__
from .api_gateway import FileDownload, GatewayStream
from .core import DEFAULT_COST_POLICY, REQUEST_ID, Problem, bounded, encode, identifier, uid
from .decision_engine import DECISION_LEVELS, catalog_decision_models
from .finance import policy_summary

WEB = Path(__file__).parent / "web"
ASSETS = {"/": "index.html", "/app.js": "app.js", "/style.css": "style.css"}
LOG = logging.getLogger("nexus2")
MAX_REQUEST = 512_000


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def setup(self):
        self.request.settimeout(15)
        super().setup()

    def address_string(self):
        return "local"

    def log_message(self, format, *args):
        return

    def headers_for(self, status, content_type, length=None, *, external=False):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        if REQUEST_ID.get():
            self.send_header("X-Request-ID", REQUEST_ID.get())
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        if external:
            cors = getattr(self.server, "cors_origin", None)
            if cors:
                self.send_header("Access-Control-Allow-Origin", cors)
                self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        else:
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Security-Policy",
                             "default-src 'self'; img-src 'self'; style-src 'self'; script-src 'self'; "
                             "connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
        if length is not None:
            self.send_header("Content-Length", str(length))

    def send_json(self, status, data, *, external=False):
        raw = encode(data).encode()
        self.headers_for(status, "application/json; charset=utf-8", len(raw), external=external)
        self.end_headers()
        self.wfile.write(raw)

    @staticmethod
    def invalid_json_constant(_):
        raise ValueError("Invalid JSON constant")

    def body(self, *, allow_empty=False):
        if self.headers.get("Transfer-Encoding"):
            raise Problem(400, "encoding", "Envie uma requisição com tamanho explícito.")
        size = self.headers.get("Content-Length", "")
        if allow_empty and (not size or size == "0"):
            return {}
        if self.headers.get_content_type() != "application/json":
            raise Problem(415, "content_type", "Envie application/json.")
        if not re.fullmatch(r"[0-9]{1,8}", size) or not 0 < int(size) <= MAX_REQUEST:
            raise Problem(413, "size", "O tamanho da requisição excede o limite.")
        try:
            value = json.loads(self.rfile.read(int(size)), parse_constant=self.invalid_json_constant)
        except (ValueError, UnicodeError, RecursionError):
            raise Problem(400, "json", "JSON inválido.") from None
        if not isinstance(value, dict):
            raise Problem(400, "json", "A requisição deve ser um objeto JSON.")
        return value

    def authorize(self, session=False):
        host = self.headers.get("Host")
        if host not in self.server.hosts:
            raise Problem(403, "host", "Endereço local não autorizado.")
        origin = self.headers.get("Origin")
        scheme = "https://" if getattr(self.server, "tls_enabled", False) else "http://"
        if origin and origin != scheme + host:
            raise Problem(403, "origin", "Origem não autorizada.")
        if self.headers.get("Sec-Fetch-Site") not in (None, "same-origin", "none"):
            raise Problem(403, "origin", "Origem não autorizada.")
        if session:
            token = self.headers.get("X-Nexus-Session", "")
            if not secrets.compare_digest(token.encode("utf-8"), self.server.session.encode()):
                raise Problem(403, "session", "Sessão local ausente ou expirada.")

    def authorize_external_host(self):
        host = self.headers.get("Host")
        allow_remote = getattr(self.server, "allow_remote", False)
        if not allow_remote and host not in self.server.hosts:
            raise Problem(403, "host", "Endereço local não autorizado.")

    @staticmethod
    def is_external_path(path):
        return path == "/health" or path.startswith("/v1/") or path.startswith("/api/v1/")

    def do_GET(self):
        self.serve_request("GET")

    def do_POST(self):
        self.serve_request("POST")

    def do_OPTIONS(self):
        parsed = urlsplit(self.path)
        cors = getattr(self.server, "cors_origin", None)
        if cors and self.is_external_path(parsed.path):
            self.headers_for(204, "text/plain; charset=utf-8", 0, external=True)
            self.end_headers()
            return
        self.send_json(405, {"error": {"code": "method_not_allowed", "message": "Método não permitido."}})

    def serve_request(self, method):
        request_id = uid()
        scope = REQUEST_ID.set(request_id)
        started = time.monotonic()
        streaming = False
        external = False
        try:
            parsed = urlsplit(self.path)
            if parsed.scheme or parsed.netloc or len(self.path) > 2000:
                raise Problem(400, "url", "Caminho inválido.")
            path = parsed.path
            external = self.is_external_path(path)
            if external:
                self.authorize_external_host()
                result = self.route_external(method, path, parse_qs(parsed.query, max_num_fields=16))
                if isinstance(result, GatewayStream):
                    streaming = True
                    self.close_connection = True
                    self.headers_for(200, "text/event-stream; charset=utf-8", external=True)
                    self.send_header("Connection", "close")
                    self.send_header("X-Accel-Buffering", "no")
                    self.end_headers()

                    def write_chunk(chunk_text):
                        self.wfile.write(chunk_text.encode("utf-8"))
                        self.wfile.flush()

                    result.generator(write_chunk)
                elif isinstance(result, FileDownload):
                    self.headers_for(200, result.content_type, len(result.data), external=True)
                    safe_name = re.sub(r'[^A-Za-z0-9._-]', '_', result.filename)[:120] or "download"
                    self.send_header("Content-Disposition", f'attachment; filename="{safe_name}"')
                    self.end_headers()
                    self.wfile.write(result.data)
                else:
                    self.send_json(200, result, external=True)
                return

            self.authorize(path.startswith("/api/") and path != "/api/session")
            if method == "GET" and path in ASSETS:
                file = WEB / ASSETS[path]
                raw = file.read_bytes()
                kind = mimetypes.guess_type(file)[0] or "application/octet-stream"
                self.headers_for(200, kind + "; charset=utf-8", len(raw))
                self.end_headers()
                self.wfile.write(raw)
                return
            if not path.startswith("/api/"):
                raise Problem(404, "not_found", "Recurso não encontrado.")
            if method == "GET" and path == "/api/session":
                self.send_json(200, {"session": self.server.session})
                return
            pieces = [unquote(part, errors="strict") for part in path.removeprefix("/api/").split("/")]
            query = parse_qs(parsed.query, max_num_fields=12)
            data = self.body() if method == "POST" else {}
            result = self.route(method, pieces, query, data)
            if isinstance(result, Stream):
                streaming = True
                self.close_connection = True
                try:
                    self.headers_for(200, "text/event-stream; charset=utf-8")
                    self.send_header("Connection", "close")
                    self.send_header("X-Accel-Buffering", "no")
                    self.end_headers()
                except OSError:
                    result.app.chat_cancel(result.project, result.chat)
                result.app.generate_chat(result.project, result.chat, result.prepared, self.emit)
            elif isinstance(result, FileDownload):
                self.headers_for(200, result.content_type, len(result.data))
                safe_name = re.sub(r'[^A-Za-z0-9._-]', '_', result.filename)[:120] or "download"
                self.send_header("Content-Disposition", f'attachment; filename="{safe_name}"')
                self.end_headers()
                self.wfile.write(result.data)
            elif isinstance(result, bytes):
                self.headers_for(200, "application/zip", len(result))
                self.send_header("Content-Disposition", 'attachment; filename="nexus-project.zip"')
                self.end_headers()
                self.wfile.write(result)
            else:
                self.send_json(200, result)
        except Problem as error:
            LOG.info("request=%s status=%s code=%s origin=%s rule=%s elapsed_ms=%.1f",
                     request_id, error.status, error.code, error.origin, error.rule,
                     (time.monotonic() - started) * 1000)
            if not streaming:
                self.close_connection = True
                self.send_json(error.status, {"error": error.public()}, external=external)
        except (UnicodeError, ValueError):
            if not streaming:
                self.close_connection = True
                self.send_json(400, {"error": {"code": "input", "message": "Parâmetro inválido."}}, external=external)
        except OSError:
            self.close_connection = True
        except Exception as error:
            LOG.error("Falha interna da API (%s)", type(error).__name__)
            self.close_connection = True
            if not streaming:
                self.send_json(500, {"error": {"code": "internal", "message": "Falha interna do NEXUS."}}, external=external)
        finally:
            REQUEST_ID.reset(scope)

    def emit(self, event, data):
        self.wfile.write(f"event: {event}\ndata: {encode(data)}\n\n".encode())
        self.wfile.flush()

    def route_external(self, method, path, query):
        app = self.server.app
        api = app.api_gateway
        get = method == "GET"
        if get and path == "/health":
            return {"ok": True, "status": "healthy", "version": __version__, "service": "nexus-2.0"}
        if get and path == "/api/v1/openapi.json":
            return api.openapi_spec()
        ctx = app.api_keys.authenticate(self.headers.get("Authorization"))
        if path.startswith("/v1/"):
            parts = [unquote(part, errors="strict") for part in path.removeprefix("/v1/").split("/")]
            match parts:
                case ["models"] if get:
                    return api.list_models(ctx)
                case ["chat", "completions"] if not get:
                    return api.chat_completions(ctx, self.body())
                case ["responses"] if not get:
                    return api.responses(ctx, self.body())
                case _:
                    raise Problem(404, "not_found", "Endpoint /v1 não encontrado.")
        parts = [unquote(part, errors="strict") for part in path.removeprefix("/api/v1/").split("/")]
        match parts:
            case ["agents"] if get:
                return api.list_agents(ctx)
            case ["teams"] if get:
                return api.list_teams(ctx, query.get("project", [None])[0])
            case ["projects"] if get:
                return api.list_projects(ctx)
            case ["executions"] if not get:
                return api.create_execution(ctx, self.body())
            case ["executions", run_id] if get:
                return api.get_execution(ctx, run_id)
            case ["executions", run_id, "cancel"] if not get:
                self.body(allow_empty=True)
                return api.cancel_execution(ctx, run_id)
            case ["executions", run_id, "artifacts"] if get:
                return api.execution_artifacts(ctx, run_id)
            case ["executions", run_id, "export"] if get:
                return api.export_execution(ctx, run_id)
            case ["artifacts", artifact_id, "download"] if get:
                return api.download_artifact(ctx, artifact_id)
            case ["usage"] if get:
                return api.usage(ctx, query)
            case ["quotas"] if get:
                return api.quotas(ctx)
            case _:
                raise Problem(404, "not_found", "Endpoint /api/v1 não encontrado.")

    def route(self, method, parts, query, data):
        app = self.server.app
        gw, ws, agents = app.gateway, app.workspace, app.agents
        get = method == "GET"
        match parts:
            case ["health"] if get:
                return {"ok": True, "version": __version__}
            case ["usage"] if get:
                days = bounded(int(query.get("days", ["30"])[0]), 1, 365, "Dias")
                project = query.get("project", [None])[0]
                return app.telemetry.usage_summary(project=project, days=days)
            case ["quotas"] if get:
                return app.quotas.status()
            case ["decision-models"] if get:
                return {"levels": list(DECISION_LEVELS), "models": catalog_decision_models()}
            case ["keys"]:
                return {"items": app.api_keys.list()} if get else app.api_keys.create(data)
            case ["keys", key_id]:
                if get:
                    return app.api_keys.get(key_id)
                action = data.get("action")
                if action == "revoke":
                    return app.api_keys.revoke(key_id)
                if action == "rotate":
                    return app.api_keys.rotate(key_id)
                if action == "delete":
                    return app.api_keys.delete(key_id)
                raise Problem(400, "action", "Ação de chave de API inválida.")
            case ["settings"]:
                if not get and data.get("action") == "reset_safe_cost_policy":
                    settings = app.store.settings({"cost_policy": dict(DEFAULT_COST_POLICY)})
                else:
                    settings = app.store.settings(None if get else data)
                if not get:
                    agents.wake.set()
                return settings | {"effective_cost_policy": policy_summary(settings["cost_policy"])}
            case ["providers"] if get:
                from .gateway import PRESETS
                providers = gw.providers()
                for provider in providers:
                    if provider["status"]:
                        provider["status"] = json.loads(provider["status"])
                    if provider["billing"]:
                        provider["billing"] = json.loads(provider["billing"])
                    provider.pop("revision")
                settings = app.store.settings()
                return {"presets": PRESETS, "providers": providers, "strict_free": settings["strict_free"],
                        "cost_policy": settings["cost_policy"],
                        "effective_cost_policy": policy_summary(settings["cost_policy"])}
            case ["providers", key] if not get:
                if data.get("action") == "delete":
                    return gw.delete(key)
                gw.put(key, data)
                return {"id": key}
            case ["providers", key, "refresh"] if not get:
                gw.refresh(key)
                return {"queued": True}
            case ["providers", key, "models"] if not get:
                gw.manual(key, data.get("id"), data)
                return {"saved": True}
            case ["providers", key, "models", model, "probe"] if not get:
                return app.probe.run(data.get("project", "personal"), key, model, data)
            case ["providers", key, "models", model]:
                if get:
                    provider, _, row = gw.snapshot(key, model)
                    return gw.model_view(provider, row)
                return gw.edit_model(key, model, data)
            case ["models"] if get:
                provider = query.get("provider", [""])[0]
                search = query.get("q", [""])[0].lower()
                visibility = query.get("visibility", ["all"])[0]
                capabilities = {item for item in query.get("cap", []) if item}
                cost = query.get("cost", [""])[0]
                manual = query.get("manual", [""])[0]
                availability = query.get("availability", [""])[0]
                purpose = query.get("purpose", [""])[0]
                if purpose not in {"", "manual", "automatic", "probe", "decision"}:
                    raise Problem(400, "purpose", "Operação de elegibilidade inválida.")
                tested = query.get("tested", [""])[0]
                offset = bounded(int(query.get("offset", ["0"])[0]), 0, 300000, "Posição")
                limit = bounded(int(query.get("limit", ["150"])[0]), 1, 150, "Tamanho da página")
                rows = [row for row in gw.model_list(provider)
                        if (visibility == "all" or bool(row["hidden"]) == (visibility == "hidden"))
                        and capabilities.issubset(row["caps"])
                        and (not cost or row["effective_cost"] == cost)
                        and (not manual or (row.get("manual_cost") or "automatic") == manual)
                        and (not availability or (row["operations"].get(purpose, {}).get("allowed", False)
                             if purpose else row["allowed"]) == (availability == "allowed"))
                        and (not tested or bool(row.get("tested")) == (tested == "yes"))
                        and (not search or search in (row["id"] + " " + row["label"]).lower())]
                return {"items": rows[offset:offset + limit], "total": len(rows)}
            case ["agents"] if get:
                from .agents import ROLES
                from .workspace import DEFINITIONS
                return {"profiles": list(agents.catalog().values()), "tools": {key: value[0] for key, value in DEFINITIONS.items()},
                        "templates": [{"id": key, "label": name, "instructions": instructions, "tools": tools}
                                      for key, (name, instructions, tools) in ROLES.items()]}
            case ["agents", key] if not get:
                if "action" in data:
                    return agents.manage(key, data)
                return agents.save(key, data)
            case ["teams"]:
                project = query.get("project", [None])[0]
                return agents.teams.list(project) if get else agents.teams.save(data)
            case ["teams", "import"] if not get:
                return agents.import_team(data)
            case ["teams", key, "export"] if get:
                return agents.export_team(key)
            case ["teams", key]:
                if get:
                    return agents.teams.get(key)
                return agents.teams.manage(key, data) if "action" in data else agents.teams.save(data, key)
            case ["runs"] if get:
                offset = bounded(int(query.get("offset", ["0"])[0]), 0, 1000000, "Posição")
                return agents.list(query.get("project", [None])[0], offset, query.get("active") == ["1"])
            case ["search", "chats"] if get:
                return app.search_chats(query.get("q", [""])[0])
            case ["trash"]:
                return app.trash() if get else app.change_trash(data.get("action"), data.get("kind"), data.get("id"))
            case ["projects"]:
                return ws.projects() if get else ws.add_project(data)
            case ["projects", project]:
                if get:
                    return app.store.project(project)
                if data.get("action") == "delete":
                    return app.delete_project(project)
                return ws.configure(project, data)
            case ["projects", project, "files"]:
                if get:
                    path = query.get("path", [None])[0]
                    return ws.read(project, path) if path else ws.files(project)
                if "action" in data:
                    return ws.manage_file(project, data)
                return ws.write(project, data.get("path"), data.get("content"), data.get("revision"))
            case ["projects", project, "directories"] if not get:
                return ws.create_directory(project, data.get("path"))
            case ["projects", project, "tree"] if get:
                return ws.tree(project)
            case ["projects", project, "artifacts"] if get:
                return {"items": ws.artifacts.list_project(project), "manifest": ws.artifacts.manifest(project)}
            case ["projects", project, "artifacts", artifact_id] if get:
                return ws.artifacts.get(artifact_id, project=project, include_content=True, include_history=True)
            case ["projects", project, "artifacts", artifact_id, "download"] if get:
                filename, mime, raw, _ = ws.artifacts.download(artifact_id, project=project)
                return FileDownload(raw, mime, filename)
            case ["projects", project, "notes"]:
                if get:
                    return ws.notes(project)
                if data.get("action") == "clear":
                    return ws.delete_notes(project)
                if data.get("action") == "delete":
                    return ws.delete_notes(project, identifier(data.get("id")))
                return ws.save_note(project, data)
            case ["projects", project, "export"] if get:
                return ws.export(project, full=query.get("full") == ["1"])
            case ["projects", project, "runs"]:
                if get:
                    offset = bounded(int(query.get("offset", ["0"])[0]), 0, 1000000, "Posição")
                    return agents.list(project, offset)
                return agents.delete_history(project) if data.get("action") == "clear" else agents.create(project, data)
            case ["projects", project, "runs", key]:
                if get:
                    return agents.get(project, key)
                if data.get("action") == "delete":
                    return agents.delete_history(project, key)
                if data.get("action") == "delete_result":
                    return agents.delete_history(project, key, result_only=True)
                return agents.control(project, key, data.get("action"))
            case ["projects", project, "runs", key, "export"] if get:
                return agents.export_run(project, key)
            case ["projects", project, "tasks"] if get:
                return agents.tasks(project)
            case ["projects", project, "runs", key, "tasks", task]:
                if get:
                    return agents.inspect(project, key, task)
                if data.get("action") == "delete":
                    return agents.delete_history(project, key, task)
                return agents.control_task(project, key, task, data)
            case ["projects", project, "chats"]:
                if get:
                    offset = bounded(int(query.get("offset", ["0"])[0]), 0, 1000000, "Posição")
                    return app.chat_list(project, query.get("archived") == ["1"], offset)
                if data.get("action") == "clear":
                    return app.delete_chats(project)
                if data.get("action") == "delete":
                    return app.delete_chats(project, data.get("ids", []))
                return app.chat_create(project, data)
            case ["projects", project, "chats", chat]:
                if get:
                    before = query.get("before", [None])[0]
                    return app.chat_info(project, chat, int(before) if before else None)
                return app.edit_chat(project, chat, data)
            case ["projects", project, "chats", chat, "messages", message] if not get:
                return app.edit_message(project, chat, bounded(int(message), 1, 2**63-1, "Mensagem"), data)
            case ["projects", project, "chats", chat, "cancel"] if not get:
                return app.chat_cancel(project, chat)
            case ["projects", project, "chats", chat, "generate"] if not get:
                return Stream(app, project, chat, app.prepare_chat(project, chat, data))
            case _:
                raise Problem(404, "not_found", "Recurso não encontrado.")


class Stream:
    def __init__(self, app, project, chat, prepared):
        self.app, self.project, self.chat, self.prepared = app, project, chat, prepared


class ServerLimits(socketserver.ThreadingMixIn):
    daemon_threads = True
    request_queue_size = 32

    def configure(self, app, hosts, *, allow_remote=False, cors_origin=None, tls_enabled=False):
        self.app, self.hosts = app, hosts
        self.allow_remote = allow_remote
        self.cors_origin = cors_origin
        self.tls_enabled = tls_enabled
        self.session = secrets.token_urlsafe(32)
        self.clients = threading.BoundedSemaphore(40)

    def process_request(self, request, client_address):
        if not self.clients.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.clients.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.clients.release()


class Server(ServerLimits, HTTPServer):
    def __init__(self, app, port=8765, *, host="127.0.0.1", allow_remote=False,
                 tls_cert=None, tls_key=None, cors_origin=None):
        is_loopback = host in {"127.0.0.1", "localhost", "::1"}
        if not is_loopback and not allow_remote:
            raise Problem(403, "remote_disabled",
                          "Acesso remoto exige configuração explícita (--allow-remote com TLS).")
        if not is_loopback and not (tls_cert and tls_key):
            raise Problem(403, "remote_tls_required",
                          "Acesso remoto exige certificado e chave TLS (--tls-cert e --tls-key).")
        super().__init__((host, port), Handler)
        port = self.server_address[1]
        hosts = {f"127.0.0.1:{port}", f"localhost:{port}", f"{host}:{port}"}
        tls_enabled = False
        if tls_cert and tls_key:
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.minimum_version = ssl.TLSVersion.TLSv1_2
            ctx.load_cert_chain(certfile=str(tls_cert), keyfile=str(tls_key))
            self.socket = ctx.wrap_socket(self.socket, server_side=True)
            tls_enabled = True
        self.configure(app, hosts, allow_remote=allow_remote, cors_origin=cors_origin, tls_enabled=tls_enabled)
