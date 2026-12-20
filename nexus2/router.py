import math
import threading
import time
from dataclasses import dataclass

from .core import Problem, bounded, field, redact
from .finance import build_diagnostic, local_route

TRANSIENT = {"rate_limit", "upstream_server", "timeout", "connection", "dns", "empty", "interrupted"}
ROUTE_DENIALS = {"not_found", "authentication", "forbidden", "payment", "billing_policy",
                 "provider_disabled", "credential_missing", "capability", "route_changed", "hidden", "unavailable",
                 "api_policy", "quota_exhausted"}
COST_SCORE = {"free": 0, "local": 0, "free_tier": 1, "paid": 2, "variable": 2, "unknown": 2}


@dataclass(frozen=True)
class Route:
    mode: str = "auto"
    provider: str = ""
    model: str = ""

    @classmethod
    def read(cls, value):
        if not isinstance(value, dict):
            raise Problem(400, "route", "Configuração de rota inválida.")
        mode = value.get("mode", "auto")
        provider = field(value.get("provider", ""), 48, "provedor", empty=True)
        model = field(value.get("model", ""), 240, "modelo", empty=True)
        if mode not in ("auto", "manual") or mode == "manual" and not (provider and model):
            raise Problem(400, "route", "No modo manual, selecione provedor e modelo.")
        return cls(mode, provider, model)


class StreamRedactor:
    def __init__(self, secrets, output):
        self.secrets = secrets
        self.output = output
        self.tail = ""

    def send(self, part):
        buffer = redact(self.tail + part, self.secrets)
        keep = 0
        for secret in self.secrets:
            scan = min(len(secret) - 1, len(buffer))
            for size in range(scan, keep, -1):
                if buffer.endswith(secret[:size]):
                    keep = size
                    break
        self.tail = buffer[-keep:] if keep else ""
        visible = buffer[:-keep] if keep else buffer
        if visible:
            self.output(visible)

    def flush(self):
        if self.tail:
            self.output(self.tail)
            self.tail = ""


