import http.client
import ipaddress
import json
import logging
import re
import socket
import ssl
import threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import copy_context
from datetime import timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlencode, urlsplit

from .api_policy import APIPolicyManager, LIMITS
from .core import REQUEST_ID, Cancel, Problem, bounded, encode, field, flag, identifier, redact, uid
from .finance import (CATALOG_TTL, COSTS, GROQ_PRICES, LOCAL, MODEL_FIELDS, MODEL_JOINS, OVERRIDES,
                      billing_context, classify, decision, evidence, groq_prices, identify, local_route, prices,
                      verified_cost)
from .model_capabilities import DECIDERS, capabilities, reasoning_options

# label, API base, discovery documentation
PRESETS = {
    "openrouter": ("OpenRouter", "https://openrouter.ai/api/v1", "https://openrouter.ai/docs/api/api-reference/models/get-models"),
    "groq": ("Groq", "https://api.groq.com/openai/v1", "https://console.groq.com/docs/models"),
    "nvidia": ("NVIDIA NIM", "https://integrate.api.nvidia.com/v1", "https://docs.api.nvidia.com/nim/reference/models-1"),
    "gemini": ("Google Gemini", "https://generativelanguage.googleapis.com/v1beta/openai", "https://ai.google.dev/api/models"),
    "openai": ("OpenAI", "https://api.openai.com/v1", "https://platform.openai.com/docs/api-reference/models/list"),
    "anthropic": ("Anthropic", "https://api.anthropic.com/v1", "https://platform.claude.com/docs/en/api/models/list"),
    "deepseek": ("DeepSeek", "https://api.deepseek.com/v1", "https://api-docs.deepseek.com/api/list-models"),
    "minimax": ("MiniMax", "https://api.minimax.io/v1", "https://platform.minimax.io/docs/api-reference/text-openai-api"),
    "kimi": ("Kimi", "https://api.moonshot.ai/v1", "https://platform.moonshot.ai/docs"),
    "mistral": ("Mistral", "https://api.mistral.ai/v1", "https://docs.mistral.ai/api/endpoint/models"),
    "cerebras": ("Cerebras", "https://api.cerebras.ai/v1", "https://inference-docs.cerebras.ai/api-reference/models/list-models"),
    "together": ("Together AI", "https://api.together.ai/v1", "https://docs.together.ai/docs/inference/openai-compatibility"),
    "huggingface": ("Hugging Face", "https://router.huggingface.co/v1", "https://huggingface.co/docs/inference-providers/en/index"),
    "ollama": ("Ollama", "http://127.0.0.1:11434/v1", "https://docs.ollama.com/api/openai-compatibility"),
    "lmstudio": ("LM Studio", "http://127.0.0.1:1234/v1", "https://lmstudio.ai/docs/developer/openai-compat"),
    "compatible": ("API compatível com OpenAI", "", ""),
    "local": ("Servidor local compatível", "", ""),
}
OFFICIAL_MODELS = {
    "minimax": (
        {"id": "MiniMax-M4", "context_length": 1_000_000, "supported_parameters": ["tools"]},
        {"id": "MiniMax-M4-Highspeed", "context_length": 1_000_000, "supported_parameters": ["tools"]},
        {"id": "MiniMax-M3.1-Flash", "context_length": 1_000_000, "supported_parameters": ["tools"]},
        {"id": "MiniMax-M3", "context_length": 1_000_000, "supported_parameters": ["tools"]},
    ),
}

CAPS = {"chat", "tools", "json", "image", "embedding", "audio", "reasoning", "coding", "decision"}
MAX_BODY = 12_000_000
MODEL_ID = re.compile(r"[A-Za-z0-9@][A-Za-z0-9._/:@+\-]{0,239}\Z")
TLS = ssl.create_default_context()
LOG = logging.getLogger("nexus2.policy")
PROVIDER_STATES = {
    "authentication": "BLOCKED_INVALID_CREDENTIAL", "forbidden": "BLOCKED_PROVIDER_POLICY",
    "payment": "BLOCKED_PAID", "not_found": "BLOCKED_MODEL_UNAVAILABLE", "rate_limit": "BLOCKED_RATE_LIMIT",
    "quota_exhausted": "BLOCKED_RATE_LIMIT", "upstream_input": "BLOCKED_CONFIGURATION",
}


def address(value, kind):
    field(value, 450, "endpoint")
    try:
        url = urlsplit(value)
        host, port = url.hostname, url.port
    except ValueError:
        raise Problem(400, "endpoint", "Endereço do provedor inválido.") from None
    if (not host or url.username is not None or url.query or url.fragment or
            not re.fullmatch(r"[A-Za-z0-9.\-]+|::1", host) or
            not re.fullmatch(r"(?:/[A-Za-z0-9_.-]+)*/?", url.path) or
            any(piece in {".", ".."} for piece in url.path.split("/")) or
            any(not 33 <= ord(char) <= 126 for char in value)):
        raise Problem(400, "endpoint", "Use uma URL sem credenciais, parâmetros, fragmentos ou caminhos relativos.")
    if kind in LOCAL:
        if host not in {"127.0.0.1", "::1", "localhost"} or url.scheme != "http" or not port:
            raise Problem(400, "endpoint_local", "Informe um endpoint HTTP de loopback com porta explícita.")
        host = "127.0.0.1" if host == "localhost" else host
    elif url.scheme != "https" or port not in (None, 443):
        raise Problem(400, "endpoint_https", "Informe um endpoint HTTPS público na porta padrão.")
    path = url.path.rstrip("/")
    if path.endswith(("/chat/completions", "/models", "/messages")):
        raise Problem(400, "endpoint_path", "Informe a URL base da API.")
    while path.endswith("/v1/v1"):
        path = path[:-3]
    if not path and kind in {"compatible", *LOCAL}:
        path = "/v1"
    authority = f"[{host}]" if ":" in host else host
    return f"{url.scheme}://{authority}{f':{port}' if port else ''}{path}"


def retry_after(value):
    if not value:
        return None
    try:
        if value.isascii() and value.isdigit():
            return min(86400, int(value[:10]))
        date = parsedate_to_datetime(value)
        return max(0, min(86400, date.replace(tzinfo=date.tzinfo or timezone.utc).timestamp() - time.time()))
    except (ValueError, OverflowError, TypeError):
        return None


def upstream(status, retry=None, detail=None):
    errors = {
        400: ("upstream_input", "O provedor rejeitou os parâmetros da requisição."),
        401: ("authentication", "O provedor recusou a autenticação (HTTP 401)."),
        402: ("payment", "O provedor exige pagamento ou saldo (HTTP 402)."),
        403: ("forbidden", "O provedor restringiu o acesso (HTTP 403)."),
        404: ("not_found", "O endpoint ou modelo não foi encontrado no provedor (HTTP 404)."),
        408: ("timeout", "O provedor excedeu o tempo de resposta."),
        429: ("rate_limit", "O limite de utilização do provedor foi atingido (HTTP 429)."),
    }
    error = detail.get("error", detail) if isinstance(detail, dict) else {}
    error = error if isinstance(error, dict) else {}
    kinds = {str(error.get("type", "")), str(error.get("code", "")), str(error.get("status", ""))}
    metadata = error.get("metadata")
    budget = isinstance(metadata, dict) and metadata.get("limit_source") == "openrouter_key_limit"
    if (status in {402, 429} and kinds & {"insufficient_quota", "quota_exceeded", "quota_exhausted",
                                        "insufficient_credits"} or status in {402, 403} and budget):
        code, message = "quota_exhausted", "O provedor informou que a cota ou os créditos acabaram."
    elif status in {400, 413} and kinds & {"context_length_exceeded", "context_window_exceeded", "prompt_too_long"}:
        code, message = "context", "O provedor informou que a janela de contexto foi excedida."
    elif status in errors:
        code, message = errors[status]
    elif status >= 500:
        code, message = "upstream_server", f"O servidor do provedor falhou (HTTP {status})."
    else:
        code, message = "upstream_http", f"O provedor retornou HTTP {status}."
    error = Problem(status if 400 <= status <= 599 else 502, code, message, retry=retry,
                    origin="provider", eligibility=PROVIDER_STATES.get(code, "BLOCKED_UNKNOWN"),
                    rule="upstream." + code)
    error.upstream_status = status
    return error


