"""NEXUS API Gateway: OpenAI-compatible (/v1/*) and native versioned (/api/v1/*) endpoints + OpenAPI 3.1."""

import fnmatch
import time

from . import __version__
from .core import Cancel, Problem, bounded, encode, field, identifier, uid
from .router import Route
from .token_intelligence import actual_total, estimate


class GatewayStream:
    """Marker returned to HTTP server for OpenAI-compatible SSE streaming."""

    def __init__(self, generator):
        self.generator = generator


class FileDownload:
    """Marker returned to HTTP server for binary/file downloads with explicit Content-Type and filename."""

    def __init__(self, data, content_type, filename):
        self.data = data
        self.content_type = content_type
        self.filename = filename


class NexusAPIGateway:
    def __init__(self, app):
        self.app = app

    def resolve_project(self, ctx, requested=None):
        if requested:
            proj = identifier(requested)
            self.app.api_keys.authorize(ctx, "projects" if False else ctx["permissions"][0], project=proj)
            self.app.store.project(proj)
            return proj
        if "*" in ctx["projects"]:
            return "personal"
        return ctx["projects"][0]

    def resolve_route(self, ctx, model_spec):
        if not model_spec or model_spec == "auto":
            return Route("auto", "", "")
        if not isinstance(model_spec, str) or len(model_spec) > 280:
            raise Problem(400, "model", "Identificador de modelo inválido.")
        if model_spec.startswith("auto/"):
            provider_id = identifier(model_spec.split("/", 1)[1])
            return Route("auto", provider_id, "")
        providers = {p["id"]: p for p in self.app.gateway.providers()}
        if "/" in model_spec:
            head, tail = model_spec.split("/", 1)
            if head in providers and tail:
                self.app.api_keys.authorize(ctx, "chat", model=model_spec)
                return Route("manual", head, tail)
        # Fallback: match exact model id across enabled providers.
        matches = [m for m in self.app.gateway.model_list("", active=True) if m["id"] == model_spec]
        if len(matches) == 1:
            full_id = f"{matches[0]['provider']}/{matches[0]['id']}"
            self.app.api_keys.authorize(ctx, "chat", model=full_id)
            return Route("manual", matches[0]["provider"], matches[0]["id"])
        if len(matches) > 1:
            raise Problem(400, "model_ambiguous",
                          "Modelo existe em múltiplos provedores; informe no formato '<provedor>/<modelo>'.")
        raise Problem(404, "model", f"Modelo '{model_spec}' não encontrado no catálogo ativo do NEXUS.")

    @staticmethod
    def _model_allowed_for_key(ctx, full_id):
        if "*" in ctx["models"]:
            return True
        return any(fnmatch.fnmatch(full_id, pattern) for pattern in ctx["models"])

    def list_models(self, ctx):
        self.app.api_keys.authorize(ctx, "models")
        items = []
        for model in self.app.gateway.model_list("", active=True):
            full_id = f"{model['provider']}/{model['id']}"
            if not self._model_allowed_for_key(ctx, full_id):
                continue
            items.append({
                "id": full_id,
                "object": "model",
                "created": int(model["updated"]),
                "owned_by": model["provider"],
                "nexus": {
                    "provider": model["provider"],
                    "model_id": model["id"],
                    "label": model["label"],
                    "capabilities": model["caps"],
                    "context_length": model["context"],
                    "effective_cost": model["effective_cost"],
                    "allowed": model["allowed"],
                    "eligibility": model["eligibility"],
                },
            })
        self.app.api_keys.record_usage(ctx["id"], requests=1)
        return {"object": "list", "data": items}

    def _normalize_messages(self, raw_messages):
        if not isinstance(raw_messages, list) or not 1 <= len(raw_messages) <= 100:
            raise Problem(400, "messages", "Informe uma lista com 1 a 100 mensagens.")
        normalized = []
        for item in raw_messages:
            if not isinstance(item, dict):
                raise Problem(400, "messages", "Cada mensagem deve ser um objeto JSON.")
            role = item.get("role")
            if role not in {"system", "developer", "user", "assistant", "tool"}:
                raise Problem(400, "messages", f"Papel de mensagem inválido: {role}.")
            if role == "developer":
                role = "system"
            content = item.get("content", "")
            if isinstance(content, list):
                content = "".join(
                    part.get("text", "") for part in content
                    if isinstance(part, dict) and isinstance(part.get("text"), str)
                )
            if not isinstance(content, str) or len(content) > 64000:
                raise Problem(400, "messages", "Conteúdo da mensagem inválido ou muito extenso.")
            msg = {"role": role, "content": content}
            if item.get("tool_call_id"):
                msg["tool_call_id"] = str(item["tool_call_id"])[:128]
            if item.get("tool_calls"):
                msg["tool_calls"] = item["tool_calls"]
            normalized.append(msg)
        return normalized

    def chat_completions(self, ctx, data):
        self.app.api_keys.authorize(ctx, "chat")
        project = identifier(data["project"]) if data.get("project") else ("personal" if "*" in ctx["projects"] else ctx["projects"][0])
        self.app.api_keys.authorize(ctx, "chat", project=project)
        self.app.store.project(project)
        messages = self._normalize_messages(data.get("messages"))
        route = self.resolve_route(ctx, data.get("model", "auto"))
        max_tokens = data.get("max_completion_tokens", data.get("max_tokens", 4096))
        if max_tokens is None:
            max_tokens = 4096
        max_tokens = bounded(int(max_tokens), 32, 16384, "max_tokens")
        stream = bool(data.get("stream", False))
        resp_fmt = data.get("response_format")
        structured = isinstance(resp_fmt, dict) and resp_fmt.get("type") == "json_object"
        est_input = estimate(messages)
        completion_id = "chatcmpl-" + uid()[:24]
        created = int(time.time())

        if not stream:
            result = self.app.router.complete(
                project, route, messages, Cancel(),
                structured=structured, max_tokens=max_tokens,
            )
            full_model = f"{result['provider']}/{result['requested']}"
            self.app.api_keys.authorize(ctx, "chat", model=full_model)
            usage = result.get("usage", {})
            actual_tot = actual_total(usage)
            with self.app.store.db(True) as db:
                self.app.telemetry.record_ledger(
                    db, project=project, provider=result["provider"], model=result["requested"],
                    api_key=ctx["id"], purpose="api_chat",
                    estimated_input=est_input, estimated_output=max_tokens, usage=usage,
                )
            self.app.api_keys.record_usage(
                ctx["id"], requests=1, actual_tokens=actual_tot or 0, estimated_tokens=est_input + max_tokens
            )
            return {
                "id": completion_id,
                "object": "chat.completion",
                "created": created,
                "model": full_model,
                "choices": [{
                    "index": 0,
                    "message": {"role": "assistant", "content": result["text"]},
                    "finish_reason": result.get("finish_reason") or "stop",
                }],
                "usage": {
                    "prompt_tokens": usage.get("prompt_tokens", usage.get("input_tokens", est_input)),
                    "completion_tokens": usage.get("completion_tokens", usage.get("output_tokens", estimate(result["text"]))),
                    "total_tokens": actual_tot if actual_tot is not None else est_input + estimate(result["text"]),
                },
                "nexus": {
                    "provider": result["provider"],
                    "requested": result["requested"],
                    "resolved_model": result["model"],
                    "project": project,
                },
            }

        def sse_stream(write_fn):
            chosen = {"provider": route.provider, "requested": route.model}
            cancel = Cancel()

            def on_route(info):
                chosen.update(info)

            def on_text(delta):
                frame = {
                    "id": completion_id,
                    "object": "chat.completion.chunk",
                    "created": created,
                    "model": f"{chosen.get('provider', '')}/{chosen.get('requested', '')}".strip("/") or "nexus",
                    "choices": [{"index": 0, "delta": {"content": delta}, "finish_reason": None}],
                }
                write_fn(f"data: {encode(frame)}\n\n")

            try:
                result = self.app.router.complete(
                    project, route, messages, cancel, on_text=on_text, on_route=on_route,
                    structured=structured, max_tokens=max_tokens,
                )
                full_model = f"{result['provider']}/{result['requested']}"
                usage = result.get("usage", {})
                actual_tot = actual_total(usage)
                with self.app.store.db(True) as db:
                    self.app.telemetry.record_ledger(
                        db, project=project, provider=result["provider"], model=result["requested"],
                        api_key=ctx["id"], purpose="api_chat_stream",
                        estimated_input=est_input, estimated_output=max_tokens, usage=usage,
                    )
                self.app.api_keys.record_usage(
                    ctx["id"], requests=1, actual_tokens=actual_tot or 0, estimated_tokens=est_input + max_tokens
                )
                final_frame = {
                    "id": completion_id,
                    "object": "chat.completion.chunk",
                    "created": created,
                    "model": full_model,
                    "choices": [{"index": 0, "delta": {}, "finish_reason": result.get("finish_reason") or "stop"}],
                    "usage": {
                        "prompt_tokens": usage.get("prompt_tokens", usage.get("input_tokens", est_input)),
                        "completion_tokens": usage.get("completion_tokens", usage.get("output_tokens", estimate(result["text"]))),
                        "total_tokens": actual_tot if actual_tot is not None else est_input + estimate(result["text"]),
                    },
                }
                write_fn(f"data: {encode(final_frame)}\n\n")
                write_fn("data: [DONE]\n\n")
            except Problem as error:
                write_fn(f"data: {encode({'error': error.public()})}\n\n")
                write_fn("data: [DONE]\n\n")

        return GatewayStream(sse_stream)

    def responses(self, ctx, data):
        """OpenAI Responses API compatible endpoint (/v1/responses)."""
        self.app.api_keys.authorize(ctx, "chat")
        project = identifier(data["project"]) if data.get("project") else ("personal" if "*" in ctx["projects"] else ctx["projects"][0])
        self.app.api_keys.authorize(ctx, "chat", project=project)
        self.app.store.project(project)
        raw_input = data.get("input")
        messages = []
        if data.get("instructions"):
            messages.append({"role": "system", "content": field(data["instructions"], 16000, "instructions")})
        if isinstance(raw_input, str):
            messages.append({"role": "user", "content": field(raw_input, 64000, "input")})
        elif isinstance(raw_input, list):
            messages.extend(self._normalize_messages(raw_input))
        else:
            raise Problem(400, "input", "Informe 'input' como string ou lista de mensagens.")

        route = self.resolve_route(ctx, data.get("model", "auto"))
        max_tokens = bounded(int(data.get("max_output_tokens") or 4096), 32, 16384, "max_output_tokens")
        stream = bool(data.get("stream", False))
        est_input = estimate(messages)
        resp_id = "resp_" + uid()[:24]
        msg_id = "msg_" + uid()[:24]
        created = int(time.time())

        if not stream:
            result = self.app.router.complete(project, route, messages, Cancel(), max_tokens=max_tokens)
            full_model = f"{result['provider']}/{result['requested']}"
            self.app.api_keys.authorize(ctx, "chat", model=full_model)
            usage = result.get("usage", {})
            actual_tot = actual_total(usage)
            with self.app.store.db(True) as db:
                self.app.telemetry.record_ledger(
                    db, project=project, provider=result["provider"], model=result["requested"],
                    api_key=ctx["id"], purpose="api_responses",
                    estimated_input=est_input, estimated_output=max_tokens, usage=usage,
                )
            self.app.api_keys.record_usage(
                ctx["id"], requests=1, actual_tokens=actual_tot or 0, estimated_tokens=est_input + max_tokens
            )
            return {
                "id": resp_id,
                "object": "response",
                "created_at": created,
                "status": "completed",
                "model": full_model,
                "output": [{
                    "id": msg_id,
                    "type": "message",
                    "role": "assistant",
                    "status": "completed",
                    "content": [{"type": "output_text", "text": result["text"]}],
                }],
                "output_text": result["text"],
                "usage": {
                    "input_tokens": usage.get("prompt_tokens", usage.get("input_tokens", est_input)),
                    "output_tokens": usage.get("completion_tokens", usage.get("output_tokens", estimate(result["text"]))),
                    "total_tokens": actual_tot if actual_tot is not None else est_input + estimate(result["text"]),
                },
            }

        def sse_stream(write_fn):
            cancel = Cancel()

            def on_text(delta):
                write_fn(f"event: response.output_text.delta\ndata: {encode({'type': 'response.output_text.delta', 'response_id': resp_id, 'delta': delta})}\n\n")

            try:
                result = self.app.router.complete(project, route, messages, cancel, on_text=on_text, max_tokens=max_tokens)
                full_model = f"{result['provider']}/{result['requested']}"
                usage = result.get("usage", {})
                actual_tot = actual_total(usage)
                with self.app.store.db(True) as db:
                    self.app.telemetry.record_ledger(
                        db, project=project, provider=result["provider"], model=result["requested"],
                        api_key=ctx["id"], purpose="api_responses_stream",
                        estimated_input=est_input, estimated_output=max_tokens, usage=usage,
                    )
                self.app.api_keys.record_usage(
                    ctx["id"], requests=1, actual_tokens=actual_tot or 0, estimated_tokens=est_input + max_tokens
                )
                done_payload = {
                    "type": "response.completed",
                    "response": {
                        "id": resp_id,
                        "object": "response",
                        "status": "completed",
                        "model": full_model,
                        "output_text": result["text"],
                    },
                }
                write_fn(f"event: response.completed\ndata: {encode(done_payload)}\n\n")
            except Problem as error:
                write_fn(f"event: error\ndata: {encode({'error': error.public()})}\n\n")

        return GatewayStream(sse_stream)

    # ---- Native versioned API (/api/v1/*) ----

    def list_agents(self, ctx):
        self.app.api_keys.authorize(ctx, "agents")
        self.app.api_keys.record_usage(ctx["id"], requests=1)
        return {"items": list(self.app.agents.catalog().values())}

    def list_teams(self, ctx, project=None):
        self.app.api_keys.authorize(ctx, "teams")
        if project:
            self.app.api_keys.authorize(ctx, "teams", project=project)
        self.app.api_keys.record_usage(ctx["id"], requests=1)
        return {"items": self.app.agents.teams.list(project)}

    def list_projects(self, ctx):
        self.app.api_keys.authorize(ctx, "projects")
        projects = self.app.workspace.projects()
        if "*" not in ctx["projects"]:
            projects = [p for p in projects if p["id"] in ctx["projects"]]
        self.app.api_keys.record_usage(ctx["id"], requests=1)
        return {"items": projects}

    def create_execution(self, ctx, data):
        self.app.api_keys.authorize(ctx, "executions")
        project = identifier(data.get("project") or ("personal" if "*" in ctx["projects"] else ctx["projects"][0]))
        self.app.api_keys.authorize(ctx, "executions", project=project)
        run = self.app.agents.create(project, data)
        self.app.api_keys.record_usage(ctx["id"], requests=1)
        return run

    def _find_run_project(self, run_id):
        with self.app.store.db() as db:
            row = db.execute("SELECT project FROM runs WHERE id=?", (run_id,)).fetchone()
            if not row:
                raise Problem(404, "run", "Execução não encontrada.")
            return row["project"]

    def get_execution(self, ctx, run_id):
        self.app.api_keys.authorize(ctx, "executions")
        project = self._find_run_project(run_id)
        self.app.api_keys.authorize(ctx, "executions", project=project)
        self.app.api_keys.record_usage(ctx["id"], requests=1)
        return self.app.agents.get(project, run_id)

    def cancel_execution(self, ctx, run_id):
        self.app.api_keys.authorize(ctx, "executions")
        project = self._find_run_project(run_id)
        self.app.api_keys.authorize(ctx, "executions", project=project)
        self.app.api_keys.record_usage(ctx["id"], requests=1)
        return self.app.agents.control(project, run_id, "cancel")

    def execution_artifacts(self, ctx, run_id):
        self.app.api_keys.authorize(ctx, "artifacts")
        project = self._find_run_project(run_id)
        self.app.api_keys.authorize(ctx, "artifacts", project=project)
        self.app.api_keys.record_usage(ctx["id"], requests=1)
        return {
            "run_id": run_id,
            "project": project,
            "manifest": self.app.workspace.artifacts.manifest(project, run_id),
            "items": self.app.workspace.artifacts.list_run(run_id, project=project),
        }

    def export_execution(self, ctx, run_id):
        self.app.api_keys.authorize(ctx, "artifacts")
        project = self._find_run_project(run_id)
        self.app.api_keys.authorize(ctx, "artifacts", project=project)
        self.app.api_keys.record_usage(ctx["id"], requests=1)
        bundle = self.app.agents.export_run(project, run_id)
        return FileDownload(bundle, "application/zip", f"nexus-execucao-{run_id}.zip")

    def download_artifact(self, ctx, artifact_id):
        self.app.api_keys.authorize(ctx, "artifacts")
        item = self.app.workspace.artifacts.get(artifact_id)
        self.app.api_keys.authorize(ctx, "artifacts", project=item["project"])
        filename, mime, raw, _ = self.app.workspace.artifacts.download(artifact_id, project=item["project"])
        self.app.api_keys.record_usage(ctx["id"], requests=1)
        return FileDownload(raw, mime, filename)

    def usage(self, ctx, query):
        self.app.api_keys.authorize(ctx, "usage")
        days = bounded(int(query.get("days", ["30"])[0]), 1, 365, "days")
        project = query.get("project", [None])[0]
        if project:
            self.app.api_keys.authorize(ctx, "usage", project=project)
        elif "*" not in ctx["projects"] and len(ctx["projects"]) == 1:
            project = ctx["projects"][0]
        self.app.api_keys.record_usage(ctx["id"], requests=1)
        summary = self.app.telemetry.usage_summary(project=project, days=days)
        summary["api_key"] = self.app.api_keys.get(ctx["id"])["usage"]
        return summary

    def quotas(self, ctx):
        self.app.api_keys.authorize(ctx, "quotas")
        self.app.api_keys.record_usage(ctx["id"], requests=1)
        return self.app.quotas.status(api_key_id=ctx["id"])

    @staticmethod
    def openapi_spec():
        return {
            "openapi": "3.1.0",
            "info": {
                "title": "NEXUS 2.0 API Gateway",
                "version": __version__,
                "description": (
                    "API independente do NEXUS 2.0 com endpoints compatíveis com OpenAI (/v1/*) "
                    "e endpoints nativos versionados (/api/v1/*) para orquestração multiagentes, "
                    "artefatos verificados, telemetria de tokens e gestão de cotas."
                ),
            },
            "servers": [{"url": "http://127.0.0.1:8765", "description": "Instância local padrão"}],
            "components": {
                "securitySchemes": {
                    "NexusBearer": {
                        "type": "http",
                        "scheme": "bearer",
                        "bearerFormat": "NEXUS API Key (nxs_live_...)",
                    }
                }
            },
            "security": [{"NexusBearer": []}],
            "paths": {
                "/health": {
                    "get": {
                        "summary": "Status de saúde da instância NEXUS",
                        "security": [],
                        "responses": {"200": {"description": "Instância operacional"}},
                    }
                },
                "/v1/models": {
                    "get": {
                        "summary": "Listar modelos elegíveis (compatível com OpenAI)",
                        "responses": {"200": {"description": "Lista de modelos no formato OpenAI"}},
                    }
                },
                "/v1/chat/completions": {
                    "post": {
                        "summary": "Gerar conclusão de chat (compatível com OpenAI, com suporte a SSE streaming)",
                        "responses": {"200": {"description": "Objeto chat.completion ou stream SSE"}},
                    }
                },
                "/v1/responses": {
                    "post": {
                        "summary": "Gerar resposta estruturada (compatível com OpenAI Responses API)",
                        "responses": {"200": {"description": "Objeto response ou stream SSE"}},
                    }
                },
                "/api/v1/agents": {
                    "get": {"summary": "Listar perfis de agentes", "responses": {"200": {"description": "Lista de agentes"}}}
                },
                "/api/v1/teams": {
                    "get": {"summary": "Listar equipes cadastradas", "responses": {"200": {"description": "Lista de equipes"}}}
                },
                "/api/v1/projects": {
                    "get": {"summary": "Listar projetos autorizados para a chave", "responses": {"200": {"description": "Lista de projetos"}}}
                },
                "/api/v1/executions": {
                    "post": {"summary": "Iniciar execução multiagentes ou de equipe", "responses": {"200": {"description": "Execução criada"}}}
                },
                "/api/v1/executions/{id}": {
                    "get": {"summary": "Consultar estado, tarefas, checkpoints e artefatos de uma execução", "responses": {"200": {"description": "Detalhes da execução"}}}
                },
                "/api/v1/executions/{id}/cancel": {
                    "post": {"summary": "Cancelar execução em andamento", "responses": {"200": {"description": "Execução cancelada"}}}
                },
                "/api/v1/executions/{id}/artifacts": {
                    "get": {"summary": "Listar artefatos verificados e manifesto de uma execução", "responses": {"200": {"description": "Artefatos e manifesto"}}}
                },
                "/api/v1/executions/{id}/export": {
                    "get": {"summary": "Exportar ZIP completo da execução (arquivos, manifesto, checkpoints e registros)", "responses": {"200": {"description": "Arquivo ZIP"}}}
                },
                "/api/v1/artifacts/{id}/download": {
                    "get": {"summary": "Baixar artefato verificado individualmente", "responses": {"200": {"description": "Conteúdo do arquivo"}}}
                },
                "/api/v1/usage": {
                    "get": {"summary": "Consultar consumo real e estimado de tokens", "responses": {"200": {"description": "Relatório de consumo"}}}
                },
                "/api/v1/quotas": {
                    "get": {"summary": "Consultar cotas internas e cotas observadas dos provedores", "responses": {"200": {"description": "Estado das cotas"}}}
                },
            },
        }