class Router:
    def __init__(self, store, gateway):
        self.store, self.gateway = store, gateway
        self.lock = threading.Lock()
        self.health = {}
        self.provider_wait = {}
        self.slots = threading.BoundedSemaphore(16)
        self.quotas = None

    def routes(self, route, remote, context, capability, preferred_tools, strict_free=False):
        providers = {item["id"]: item for item in self.gateway.providers()}
        if route.mode == "manual":
            snapshot, _, model = self.gateway.snapshot(route.provider, route.model)
            if not remote and not local_route(snapshot, model):
                raise Problem(403, "privacy", "O projeto permite apenas modelos locais.")
            denial = self.gateway.eligibility(snapshot, model, capability, "manual", strict_free=strict_free)
            if denial:
                raise denial
            if model["context"] and model["context"] < context:
                raise Problem(409, "context", "O contexto estimado excede o limite do modelo escolhido.")
            return [(snapshot, model)]
        candidates, denials, cooling = [], [], []
        with self.lock:
            now = time.monotonic()
            self.provider_wait = {key: wait for key, wait in self.provider_wait.items() if wait > now}
            for model in self.gateway.model_list(route.provider, active=True):
                p = providers.get(model["provider"])
                if (not p or route.provider and route.provider != p["id"] or not model["available"] or
                        not capability.issubset(model["caps"]) or not remote and not local_route(p, model) or
                        model["context"] and model["context"] < context):
                    continue
                verdict = model["operations"]["automatic"]
                if not verdict["allowed"]:
                    denials.append((COST_SCORE[model["verified_cost"]],
                                    Problem(verdict["status"], verdict["code"], verdict["message"],
                                            retry=verdict["retry_after"], origin=verdict.get("origin"),
                                            eligibility=verdict["eligibility"], rule=verdict.get("rule"),
                                            diagnostic=verdict.get("diagnostic"))))
                    continue
                if strict_free and model["eligibility"] != "ALLOWED_FREE":
                    denials.append((COST_SCORE[model["verified_cost"]],
                                    Problem(403, "billing_policy", "A rota automática exige custo zero comprovado.",
                                            origin="internal", eligibility="BLOCKED_UNKNOWN_COST",
                                            rule="finance.automatic",
                                            diagnostic=build_diagnostic(
                                                p, model, "automatic",
                                                policy="Modo 1 — Gratuito Estrito (Roteamento automático)",
                                                missing_permission="verified_zero_cost",
                                                config_origin="Configurações → Política de custos e consumo (Modo 1 — Gratuito Estrito)",
                                                reason="A rota automática está restrita a modelos com custo zero comprovado.",
                                                resolution="Altere o modo global para Controlado ou Livre em Configurações → Política de custos e consumo.",
                                            ))))
                    continue
                account = (p["id"], p["revision"])
                cooldown, failures, latency, successes = self.health.get((*account, model["id"]), (0, 0, 0, 0))
                wait = max(cooldown, self.provider_wait.get(account, 0)) - now
                if wait > 0:
                    cooling.append(wait)
                    continue
                score = (COST_SCORE[model["verified_cost"]], preferred_tools and "tools" not in model["caps"],
                         failures, latency or 1, -min(successes, 8), model["id"], p["id"])
                candidates.append((score, p, model))
        if not candidates:
            if cooling:
                raise Problem(429, "rate_limit", "Aguarde o prazo informado pelo provedor.", retry=min(cooling),
                              origin="internal", eligibility="BLOCKED_RATE_LIMIT", rule="router.cooldown")
            if denials:
                raise min(denials, key=lambda item: item[0])[1]
            raise Problem(409, "no_route", "Configure um provedor com modelo compatível ou aguarde a recuperação da rota.")
        return [(p, model) for _, p, model in sorted(candidates, key=lambda item: item[0])]

    def metrics(self, p, model):
        with self.lock:
            account = (p["id"], p["revision"])
            cooldown, failures, latency, successes = self.health.get((*account, model["id"]), (0, 0, 0, 0))
            return max(0, max(cooldown, self.provider_wait.get(account, 0)) - time.monotonic()), failures, latency, successes

    def note(self, p, model, error=None, elapsed=0, adaptive=False):
        with self.lock:
            account = (p["id"], p["revision"])
            identity = (*account, model["id"])
            if len(self.health) >= 4096 and identity not in self.health:
                del self.health[next(iter(self.health))]
            _, failures, latency, successes = self.health.get(identity, (0, 0, 0, 0))
            if error is None:
                self.health[identity] = (0, 0, elapsed if not latency else latency * .8 + elapsed * .2, successes + 1)
            elif error.code in {"invalid_result", "output_truncated"}:
                self.health[identity] = (0, failures + 1, latency, successes)
            elif error.code in TRANSIENT | {"quota_exhausted", "authentication", "payment", "tls"}:
                failures += 1
                delay = error.retry or 0
                if error.code in {"quota_exhausted", "authentication", "payment"}:
                    delay = max(delay, 60)
                elif error.code == "rate_limit":
                    delay = max(delay, 1)
                if failures >= 2:
                    delay = max(delay, min(60, 2 ** min(failures, 6)))
                until = time.monotonic() + delay
                self.health[identity] = (until, failures, latency, successes)
                if delay and (error.code in {"authentication", "payment"} or error.code == "rate_limit" and not adaptive):
                    if len(self.provider_wait) >= 256 and account not in self.provider_wait:
                        del self.provider_wait[next(iter(self.provider_wait))]
                    self.provider_wait[account] = max(self.provider_wait.get(account, 0), until)
        if error is not None and error.code in {"rate_limit", "quota_exhausted"} and self.quotas is not None:
            scope = "provider" if error.origin == "provider" else "internal"
            self.quotas.record_event(scope, error.code, provider=p["id"], model=model["id"],
                                     retry_after=error.retry, detail={"message": str(error)})

    def complete(self, project, route, messages, cancel, on_text=lambda _: None, on_route=lambda _: None,
                 *, tools=(), structured=False, require_tools=False, max_tokens=4096,
                 purpose=None, adaptive=False, expected=None, expected_model=None,
                 strict_free=False, on_dispatch=lambda: None, transfer_from="", financial_origin="", replacement=False):
        bounded(max_tokens, 32, 16384, "Limite de resposta")
        settings = self.store.settings() if not adaptive else {"fallback": False}
        secrets = self.store.redactions()
        messages = [message | {"content": redact(message.get("content", ""), secrets)} for message in messages]
        context = 0 if adaptive else math.ceil(sum(len(message["content"].encode()) for message in messages) / 3) + max_tokens
        required = {"chat"}
        if structured:
            required.add("json")
        if require_tools:
            required.add("tools")
        if adaptive and expected and expected_model and route.mode == "manual":
            candidates = [(expected, expected_model)]
        else:
            remote = settings.get("remote", True) and self.store.project(project)["settings"]["remote"]
            if route.mode == "auto":
                strict_free |= settings.get("cost_policy", {}).get("mode") == "strict_free"
            candidates = self.routes(route, remote, context, required, bool(tools), strict_free)
        attempts = candidates[:3] if settings["fallback"] and route.mode == "auto" else candidates[:1]
        if not self.slots.acquire(blocking=False):
            raise Problem(503, "busy", "O limite de chamadas simultâneas foi atingido.")
        last = None
        try:
            for index, (provider, model) in enumerate(attempts):
                cancel.check()
                low_risk = local_route(provider, model) or (
                    model.get("verified_cost") == "free" and model["eligibility"] == "ALLOWED_FREE")
                with self.lock:
                    wait = self.provider_wait.get((provider["id"], provider["revision"]), 0) - time.monotonic()
                if wait > 0:
                    last = Problem(429, "rate_limit", "Aguarde o prazo informado pelo provedor.", retry=wait)
                    continue
                for repeat in range(2 if low_risk and route.mode == "auto" else 1):
                    started = False
                    filtering = StreamRedactor(secrets, on_text)
                    begin = time.monotonic()

                    def visible(part):
                        nonlocal started
                        if not started:
                            if not part.strip():
                                return
                            on_route({"provider": provider["id"], "requested": model["id"]})
                            started = True
                        filtering.send(part)

                    try:
                        toolset = tools if "tools" in model["caps"] else ()
                        if require_tools and not toolset:
                            raise Problem(409, "capability", "A tarefa exige um modelo com ferramentas habilitadas.")
                        result = self.gateway.generate(provider["id"], model["id"], messages, cancel, visible,
                                                       project=project, expected=expected or provider, tools=toolset,
                                                       structured=structured, max_tokens=max_tokens,
                                                       purpose=purpose or ("automatic" if route.mode == "auto" else "manual"),
                                                       adaptive=adaptive, strict_free=strict_free,
                                                       on_dispatch=on_dispatch, transfer_from=transfer_from,
                                                       financial_origin=financial_origin, replacement=replacement or index > 0)
                        filtering.flush()
                        if not adaptive and result["finish_reason"] not in {"length", "max_tokens"}:
                            self.note(provider, model, elapsed=time.monotonic() - begin)
                        result["text"] = redact(result["text"], secrets)
                        result["provider"], result["requested"] = provider["id"], model["id"]
                        result["model"] = redact(result["model"], secrets)
                        for call in result["calls"]:
                            call["args"] = redact(call["args"], secrets)
                            call["name"] = redact(call["name"], secrets)
                            call["id"] = redact(call["id"], secrets)
                        if structured:
                            from .gateway import object_json
                            result["json"] = object_json(result["text"])
                        result["tools_enabled"] = bool(toolset)
                        return result
                    except Problem as error:
                        cancel.check()
                        if started:
                            filtering.flush()
                        last = error
                        self.note(provider, model, error, adaptive=adaptive)
                        if started or route.mode == "manual":
                            raise
                        if (error.code not in (TRANSIENT | ROUTE_DENIALS) or
                                not (strict_free or low_risk) and error.code not in (ROUTE_DENIALS | {"rate_limit"})):
                            raise
                        delay = max(.15 * 2 ** repeat, error.retry or 0)
                        if (repeat == 0 and low_risk and error.code in {"rate_limit", "upstream_server", "connection", "dns"}
                                and delay <= .75):
                            if cancel.event.wait(delay):
                                cancel.check()
                            continue
                        break
            raise last or Problem(409, "no_route", "Nenhuma rota disponível.")
        finally:
            self.slots.release()