def protocol(message="Resposta incompatível com o protocolo esperado."):
    return Problem(502, "protocol", message, origin="provider",
                   eligibility="BLOCKED_CONFIGURATION", rule="upstream.protocol")


class PublicHTTPS(http.client.HTTPSConnection):
    def connect(self):
        # Resolve once and connect to an already verified IP, retaining TLS hostname validation.
        peers = list(dict.fromkeys(entry[4][0] for entry in
                                  socket.getaddrinfo(self.host, 443, type=socket.SOCK_STREAM)))
        if not peers or any(not (ip := ipaddress.ip_address(peer)).is_global or ip.is_multicast for peer in peers):
            raise Problem(502, "unsafe_address", "O endpoint remoto deve resolver para um endereço público.")
        last = None
        for peer in peers[:3]:
            try:
                sock = socket.create_connection((peer, 443), self.timeout)
            except OSError as error:
                last = error
                continue
            try:
                self.sock = TLS.wrap_socket(sock, server_hostname=self.host)
                return
            except BaseException:
                sock.close()
                raise
        raise last or OSError("connection")


class Transport:
    def __init__(self):
        self.lock = threading.Lock()
        self.pool = defaultdict(list)

    def close(self):
        with self.lock:
            for entries in self.pool.values():
                for _, conn in entries:
                    conn.close()
            self.pool.clear()

    def connection(self, base):
        parsed = urlsplit(base)
        if parsed.scheme == "http":
            return http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=12)
        return PublicHTTPS(parsed.hostname, timeout=12, context=TLS)

    @contextmanager
    def open(self, provider, secret, path, payload, cancel):
        base = provider["base"]
        conn = response = sock = None
        reusable = False
        headers = {"Accept": "application/json" if payload is None else "text/event-stream, application/json"}
        if secret:
            headers["Authorization"] = f"Bearer {secret}"
        if provider["kind"] == "anthropic":
            headers.pop("Authorization", None)
            headers.update({"x-api-key": secret, "anthropic-version": "2023-06-01"})
        if provider["kind"] == "gemini" and payload is None:
            headers.pop("Authorization", None)
            headers["x-goog-api-key"] = secret
        body = None
        if payload is not None:
            body = encode(payload).encode()
            headers["Content-Type"] = "application/json"

        def abort():
            active_socket = sock or (conn.sock if conn else None)
            if active_socket:
                try:
                    active_socket.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

        expired = threading.Event()

        def expire():
            expired.set()
            abort()

        def deadline_check():
            cancel.check()
            if expired.is_set():
                raise Problem(504, "timeout", "O prazo total do provedor foi excedido.", origin="transport")

        timer = threading.Timer(25 if payload is None else 180, expire)
        timer.daemon = True
        timer.start()
        try:
            with cancel.interrupt(abort):
                now = time.monotonic()
                with self.lock:
                    for origin, entries in list(self.pool.items()):
                        active = []
                        for stamp, candidate in entries:
                            if now - stamp < 15:
                                active.append((stamp, candidate))
                            else:
                                candidate.close()
                        if active:
                            self.pool[origin] = active
                        else:
                            del self.pool[origin]
                    if self.pool.get(base):
                        _, conn = self.pool[base].pop()
                conn = conn or self.connection(base)
                if not conn.sock:
                    conn.connect()
                sock = conn.sock
                deadline_check()
                conn.request("GET" if payload is None else "POST", path, body=body, headers=headers)
                response = conn.getresponse()
                if not 200 <= response.status < 300:
                    try:
                        detail = object_json(response.read(8192))
                    except Problem:
                        detail = None
                    raise upstream(response.status, retry_after(response.getheader("Retry-After")), detail)
                yield response
                deadline_check()
                reusable = response.isclosed() and not response.will_close and conn.sock is not None
        except socket.gaierror:
            deadline_check()
            raise Problem(502, "dns", "Não foi possível resolver o DNS do provedor.", origin="transport") from None
        except TimeoutError:
            deadline_check()
            raise Problem(504, "timeout", "O provedor excedeu o tempo de resposta.", origin="transport") from None
        except ssl.SSLError:
            deadline_check()
            raise Problem(502, "tls", "Falha na conexão TLS do provedor.", origin="transport") from None
        except http.client.RemoteDisconnected:
            deadline_check()
            raise Problem(502, "connection", "O provedor encerrou a conexão antes de responder.",
                          origin="transport") from None
        except http.client.HTTPException:
            deadline_check()
            raise protocol() from None
        except Problem:
            deadline_check()
            raise
        except OSError:
            deadline_check()
            raise Problem(502, "connection", "Não foi possível manter a conexão com o provedor.",
                          origin="transport") from None
        finally:
            timer.cancel()
            timer.join()
            if response:
                response.close()
            if conn:
                with self.lock:
                    if reusable and not cancel.event.is_set() and len(self.pool[base]) < 2 and len(self.pool) <= 32:
                        self.pool[base].append((time.monotonic(), conn))
                    else:
                        conn.close()


def object_json(raw):
    try:
        value = json.loads(raw)
        if isinstance(value, dict):
            return value
    except (UnicodeError, ValueError, RecursionError):
        pass
    raise protocol()


def decode_body(response):
    raw = response.read(MAX_BODY + 1)
    if len(raw) > MAX_BODY:
        raise protocol("Resposta do provedor excedeu o tamanho aceito.")
    return object_json(raw)


def events(response, cancel, deadline):
    data = []
    total = 0
    while True:
        cancel.check()
        if time.monotonic() > deadline:
            raise Problem(504, "timeout", "O fluxo do provedor excedeu o prazo.")
        line = response.readline(262145)
        if not line:
            break
        total += len(line)
        if len(line) > 262144 or total > MAX_BODY:
            raise protocol("Fluxo do provedor excedeu o tamanho aceito.")
        if line in (b"\n", b"\r\n"):
            if data:
                yield b"\n".join(data)
                data.clear()
        elif line.startswith(b"data:"):
            data.append(line[5:].lstrip().rstrip(b"\r\n"))
    if data:
        yield b"\n".join(data)


def normalize_model(kind, row):
    if not isinstance(row, dict):
        return None
    model = row.get("id", row.get("model", row.get("name")))
    if kind == "gemini" and isinstance(model, str):
        model = model.removeprefix("models/")
    if not isinstance(model, str) or not MODEL_ID.fullmatch(model):
        return None
    row = row | {"id": model}
    supplied = row.get("supported_parameters")
    supplied = supplied if isinstance(supplied, list) else []
    properties = row.get("capabilities")
    properties = properties if isinstance(properties, dict) else {}
    architecture = row.get("architecture")
    architecture = architecture if isinstance(architecture, dict) else {}
    input_modes = architecture.get("input_modalities")
    output_modes = architecture.get("output_modalities")
    actions = row.get("supportedGenerationMethods")
    actions = actions if isinstance(actions, list) else []
    local_caps = row.get("capabilities")
    local_caps = local_caps if isinstance(local_caps, list) else []
    caps = {"chat"}
    if "embed" in model.lower() or "moderation" in model.lower() or "prompt-guard" in model.lower():
        caps = {"embedding"} if "embed" in model.lower() else set()
    if any(name in model.lower() for name in ("whisper", "orpheus", "tts", "transcri", "dall-e", "rerank")):
        caps = ({"audio"} if any(name in model.lower() for name in ("whisper", "orpheus", "tts", "transcri"))
                else {"image"} if "dall-e" in model.lower() else set())
    if isinstance(output_modes, list) and "decisions" in output_modes:
        caps = {"decision"}
    elif isinstance(output_modes, list) and "text" not in output_modes:
        caps = set()
    endpoints = row.get("endpoints")
    if isinstance(endpoints, list) and endpoints and not any(
            isinstance(endpoint, str) and endpoint.endswith("/chat/completions") for endpoint in endpoints):
        caps.discard("chat")
    if properties.get("completion_chat") is False:
        caps.discard("chat")
    modality = row.get("type")
    if isinstance(modality, str) and modality.lower() in {"embedding", "rerank", "image", "audio", "moderation"}:
        caps = {modality.lower()} & CAPS
    if kind == "gemini" and "generateContent" not in actions:
        caps = {"embedding"} if "embedContent" in actions else set()
    if kind == "ollama" and local_caps and "completion" not in local_caps:
        caps = {"embedding"} if "embedding" in local_caps else set()
    if "chat" in caps:
        if ("tools" in local_caps or "tools" in supplied or properties.get("function_calling") is True
                or kind in {"anthropic", "gemini"}):
            caps.add("tools")
        if "response_format" in supplied or kind == "gemini":
            caps.add("json")
        if (isinstance(input_modes, list) and "image" in input_modes) or properties.get("vision") is True:
            caps.add("image")
        if "reasoning" in supplied or "thinking" in local_caps or properties.get("reasoning") is True:
            caps.add("reasoning")
        if properties.get("coding") is True or "coding" in local_caps:
            caps.add("coding")
    label = row.get("displayName", row.get("display_name", row.get("name", model)))
    label = label if isinstance(label, str) and label else model
    context = row.get("context_length", row.get("context_window", row.get("inputTokenLimit", row.get("max_input_tokens"))))
    context = context if type(context) is int and 0 < context < 100_000_000 else None
    caps, context = capabilities(kind, model, caps, context)
    return {"id": model, "label": label[:200], "caps": sorted(caps), "context": context,
            "output_limit": next((row[key] for key in ("max_completion_tokens", "max_output_tokens", "outputTokenLimit")
                                  if type(row.get(key)) is int and 0 < row[key] < 100_000_000), None),
            "cost": classify(kind, row), "pricing": {key: str(value) for key, value in prices(row).items()},
            "available": row.get("active") is not False}


def message_text(value):
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "".join(block["text"] for block in value if isinstance(block, dict)
                       and block.get("type") in {"text", "output_text"} and isinstance(block.get("text"), str))
    return ""


def usage(value):
    if not isinstance(value, dict):
        return {}
    result = {name: value[name] for name in ("prompt_tokens", "completion_tokens", "total_tokens",
                                          "input_tokens", "output_tokens")
            if type(value.get(name)) is int and value[name] >= 0}
    details = value.get("completion_tokens_details", value.get("output_tokens_details"))
    reasoning = details.get("reasoning_tokens") if isinstance(details, dict) else value.get("reasoning_tokens")
    if type(reasoning) is int and reasoning >= 0:
        result["reasoning_tokens"] = reasoning
    return result


def error_frame(frame):
    error = frame.get("error")
    if error or frame.get("type") == "error":
        error = error if isinstance(error, dict) else {}
        code = error.get("code")
        if type(code) is not int:
            kind = error.get("type", code)
            code = {"authentication_error": 401, "permission_error": 403,
                    "not_found_error": 404, "rate_limit_error": 429, "overloaded_error": 529,
                    "api_error": 502}.get(kind, 502) if isinstance(kind, str) else 502
        kinds = {str(error.get("type", "")), str(error.get("code", ""))}
        if kinds & {"insufficient_quota", "quota_exceeded", "quota_exhausted", "insufficient_credits"}:
            code = 429
        elif kinds & {"context_length_exceeded", "context_window_exceeded", "prompt_too_long"}:
            code = 400
        raise upstream(code, detail=error)


class Completion:
    def __init__(self, model, emit, billed=False):
        self.model, self.emit = model, emit
        self.billed = billed
        self.parts, self.calls, self.usage = [], {}, {}
        self.size = 0
        self.finished = False
        self.finish_reason = None

    def text(self, content):
        if content:
            self.size += len(content)
            if self.size > 300_000:
                raise protocol("A resposta ultrapassou o limite de texto do NEXUS.")
            self.parts.append(content)
            self.emit(content)

    def call(self, index, name="", args="", call_id=""):
        if type(index) is not int or not 0 <= index < 16 or not all(isinstance(x, str) for x in (name, args, call_id)):
            raise protocol("O provedor retornou uma chamada de ferramenta incompatível.")
        call = self.calls.setdefault(index, {"id": call_id or f"call_{index}", "name": "", "args": ""})
        if call_id:
            call["id"] = call_id
        call["name"] += name
        call["args"] += args
        if len(call["name"]) > 120 or len(call["args"]) > 100_000:
            raise protocol("A chamada de ferramenta ultrapassou o limite do NEXUS.")

    def consume(self, frame, native=False):
        error_frame(frame)
        if native:
            event = frame.get("type")
            if event == "message_start":
                info = frame.get("message", {})
                self.model = info.get("model", self.model)
                self.usage.update(usage(info.get("usage")))
            elif event == "content_block_start":
                block = frame.get("content_block", {})
                if block.get("type") == "tool_use":
                    args = block.get("input")
                    self.call(frame.get("index"), block.get("name", ""), encode(args) if args else "", block.get("id", ""))
                elif block.get("type") == "text":
                    self.text(message_text(block.get("text")))
            elif event == "content_block_delta":
                delta = frame.get("delta", {})
                if delta.get("type") == "text_delta":
                    self.text(message_text(delta.get("text")))
                elif delta.get("type") == "input_json_delta":
                    self.call(frame.get("index"), args=delta.get("partial_json", ""))
            elif event == "message_delta":
                self.usage.update(usage(frame.get("usage")))
                stop = frame.get("delta", {}).get("stop_reason")
                if isinstance(stop, str):
                    self.finish_reason = stop[:40]
            elif event == "message_stop":
                self.finished = True
            elif frame.get("content") is not None:  # Non-streaming response.
                self.model = frame.get("model", self.model)
                self.usage.update(usage(frame.get("usage")))
                stop = frame.get("stop_reason")
                if isinstance(stop, str):
                    self.finish_reason = stop[:40]
                for i, block in enumerate(frame["content"]):
                    if block.get("type") == "tool_use":
                        self.call(i, block.get("name", ""), encode(block.get("input", {})), block.get("id", ""))
                self.text(message_text(frame["content"]))
                self.finished = True
            return
        if isinstance(frame.get("model"), str):
            self.model = frame["model"]
        self.usage.update(usage(frame.get("usage")))
        reported = frame.get("usage")
        cost = reported.get("cost") if isinstance(reported, dict) else None
        if self.billed and type(cost) in (int, float) and 0 <= cost < 1e9:
            self.usage["cost"] = cost
        for choice in frame.get("choices", []):
            if choice.get("index", 0) != 0:
                continue
            delta = choice.get("delta") or choice.get("message") or {}
            self.text(message_text(delta.get("content")))
            for i, tool in enumerate(delta.get("tool_calls") or []):
                fn = tool.get("function", {})
                self.call(tool.get("index", i), fn.get("name") or "", fn.get("arguments") or "", tool.get("id") or "")
            stop = choice.get("finish_reason")
            if isinstance(stop, str) and stop:
                if stop == "error":
                    raise protocol("O provedor informou que a geração falhou.")
                self.finish_reason = stop[:40]
                self.finished = True

    def result(self):
        if not self.finished:
            raise Problem(502, "interrupted", "O fluxo terminou antes da confirmação do provedor.")
        answer = "".join(self.parts)
        if not answer.strip() and not self.calls and self.finish_reason not in {"length", "max_tokens"}:
            raise Problem(502, "empty", "O provedor encerrou a geração sem resposta utilizável.")
        return {"text": answer, "calls": [self.calls[i] for i in sorted(self.calls)],
                "model": self.model, "usage": self.usage, "finish_reason": self.finish_reason}


def native_messages(messages):
    system, output = [], []
    for message in messages:
        role = message["role"]
        if role == "system":
            system.append(message["content"])
        elif role == "tool":
            block = {"type": "tool_result", "tool_use_id": message["tool_call_id"], "content": message["content"]}
            if output and output[-1]["role"] == "user" and isinstance(output[-1]["content"], list):
                output[-1]["content"].append(block)
            else:
                output.append({"role": "user", "content": [block]})
        elif message.get("tool_calls"):
            blocks = [{"type": "text", "text": message["content"]}] if message["content"] else []
            for call in message["tool_calls"]:
                blocks.append({"type": "tool_use", "id": call["id"], "name": call["function"]["name"],
                               "input": object_json(call["function"]["arguments"] or "{}")})
            output.append({"role": "assistant", "content": blocks})
        else:
            output.append({"role": role, "content": message["content"]})
    return "\n\n".join(system), output


class Gateway:
    def __init__(self, store, transport=None, background=True):
        self.api_policies = APIPolicyManager(store)
        self.store = store
        self.transport = transport or Transport()
        self.lock = threading.RLock()
        self.pricing_lock = threading.Lock()
        self.groq_prices_checked = 0
        self.groq_price_table = {}
        self.jobs = {}
        self.recent_limits = {}
        self.closed = False
        self.pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix="catalog")
        self.stop = Cancel()
        self.thread = None
        if background:
            self.thread = threading.Thread(target=self.refresh_loop, daemon=True, name="catalog-refresh")
            self.thread.start()

    def close(self):
        self.closed = True
        self.stop.stop()
        if self.thread:
            self.thread.join()
        self.pool.shutdown(cancel_futures=True)
        self.transport.close()

    def providers(self):
        with self.lock:
            rows = self.store.rows("SELECT id,kind,label,base,blocked,enabled,checked,status,verified,billing,revision,"
                                   "(SELECT spec FROM api_policies WHERE provider=providers.id AND "
                                   "account=providers.account AND model='') AS api_policy,"
                                   "secret IS NOT NULL AS has_key,"
                                   "(SELECT count(*) FROM models WHERE provider=providers.id) AS model_count "
                                   "FROM providers ORDER BY label")
            output = []
            for row in rows:
                key = row["id"]
                display = row | {"refreshing": key in self.jobs and not self.jobs[key][1].done()}
                display["api_policy"] = json.loads(row["api_policy"]) if row["api_policy"] else {}
                limits = self.recent_limits.get(key)
                if limits and limits[0] == row["revision"] and time.time() - limits[1]["observed"] < 60:
                    display["rate_limits"] = limits[1]
                output.append(display)
            return output

    def put(self, key, data):
        identifier(key)
        with self.lock, self.store.db(True) as db:
            old = db.execute("SELECT * FROM providers WHERE id=?", (key,)).fetchone()
            kind = data.get("kind", old["kind"] if old else key)
            if not isinstance(kind, str) or kind not in PRESETS or old and old["kind"] != kind:
                raise Problem(400, "provider", "Tipo de provedor inválido.")
            label, default, _ = PRESETS[kind]
            base = address(data.get("base") or (old["base"] if old else default), kind)
            if default and kind not in LOCAL and base != default:
                raise Problem(400, "provider_endpoint", "Para outro endpoint, cadastre uma API compatível.")
            label = field(data.get("label", old["label"] if old else label), 80, "nome")
            blocked = flag(data.get("blocked", bool(old["blocked"]) if old else False), "bloqueio de cobrança")
            enabled = flag(data.get("enabled", bool(old["enabled"]) if old else True), "ativação")
            credential = data.get("secret")
            if credential is not None:
                field(credential, 8192, "chave", empty=True)
                if any(not 33 <= ord(char) <= 126 for char in credential):
                    raise Problem(400, "credential", "A chave deve ser uma sequência ASCII sem espaços.")
            previous = self.store.reveal(old["secret"]) if old and (credential is not None or base != old["base"]) else ""
            key_changed = credential is not None and (not old or credential != previous)
            secret = self.store.protect(credential) if key_changed else old["secret"] if old else None
            revised = not old or base != old["base"] or key_changed or enabled != bool(old["enabled"])
            revision = uid() if revised else old["revision"]
            account = (self.store.account(base, credential if credential is not None else previous)
                       if not old or key_changed or base != old["base"] else old["account"])
            if not old and db.execute("SELECT count(*) FROM providers").fetchone()[0] >= 48:
                raise Problem(409, "provider_limit", "Limite de 48 provedores atingido.")
            db.execute("INSERT INTO providers(id,kind,label,base,secret,blocked,enabled,revision,account) VALUES (?,?,?,?,?,?,?,?,?) "
                       "ON CONFLICT(id) DO UPDATE SET label=excluded.label,base=excluded.base,secret=excluded.secret,"
                       "blocked=excluded.blocked,enabled=excluded.enabled,revision=excluded.revision,account=excluded.account",
                       (key, kind, label, base, secret, blocked, enabled, revision, account))
            if "api_policy" in data:
                self.api_policies.save(db, key, account, "", data["api_policy"])
            if revised:
                self.recent_limits.pop(key, None)
                db.execute("UPDATE providers SET checked=NULL,status=NULL,billing=NULL,verified=0 WHERE id=?", (key,))
                db.execute("UPDATE models SET available=0 WHERE provider=? AND source='api'", (key,))
        if enabled and revised and (secret or kind in LOCAL):
            self.refresh(key)

    def model_list(self, provider="", active=False):
        with self.store.db() as db:
            db.execute("BEGIN")
            providers = {row["id"]: dict(row) for row in db.execute(
                "SELECT id,kind,label,account,base,blocked,enabled,checked,status,verified,billing,revision,"
                "secret IS NOT NULL AS has_key FROM providers WHERE (?='' OR id=?)", (provider, provider))}
            policies = {(row["provider"], row["model"]): json.loads(row["spec"]) for row in db.execute(
                "SELECT a.provider,a.model,a.spec FROM api_policies a JOIN providers p "
                "ON (a.provider,a.account)=(p.id,p.account) WHERE (?='' OR p.id=?)", (provider, provider))}
            rows = db.execute("SELECT " + MODEL_FIELDS + MODEL_JOINS +
                              "WHERE (?='' OR m.provider=?) AND (?=0 OR (m.available=1 AND m.hidden=0)) "
                              "ORDER BY m.available DESC,m.label,m.provider,m.id", (provider, provider, int(active)))
            cost_policy = self.store.cost_policy(db)
            strict_free = cost_policy["mode"] == "strict_free"
            return [self.model_view(providers[row["provider"]], self.model_record(providers[row["provider"]], row),
                                    db, strict_free, (policies.get((row["provider"], ""), {}),
                                                      policies.get((row["provider"], row["id"]), {})),
                                    cost_policy=cost_policy)
                    for row in rows]

    def model_view(self, provider, row, db=None, strict_free=False, policies=None, *, cost_policy=None):
        if db is None:
            with self.store.db() as connection:
                connection.execute("BEGIN")
                provider, _, row = self.snapshot(provider["id"], row["id"], db=connection)
                cp = self.store.cost_policy(connection)
                return self.model_view(provider, row, connection, cp["mode"] == "strict_free", cost_policy=cp)
        if cost_policy is None:
            cost_policy = self.store.cost_policy(db)
        if policies is None:
            policies = self.api_policies.read(provider, row["id"], db)
        is_decider = "decision" in row["caps"]
        required = ("decision",) if is_decider else ("chat",)
        info = evidence(row, provider)
        outcomes = {}
        for purpose in (("decision",) if is_decider else ("manual", "automatic", "probe")):
            denial = self.eligibility(provider, row, required, purpose, db, strict_free, info=info, policies=policies,
                                      cost_policy=cost_policy)
            if denial:
                outcomes[purpose] = denial.public() | {"status": denial.status, "allowed": False}
            else:
                state = self.allowed_state(provider, row, info)
                outcomes[purpose] = {"allowed": True, "eligibility": state,
                                     "rule": "finance.verified_zero" if state == "ALLOWED_FREE" else "finance.configured"}
        primary = outcomes["decision" if is_decider else "manual"]
        proven = verified_cost(provider, row, info)
        info["cost_details"].pop("catalog", None)
        return {key: value for key, value in row.items() if not key.startswith("evidence_")} | info | {
            "cost_revision": provider["revision"], "allowed": primary["allowed"], "reason": primary.get("message", ""),
            "reason_code": primary.get("code"), "action": primary.get("action"), "eligibility": primary["eligibility"],
            "diagnostic": primary.get("diagnostic"), "cost_policy_mode": cost_policy["mode"],
            "verified_cost": proven, "strict_free": bool(provider["blocked"] or strict_free or cost_policy["mode"] == "strict_free"),
            "operations": outcomes, "api_policy": policies[1]}

    def manual(self, provider, model, data):
        if not isinstance(model, str) or not MODEL_ID.fullmatch(model):
            raise Problem(400, "model_id", "Identificador de modelo inválido.")
        caps = data.get("caps", ["chat"])
        if not isinstance(caps, list) or not all(isinstance(cap, str) and cap in CAPS for cap in caps):
            raise Problem(400, "caps", "Capacidades não reconhecidas.")
        context = data.get("context")
        if context is not None:
            bounded(context, 256, 100_000_000, "Contexto")
        cost = data.get("cost", "automatic")
        if cost not in OVERRIDES and cost not in COSTS[:-1]:
            raise Problem(400, "cost", "Classificação de custo inválida.")
        label = field(data.get("label", model), 200, "nome do modelo")
        with self.store.db(True) as db:
            row = db.execute("SELECT kind,account FROM providers WHERE id=?", (provider,)).fetchone()
            if not row:
                raise Problem(404, "provider", "Provedor não cadastrado.")
            count = db.execute("SELECT count(*) FROM models WHERE provider=? AND source='manual'", (provider,)).fetchone()[0]
            exists = db.execute("SELECT 1 FROM models WHERE provider=? AND id=?", (provider, model)).fetchone()
            if count >= 250 and not exists:
                raise Problem(409, "model_limit", "Limite de modelos manuais atingido.")
            caps, context = capabilities(row["kind"], model, set(caps), context)
            db.execute("INSERT INTO models(provider,id,label,caps,context,cost,source,updated,available) "
                       "VALUES (?,?,?,?,?,?,?,?,1) ON CONFLICT(provider,id) DO UPDATE SET "
                       "label=excluded.label,caps=excluded.caps,context=excluded.context,cost=excluded.cost,"
                       "source='manual',updated=excluded.updated,available=1",
                       (provider, model, label, encode(sorted(set(caps))), context,
                        "local" if row["kind"] == "lmstudio" else "unknown", "manual", time.time()))
            if cost in OVERRIDES and "cost" in data:
                self.set_override(db, provider, row["account"], model, cost)
            if "api_policy" in data:
                self.api_policies.save(db, provider, row["account"], model, data["api_policy"])

    @staticmethod
    def set_override(db, provider, account, model, cost):
        if cost == "automatic":
            db.execute("DELETE FROM cost_overrides WHERE provider=? AND account=? AND model=?",
                       (provider, account, model))
        else:
            db.execute("INSERT OR REPLACE INTO cost_overrides VALUES (?,?,?,?,?)",
                       (provider, account, model, cost, time.time()))

    def edit_model(self, provider, model, data):
        action = data.get("action", "cost")
        with self.store.db(True) as db:
            current, _, row = self.snapshot(provider, model, db=db)
            if action == "cost":
                cost = data.get("cost")
                if cost not in OVERRIDES:
                    raise Problem(400, "cost", "Classificação de custo inválida.")
                if "revision" in data and data["revision"] != current["revision"]:
                    raise Problem(409, "account_changed", "A configuração do provedor mudou. Abra o editor novamente.")
                self.set_override(db, provider, current["account"], model, cost)
            elif action == "policy":
                if data.get("revision") != current["revision"]:
                    raise Problem(409, "account_changed", "A configuração do provedor mudou. Abra o editor novamente.")
                self.api_policies.save(db, provider, current["account"], model, data.get("api_policy"))
            elif action in {"hide", "restore"}:
                db.execute("UPDATE models SET hidden=? WHERE provider=? AND id=?", (int(action == "hide"), provider, model))
            elif action == "delete" and row["source"] == "manual":
                catalog = evidence(row, current)["cost_details"].get("catalog")
                if not catalog:
                    db.execute("DELETE FROM models WHERE provider=? AND id=?", (provider, model))
                else:
                    db.execute("UPDATE models SET label=?,caps=?,context=?,cost=?,source=?,updated=?,available=? "
                               "WHERE provider=? AND id=?",
                               (catalog["label"], encode(catalog["caps"]), catalog["context"], row["evidence_cost"],
                                catalog["source"], row["evidence_checked"], int(
                                    catalog["available"] and (not current["verified"] or row["evidence_checked"] >= current["checked"])),
                                provider, model))
                    self.set_override(db, provider, current["account"], model, "automatic")
                return {"deleted": True}
            else:
                raise Problem(400, "model_action", "Use a opção de ocultar para modelos do catálogo do provedor.")
            current, _, row = self.snapshot(provider, model, db=db)
            return self.model_view(current, row, db, self.strict_free(db))

    def delete(self, key):
        with self.lock, self.store.db(True) as db:
            if not db.execute("DELETE FROM providers WHERE id=?", (key,)).rowcount:
                raise Problem(404, "provider", "Provedor não cadastrado.")
            job = self.jobs.get(key)
            if job:
                job[1].cancel()
            self.recent_limits.pop(key, None)
        return {"deleted": True}

    def snapshot(self, key, model=None, db=None):
        if db is None:
            with self.store.db() as connection:
                connection.execute("BEGIN")
                return self.snapshot(key, model, db=connection)
        row = db.execute("SELECT *, secret IS NOT NULL AS has_key FROM providers WHERE id=?", (key,)).fetchone()
        if not row:
            raise Problem(404, "provider", "Provedor não cadastrado.")
        provider = dict(row)
        token = provider.pop("secret")
        if model is None:
            return provider, token
        found = db.execute("SELECT " + MODEL_FIELDS + MODEL_JOINS + "WHERE m.provider=? AND m.id=?", (key, model)).fetchone()
        if not found:
            raise Problem(404, "model", "Modelo não encontrado neste provedor.")
        return provider, token, self.model_record(provider, found)

    @staticmethod
    def model_record(provider, found):
        caps, window = capabilities(provider["kind"], found["id"], set(json.loads(found["caps"])), found["context"])
        return dict(found) | {"caps": sorted(caps), "context": window}

    def refresh(self, key):
        with self.lock:
            provider, _ = self.snapshot(key)
            if not provider["enabled"] or not provider["has_key"] and provider["kind"] not in LOCAL:
                raise Problem(409, "provider", "Ative o provedor e informe a credencial quando exigida.")
            old = self.jobs.get(key)
            if old and not old[1].done():
                if old[0] == provider["revision"]:
                    return old[1]
                old[1].cancel()
            if self.closed:
                raise Problem(503, "shutdown", "O catálogo está encerrando.")
            revision = provider["revision"]
            job = self.pool.submit(copy_context().run, self.discover, key, revision)
            self.jobs[key] = (revision, job)
            return job

    def refresh_loop(self):
        while not self.stop.event.is_set():
            for provider in self.providers():
                if (self.stop.event.is_set() or not provider["enabled"] or
                        not provider["has_key"] and provider["kind"] not in LOCAL):
                    continue
                age = time.time() - (provider["checked"] or 0)
                delay = CATALOG_TTL / 2 if provider["verified"] else 120
                if age >= delay:
                    try:
                        self.refresh(provider["id"])
                    except Problem:
                        pass
            self.stop.event.wait(15)

    def public_prices(self, kind):
        if kind != "groq":
            return {}
        with self.pricing_lock:
            if time.monotonic() - self.groq_prices_checked < 600 and self.groq_prices_checked:
                return self.groq_price_table
            public = urlsplit(GROQ_PRICES)
            publisher = {"id": "groq-pricing", "kind": "groq", "base": f"{public.scheme}://{public.netloc}"}
            try:
                with self.transport.open(publisher, "", public.path, None, self.stop) as response:
                    raw = response.read(512_001)
                table = groq_prices(raw.decode()) if len(raw) <= 512_000 else {}
            except (Problem, UnicodeError):
                table = {}
            self.groq_price_table = table
            self.groq_prices_checked = time.monotonic()
            return table

    def discover(self, key, revision):
        started = time.monotonic()
        request = REQUEST_ID.get() or uid()
        try:
            provider, secret = self.snapshot(key)
        except Problem as error:
            if error.code != "provider":
                raise
            return {"status": "superseded"}
        if provider["revision"] != revision:
            return {"status": "superseded"}
        secret = self.store.reveal(secret)
        kind = provider["kind"]
        path = urlsplit(provider["base"]).path + "/models"
        if kind == "gemini":
            path = "/v1beta/models"
        elif kind == "ollama":
            path = path.removesuffix("/v1/models") + "/api/tags"
        page, normalized = {}, {}
        source, billing = "api", None
        try:
            if kind == "openrouter":
                with self.transport.open(provider, secret, "/api/v1/key", None, self.stop) as response:
                    credential_info = decode_body(response)
                error_frame(credential_info)
                if not isinstance(credential_info.get("data"), dict):
                    raise protocol("O endpoint de autenticação retornou dados incompatíveis.")
                billing = billing_context(kind, credential_info["data"])
            for _ in range(20):
                query = "?" + urlencode(page) if page else ""
                with self.transport.open(provider, secret, path + query, None, self.stop) as response:
                    raw = decode_body(response)
                error_frame(raw)
                items = raw.get("models" if kind in {"gemini", "ollama"} else "data")
                if not isinstance(items, list):
                    raise protocol("O endpoint não retornou uma lista de modelos reconhecida.")
                for item in items:
                    model = normalize_model(kind, item)
                    if model:
                        normalized[model["id"]] = model
                if len(normalized) > 7000:
                    raise protocol("O catálogo excedeu o limite por provedor.")
                if kind == "gemini" and raw.get("nextPageToken"):
                    page = {"pageToken": raw["nextPageToken"]}
                elif kind == "anthropic" and raw.get("has_more") and raw.get("last_id"):
                    page = {"after_id": raw["last_id"]}
                else:
                    break
            else:
                raise protocol("O catálogo excedeu o limite de páginas.")
            if not normalized:
                raise Problem(502, "empty_catalog", "O provedor não retornou modelos. O catálogo anterior foi preservado.")
        except (Problem, TypeError, ValueError, AttributeError, UnicodeError) as error:
            if not isinstance(error, Problem):
                error = protocol()
            if kind in OFFICIAL_MODELS and error.status in {404, 405, 501}:
                source = "official"
                normalized = {item["id"]: normalize_model(kind, item) for item in OFFICIAL_MODELS[kind]}
            else:
                self.discovery_status(provider, error)
                LOG.info("request=%s provider_kind=%s purpose=discovery result=%s origin=%s elapsed_ms=%.1f",
                         request, kind, error.code, error.origin, (time.monotonic() - started) * 1000)
                return {"status": error.code, "error": error.public()}
        secrets = self.store.redactions()
        normalized = {key: model | {"label": redact(model["label"], secrets)} for key, model in normalized.items()
                      if not any(secret in key for secret in secrets)}
        if not normalized:
            error = Problem(502, "empty_catalog", "O provedor não retornou metadados utilizáveis.")
            self.discovery_status(provider, error)
            return {"status": error.code, "error": error.public()}
        if (kind == "openrouter" and source == "api" and
                self.store.settings().get("adaptive", {}).get("decision_route", {}).get("provider") == key):
            try:
                with self.transport.open(provider, secret, path + "?output_modalities=decisions", None, self.stop) as response:
                    catalog = decode_body(response)
                for row in catalog.get("data", []):
                    if isinstance(row, dict):
                        arch = row.get("architecture") if isinstance(row.get("architecture"), dict) else {}
                        out_mods = arch.get("output_modalities") if isinstance(arch.get("output_modalities"), list) else []
                        if row.get("id") in DECIDERS or "decisions" in out_mods:
                            model = normalize_model(kind, row)
                            if model:
                                normalized[model["id"]] = model
            except (Problem, TypeError):
                # An optional capability catalog can fail independently of chat discovery.
                pass
        public_prices = self.public_prices(kind)
        now = time.time()
        with self.store.db(True) as db:
            if not self.same_revision(db, provider):
                return {"status": "superseded"}
            if source == "api":
                db.execute("UPDATE models SET available=0 WHERE provider=? AND source IN ('api','official')", (key,))
                db.execute("UPDATE cost_evidence SET checked=0 WHERE provider=? AND account=?",
                           (key, provider["account"]))
            for model in normalized.values():
                db.execute("INSERT INTO models(provider,id,label,caps,context,cost,source,updated,available) "
                           "VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(provider,id) DO UPDATE SET "
                           "label=excluded.label,caps=excluded.caps,context=excluded.context,cost=excluded.cost,"
                           "source=excluded.source,updated=excluded.updated,available=excluded.available "
                           "WHERE models.source='official' OR (models.source='api' AND excluded.source='api')",
                           (key, model["id"], model["label"], encode(model["caps"]), model["context"],
                            model["cost"], source, now, int(model["available"])))
                item = identify(kind, model, source, PRESETS[kind][2], public_prices)
                item["details"]["catalog"] = {name: model[name] for name in
                                              ("label", "caps", "context", "available", "output_limit")}
                item["details"]["catalog"]["source"] = source
                if source == "api" or not db.execute(
                        "SELECT 1 FROM cost_evidence WHERE provider=? AND account=? AND model=?",
                        (key, provider["account"], model["id"])).fetchone():
                    db.execute("INSERT OR REPLACE INTO cost_evidence VALUES (?,?,?,?,?,?,?)",
                               (key, provider["account"], model["id"], item["cost"], item["source"],
                                now, encode(item["details"])))
            code = "catalog_ok" if source == "api" else "catalog_official"
            if kind == "openrouter":
                description = "A credencial foi confirmada no endpoint de metadados."
            elif source == "api":
                description = "A listagem pode ser pública e não executa inferência."
            else:
                description = "Catálogo oficial. O endpoint não confirmou a credencial."
            db.execute("UPDATE providers SET checked=?,status=?,verified=?,billing=? WHERE id=?",
                       (now, encode({"code": code, "message": f"{len(normalized)} modelos. " + description}),
                        int(source == "api"), encode(billing) if billing is not None else None, key))
        LOG.info("request=%s provider_kind=%s purpose=discovery result=%s models=%s elapsed_ms=%.1f",
                 request, kind, code, len(normalized), (time.monotonic() - started) * 1000)
        return {"status": code, "count": len(normalized)}

    @staticmethod
    def same_revision(db, provider):
        row = db.execute("SELECT revision FROM providers WHERE id=?", (provider["id"],)).fetchone()
        return row and row[0] == provider["revision"]

    def discovery_status(self, provider, error):
        with self.store.db(True) as db:
            if self.same_revision(db, provider):
                db.execute("UPDATE providers SET checked=?,status=?,verified=0 WHERE id=?",
                           (time.time(), encode(error.public()), provider["id"]))

    def observe_limits(self, provider, response):
        if provider["kind"] != "groq":
            return
        values = {}
        for name in ("requests", "tokens"):
            remaining = response.getheader("x-ratelimit-remaining-" + name, "")
            if re.fullmatch(r"[0-9]{1,12}", remaining):
                values[name] = int(remaining)
        if values:
            with self.lock:
                self.recent_limits[provider["id"]] = (provider["revision"], values | {
                    "observed": time.time(), "source": "https://console.groq.com/docs/rate-limits#rate-limit-headers"})

    def strict_free(self, db):
        return self.store.cost_policy(db)["mode"] == "strict_free"

    @staticmethod
    def allowed_state(provider, model, info):
        free = (info["manual_cost"] not in {"paid", "unknown"} and
                verified_cost(provider, model, info) in {"free", "local", "free_tier"})
        return "ALLOWED_FREE" if free else "ALLOWED_CONFIGURED"

    def eligibility(self, provider, model, capabilities, purpose, db=None, strict_free=False, *,
                    info=None, policies=None, reserve=False, check_limits=True, cost_policy=None):
        if db is None:
            with self.store.db() as connection:
                connection.execute("BEGIN")
                current, _, row = self.snapshot(provider["id"], model["id"], db=connection)
                if (current["revision"] != provider["revision"] or current["blocked"] != provider["blocked"]):
                    return Problem(409, "route_changed", "A configuração do provedor mudou.", origin="internal",
                                   eligibility="BLOCKED_CONFIGURATION", rule="provider.revision")
                cp = self.store.cost_policy(connection)
                return self.eligibility(current, row, capabilities, purpose, connection,
                                        strict_free, check_limits=check_limits, cost_policy=cp)
        if cost_policy is None:
            cost_policy = self.store.cost_policy(db)
        info = evidence(model, provider) if info is None else info
        if provider["enabled"] and provider["has_key"] and provider.get("checked") and (
                time.time() - provider["checked"] < CATALOG_TTL and provider.get("status")):
            status = json.loads(provider["status"])
            if status["code"] in {"authentication", "forbidden"}:
                return upstream(401 if status["code"] == "authentication" else 403)
        if purpose != "metadata":
            denial = decision(provider, model, capabilities, info=info, purpose=purpose,
                              cost_policy=cost_policy, forced_strict_free=bool(strict_free))
            if denial:
                return denial
            if (provider["kind"] == "openrouter" and info["automatic_cost"] == "free"
                    and provider.get("billing") and provider.get("checked")
                    and time.gmtime(provider["checked"])[:3] == time.gmtime()[:3]
                    and json.loads(provider["billing"]).get("free_requests_remaining") == 0):
                return Problem(429, "quota_exhausted", "O OpenRouter informou que a cota diária gratuita acabou.",
                               origin="provider", eligibility="BLOCKED_RATE_LIMIT", rule="upstream.free_daily_limit")
        try:
            self.api_policies.authorize(provider, model, purpose, db, reserve=reserve, check_limits=check_limits,
                                        policies=policies, info=info, cost_policy=cost_policy)
        except Problem as error:
            return error
        return None

    def authorize_dispatch(self, provider_id, model_id, project, expected, capabilities, purpose,
                           strict_free=False, *, reserve=False, transfer_from="", financial_origin="", replacement=False):
        with self.store.db(reserve) as db:
            if not reserve:
                db.execute("BEGIN")
            provider, token, model = self.snapshot(provider_id, model_id, db=db)
            if (bool(provider["blocked"]) != bool(expected["blocked"]) or
                    provider["revision"] != expected["revision"]):
                raise Problem(409, "route_changed", "A configuração do provedor mudou. Reenvie a solicitação.")
            settings = {row["key"]: json.loads(row["value"]) for row in db.execute(
                "SELECT key,value FROM settings WHERE key IN ('remote','fallback')")}
            cost_policy = self.store.cost_policy(db)
            project_settings = self.store.project(project, db)["settings"]
            if not local_route(provider, model) and not (settings.get("remote", True) and project_settings["remote"]):
                raise Problem(403, "privacy", "O projeto permite apenas modelos locais.")
            if transfer_from and transfer_from != provider_id and not project_settings["route_transfer"]:
                raise Problem(403, "privacy", "A transferência para outro provedor deixou de ser autorizada.")
            if replacement and not settings.get("fallback", True):
                raise Problem(403, "api_policy", "A troca automática de modelo foi desativada.",
                              origin="internal", eligibility="BLOCKED_CONFIGURATION", rule="router.fallback_disabled")
            origin_block = db.execute("SELECT blocked FROM providers WHERE id=?", (financial_origin,)).fetchone() if financial_origin else None
            forced_strict = bool(strict_free or (origin_block and origin_block[0]))
            effective_strict = bool(forced_strict or provider["blocked"] or cost_policy["mode"] == "strict_free")
            info = evidence(model, provider)
            policies = self.api_policies.read(provider, model["id"], db)
            denial = self.eligibility(provider, model, capabilities, purpose, db, forced_strict,
                                      info=info, policies=policies, reserve=reserve, cost_policy=cost_policy)
            if denial:
                raise denial
            quota = verified_cost(provider, model, info) == "free_tier"
            has_global_limits = (not local_route(provider, model) and
                                 (cost_policy.get("daily_limit") is not None or cost_policy.get("monthly_limit") is not None))
            needs_write = quota or has_global_limits or any(scope.keys() & LIMITS for scope in policies)
            if reserve and quota:
                details = info["cost_details"]
                details["request_quota"]["remaining"] -= 1
                db.execute("UPDATE cost_evidence SET details=? WHERE provider=? AND account=? AND model=?",
                           (encode(details), provider_id, provider["account"], model_id))
            paid_allowed = (
                cost_policy["mode"] != "strict_free"
                and not provider["blocked"]
                and not forced_strict
                and policies[0].get("paid") is not False
                and policies[1].get("paid") is not False
                and (policies[1].get("paid") is True or policies[0].get("paid") is True or cost_policy.get("allow_paid") is True)
            )
        if needs_write and not reserve:
            return self.authorize_dispatch(provider_id, model_id, project, expected, capabilities, purpose,
                                           strict_free, reserve=True, transfer_from=transfer_from,
                                           financial_origin=financial_origin, replacement=replacement)
        return provider, token, model, info | {
            "strict_free": effective_strict,
            "cost_policy": cost_policy,
            "paid_allowed": paid_allowed,
        }

    def decide(self, project, route, metrics, cancel, *, strict_free=False, on_dispatch=lambda: None):
        from .decision_engine import ADAPTERS
        provider, _, model = self.snapshot(route.provider, route.model)
        adapter = ADAPTERS.resolve(provider, route.model, primitive="choice")
        if not adapter or ("decision" not in model["caps"] and route.model not in DECIDERS):
            raise Problem(409, "decision_model", "Modelo incompatível com o endpoint de decisões configurado.")
        provider, token, _, _ = self.authorize_dispatch(
            route.provider, route.model, project, provider, {"decision"}, "decision", strict_free)
        payload, primitive = adapter.build_request(route.model, metrics, primitive="choice")
        secret = self.store.reveal(token)
        cancel.check()
        on_dispatch()
        data = None
        last_error = None
        for endpoint in getattr(adapter, "ENDPOINTS", ("/api/v1/decisions", "/api/alpha/decisions")):
            try:
                with self.transport.open(provider, secret, endpoint, payload, cancel) as response:
                    data = decode_body(response)
                break
            except Problem as error:
                last_error = error
                if error.status in {404, 405}:
                    continue
                raise
        if data is None:
            raise last_error or Problem(502, "decision_response", "O endpoint de decisões não respondeu.")
        error_frame(data)
        choice = adapter.parse_response(data, metrics["options"], primitive=primitive)
        return choice, usage(data.get("usage"))

    def generate(self, provider_id, model_id, messages, cancel, emit, *, project, expected,
                 tools=(), structured=False, max_tokens=4096, purpose="manual", adaptive=False,
                 strict_free=False, on_dispatch=lambda: None, transfer_from="", financial_origin="", replacement=False):
        required = {"chat"} | ({"tools"} if tools else set()) | ({"json"} if structured else set())
        request = REQUEST_ID.get() or uid()
        secrets = self.store.redactions()
        log_context = (request, redact(provider_id, secrets), redact(model_id, secrets), purpose)
        started = time.monotonic()
        cancel.check()
        max_tokens = bounded(max_tokens, 1, 16384, "Limite de resposta")
        try:
            provider, token, model, info = self.authorize_dispatch(
                provider_id, model_id, project, expected, required, purpose, strict_free,
                transfer_from=transfer_from, financial_origin=financial_origin, replacement=replacement)
        except Problem as error:
            error.request_id = request
            LOG.info("request=%s provider=%s model=%s purpose=%s status=%s decision=%s origin=%s rule=%s elapsed_ms=%.1f",
                     *log_context, error.status, error.eligibility or error.code, error.origin or "internal",
                     error.rule or error.code, (time.monotonic() - started) * 1000)
            raise
        LOG.info("request=%s provider=%s model=%s purpose=%s strict_free=%s decision=%s",
                 *log_context, info["strict_free"], self.allowed_state(provider, model, info))
        secret = self.store.reveal(token)
        maximum = info["cost_details"].get("catalog", {}).get("output_limit")
        if maximum:
            max_tokens = min(max_tokens, maximum)
        native = provider["kind"] == "anthropic"
        path = urlsplit(provider["base"]).path + ("/messages" if native else "/chat/completions")
        payload = {"model": model_id, "messages": messages, "stream": True}
        if native:
            system, payload["messages"] = native_messages(messages)
            if system:
                payload["system"] = system
            payload["max_tokens"] = max_tokens
            if tools:
                payload["tools"] = [{"name": tool["name"], "description": tool["description"], "input_schema": tool["parameters"]}
                                    for tool in tools]
        else:
            token_field = "max_completion_tokens" if provider["kind"] in {"openai", "groq"} else "max_tokens"
            payload[token_field] = max_tokens
            if provider["kind"] in {"openai", "openrouter"}:
                payload["stream_options"] = {"include_usage": True}
            if tools:
                payload["tools"] = [{"type": "function", "function": tool} for tool in tools]
            if structured:
                payload["response_format"] = {"type": "json_object"}
            if provider["kind"] == "openrouter":
                payload["provider"] = {"allow_fallbacks": False}
                if info["strict_free"] or (verified_cost(provider, model, info) == "free" and not info.get("paid_allowed")):
                    payload["provider"]["max_price"] = {"prompt": 0, "completion": 0, "request": 0, "image": 0}
                    payload["plugins"] = [{"id": plugin, "enabled": False}
                                          for plugin in ("web", "file-parser", "response-healing", "pareto-router", "fusion")]
        if adaptive or purpose == "probe":
            payload.update(reasoning_options(provider["kind"], model_id, probe=purpose == "probe"))
        deadline = time.monotonic() + 180
        output = Completion(model_id, emit, billed=provider["kind"] == "openrouter")
        upstream_status = None
        try:
            cancel.check()
            on_dispatch()
            with self.transport.open(provider, secret, path, payload, cancel) as response:
                self.observe_limits(provider, response)
                upstream_status = getattr(response, "status", None)
                streamed = response.getheader("Content-Type", "").lower().startswith("text/event-stream")
                if streamed:
                    for frame in events(response, cancel, deadline):
                        if frame == b"[DONE]":
                            if not adaptive or output.finish_reason:
                                output.finished = True
                        else:
                            output.consume(object_json(frame), native)
                else:
                    output.consume(decode_body(response), native)
            cancel.check()
            if adaptive and not output.finished:
                raise Problem(502, "interrupted", "O fluxo terminou antes da confirmação do provedor.")
            result = output.result() | {"upstream_status": upstream_status, "response_streamed": streamed}
            if result["finish_reason"] not in {"length", "max_tokens"} and not model.get("tested"):
                with self.store.db(True) as db:
                    db.execute("INSERT OR IGNORE INTO model_trials(provider,model,account,tested) "
                               "SELECT m.provider,m.id,p.account,? FROM models m JOIN providers p ON p.id=m.provider "
                               "WHERE m.provider=? AND m.id=? AND p.revision=?",
                               (time.time(), provider_id, model_id, provider["revision"]))
            LOG.info("request=%s provider=%s model=%s purpose=%s result=ok status=%s streamed=%s elapsed_ms=%.1f",
                     *log_context, upstream_status, streamed, (time.monotonic() - started) * 1000)
            return result
        except Problem as error:
            error.request_id = request
            error.origin = error.origin or ("internal" if error.code == "cancelled" else "transport")
            if upstream_status is not None:
                error.upstream_status = upstream_status
            LOG.info("request=%s provider=%s model=%s purpose=%s result=%s status=%s origin=%s elapsed_ms=%.1f",
                     *log_context, error.code, error.status, error.origin, (time.monotonic() - started) * 1000)
            if adaptive:
                error.completion = {"usage": dict(output.usage), "text": "".join(output.parts),
                                    "finish_reason": output.finish_reason}
            raise
        except (AttributeError, TypeError, ValueError, KeyError, UnicodeError):
            raise protocol() from None
