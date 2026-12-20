"""Explicitly authorized agent routing and bounded recovery."""

import json
import threading
import time
from dataclasses import asdict

from .core import Cancel, Problem, bounded, field, flag, identifier, redact
from .decision_engine import DECISION_LEVELS, HybridDecisionEngine, normalize_decision_level
from .finance import catalog_cost, evidence, local_route
from .router import COST_SCORE, Route
from .token_intelligence import ContextManager, ExecutionTelemetry, estimate, output_limit

MODES = {"fixed", "fallback", "adaptive", "auto"}
RANGES = {"input": (256, 262144), "output": (32, 16384), "reasoning_reserve": (0, 8192),
          "task_budget": (256, 5_000_000), "agent_budget": (256, 10_000_000), "run_budget": (256, 50_000_000),
          "team_budget": (256, 100_000_000), "project_budget": (256, 500_000_000),
          "attempts": (1, 6), "timeout": (10, 600)}
RECOVERABLE = {"output_truncated", "context", "rate_limit", "quota_exhausted", "payment", "authentication",
               "upstream_server", "timeout", "connection", "dns", "tls", "interrupted", "protocol", "empty",
               "capability", "not_found", "model", "provider", "hidden", "unavailable", "credential_missing",
               "provider_disabled", "route_changed", "billing_policy", "api_policy", "artifact_format",
               "busy", "invalid_result"}
RETRY_SAME = {"output_truncated", "context", "upstream_server", "connection", "dns", "timeout", "interrupted",
              "protocol", "empty", "rate_limit", "artifact_format", "busy", "invalid_result"}
DEFAULT = {"mode": "fixed", "allow_switch": False, "recovery": "manual", "tokens": "auto", "attempts": 3,
           "decision_level": "MEDIUM", "alternates": [], "providers": []}


def routing_config(data, global_settings=False):
    allowed = RANGES.keys() | DEFAULT.keys()
    allowed = allowed | {"decision_route", "restart"} if global_settings else allowed - {"run_budget", "team_budget", "project_budget"}
    if not isinstance(data, dict) or data.keys() - allowed:
        raise Problem(400, "adaptive", "Configuração adaptativa inválida.")
    spec = {}
    for key, value in data.items():
        if value is None:
            continue
        if key in RANGES:
            spec[key] = bounded(value, *RANGES[key], key)
        elif key in {"allow_switch", "restart"}:
            spec[key] = flag(value, key)
        elif key == "decision_level":
            spec[key] = normalize_decision_level(value)
        elif key in {"mode", "recovery", "tokens"}:
            if value not in (MODES if key == "mode" else ("manual", "auto")):
                raise Problem(400, "adaptive", "Estratégia de execução inválida.")
            spec[key] = value
        elif key == "providers":
            if not isinstance(value, list) or len(value) > 48:
                raise Problem(400, "adaptive", "Lista de provedores inválida.")
            spec[key] = sorted({identifier(item) for item in value})
        elif key == "alternates":
            if not isinstance(value, list) or len(value) > 16:
                raise Problem(400, "adaptive", "Lista de modelos alternativos inválida.")
            spec[key] = [asdict(route) for route in dict.fromkeys(manual_route(item) for item in value)]
        elif key == "decision_route":
            spec[key] = asdict(manual_route(value))
    return spec


def manual_route(value):
    route = Route.read(value)
    if route.mode != "manual":
        raise Problem(400, "adaptive", "Escolha um provedor e um modelo explícitos.")
    return route


def profile_config(global_config, profile, task=None):
    limits = DEFAULT | global_config | profile.get("adaptive", {})
    for scope_key in ("run_budget", "team_budget", "project_budget"):
        if scope_key in global_config:
            limits[scope_key] = global_config[scope_key]
    for key, value in (task or {}).get("limits", {}).items():
        limits[key] = min(limits.get(key, value), value)
    return limits


DecisionEngine = HybridDecisionEngine


class AdaptiveModelRouter:
    def __init__(self, store, router):
        self.store, self.router = store, router
        self.gateway = router.gateway
        self.decision = HybridDecisionEngine(router)
        self.telemetry = ExecutionTelemetry(store)

    def candidates(self, project, preferred, config, required, switch, current=None):
        remote = self.store.settings()["remote"] and self.store.project(project)["settings"]["remote"]
        routes = [Route.read(item) for item in config["alternates"]] if switch else []
        if switch and config["mode"] == "auto":
            for key in config["providers"]:
                listing = sorted((model for model in self.gateway.model_list(key, active=True)
                                  if required.issubset(model["caps"]) and model["operations"]["automatic"]["allowed"]),
                                 key=lambda model: (COST_SCORE[catalog_cost(model)], "tools" not in model["caps"],
                                                    "reasoning" not in model["caps"], -(model["context"] or 0)))
                routes.extend(Route("manual", key, model["id"]) for model in listing[:24])
        routes = list(dict.fromkeys([preferred, *routes]))
        candidates, denied = [], {}
        for route in routes:
            if route.mode == "auto":
                try:
                    choices = self.router.routes(route, remote, 0, required, False)
                    if not switch:
                        choices = choices[:1]
                except Problem as error:
                    denied[route] = error
                    continue
            else:
                choices = [(None, {"provider": route.provider, "id": route.model})]
            for _, item in choices:
                try:
                    provider, _, model = self.gateway.snapshot(item["provider"], item["id"])
                    switched = (provider["id"], model["id"]) != (preferred.provider, preferred.model)
                    auto = route.mode == "auto" or preferred.mode == "auto" or switched
                    if switched and route != preferred and provider["id"] not in config["providers"]:
                        raise Problem(403, "route_permission", "Provedor fora da lista autorizada.")
                    original = current or preferred
                    if original.provider and provider["id"] != original.provider and not config["transfer"]:
                        raise Problem(403, "privacy", "O projeto restringe a transferência para outro provedor.")
                    if not remote and not local_route(provider, model):
                        raise Problem(403, "privacy", "O projeto permite apenas modelos locais.")
                    if provider["kind"] == "openrouter" and model["id"] in {"openrouter/free", "openrouter/auto"}:
                        raise Problem(409, "capability", "Use um identificador que fixe o modelo para este agente.")
                    denial = self.gateway.eligibility(provider, model, required, "automatic" if auto else "manual",
                                                      strict_free=config["strict_free"])
                    if denial:
                        raise denial
                    routed = Route("manual", provider["id"], model["id"])
                    if all(entry[0] != routed for entry in candidates):
                        candidates.append((routed, provider, model, auto))
                except Problem as error:
                    denied[Route("manual", item["provider"], item["id"])] = error
        return candidates, denied


class RecoveryEngine:
    def __init__(self, adaptive, run, task, profile, cancel, event, checkpoint, timeout):
        self.adaptive = adaptive
        self.store, self.gateway, self.router = adaptive.store, adaptive.gateway, adaptive.router
        self.run, self.task, self.profile, self.cancel = run, task, profile, cancel
        self.event = event
        self.deadline = time.monotonic() + timeout
        self.checkpoint = checkpoint.copy()
        self.checkpoint.pop("retry_at", None)
        self.checkpoint.setdefault("deadline_at", time.time() + timeout)
        policy = run["spec"].get("adaptive", {})
        self.config = profile_config(policy, profile, task)
        self.secrets = self.store.redactions()
        pref = Route.read(profile.get("route") or run["spec"]["route"])
        self.preferred = Route.read(task["route"]) if task.get("route") else pref
        self.current = Route.read(checkpoint["route"]) if checkpoint.get("route") else None
        self.failures = checkpoint.get("failures", 0)
        self.usage = dict(checkpoint.get("usage", {}))
        self.meta = checkpoint.get("last_model")
        self.decider_used = checkpoint.get("decision_used", False)
        self.complexity = min(3, (estimate(run["prompt"] + task["prompt"]) >= 800)
                              + len(task["depends"]) + int(task["agent"] in {"coordinator", "fullstack"}))

    def complete(self, messages, *, tools=(), max_tokens=4096, validate=None):
        cfg = self.config | {"transfer": self.store.project(self.run["project"])["settings"]["route_transfer"]}
        if cfg["tokens"] == "manual":
            cap = cfg.get("output", max_tokens)
        else:
            cap = min(cfg.get("output", 16384), max_tokens)
        required = {"chat"}
        live = self.store.settings()
        live_allowed = live.get("adaptive", {}).get("allow_switch", False) if "allow_switch" not in self.profile.get("adaptive", {}) else True
        switch = (cfg["allow_switch"] and live_allowed and live["fallback"] and
                  cfg["mode"] != "fixed" and not self.task.get("route"))
        automatic_recovery = cfg["recovery"] == "auto"
        project = self.run["project"]
        origin = self.current or (Route.read(self.task["route_origin"]) if self.task.get("route_origin") else None)
        origin_id = self.preferred.provider or (origin.provider if origin else "")
        cfg["strict_free"] = live.get("cost_policy", {}).get("mode") == "strict_free"
        for candidate in {origin_id, origin.provider if origin else ""} - {""}:
            try:
                cfg["strict_free"] |= bool(self.gateway.snapshot(candidate)[0]["blocked"])
            except Problem:
                continue
        eligible, denied = self.adaptive.candidates(project, self.preferred, cfg, required, switch, origin)
        for candidate in cfg["alternates"] if switch else ():
            route = Route.read(candidate)
            if route in denied:
                self.event("route_denied", "denied", {"reason": denied[route].code, "route": asdict(route)})
        if not eligible:
            error = next(iter(denied.values()), Problem(409, "no_route", "Nenhuma rota autorizada está disponível."))
            self.event("decision", "denied", {"reason": error.code})
            raise error
        options = {route: (provider, model, auto) for route, provider, model, auto in eligible}
        by_id = {(route.provider, route.model): route for route in options}
        ranked = self.adaptive.decision.rank([(p, m) for p, m, _ in options.values()],
                                             self.task, tools, self.complexity,
                                             (self.preferred.provider, self.preferred.model),
                                             level=cfg.get("decision_level"))
        order = [by_id[p["id"], m["id"]] for _, p, m, _ in ranked]
        if cfg["mode"] == "fallback" or not switch:
            order = list(options)
        first = self.current if self.current in options else order[0]
        if self.current and self.current not in options and not switch:
            raise denied.get(self.current, Problem(403, "route_permission", "A rota do checkpoint deixou de ser autorizada."))
        cfg["strict_free"] |= bool(options[first][0]["blocked"])
        if not self.current and switch and cfg["mode"] == "auto":
            first = self.specialized(cfg, ranked[:4], order[0]) or first
        reason = "checkpoint_route" if self.current else (
            "adaptive_rank" if switch and first != self.preferred and cfg["mode"] in {"adaptive", "auto"}
            else "profile_selection")
        if self.current and first != self.current:
            reason = denied.get(self.current, Problem(409, "unavailable", "")).code
        pending = [first]
        if switch:
            failed = {tuple(item) for item in self.checkpoint.get("failed_routes", [])}
            pending.extend(route for route in order if route != first and (route.provider, route.model) not in failed)
        last = None
        tried = set()
        continued = False
        while pending:
            self.cancel.check()
            route = pending.pop(0)
            if self.failures >= cfg["attempts"]:
                break
            same = route in tried
            if same and continued:
                continue
            continued |= same
            tried.add(route)
            provider, model, auto = options[route]
            selected_tools = tools if "tools" in model["caps"] else ()
            chosen = messages
            # Provider-native tool transcripts stay with the model that generated them.
            if self.current and self.current != route:
                chosen = messages[:2]
            max_output = min(cap, output_limit(provider, model))
            if "reasoning" in model["caps"] and cfg["tokens"] == "auto":
                max_output = min(output_limit(provider, model), cfg.get("output", 16384),
                                 max_output + cfg.get("reasoning_reserve", 512))
            if same and last and last.code == "output_truncated" and cfg["tokens"] == "auto":
                max_output = min(max_output * 2, output_limit(provider, model), cfg.get("output", 16384))
            partial = self.checkpoint.get("partial", "") if same or self.current == route else ""
            truncated = last.code == "output_truncated" if last else self.checkpoint.get("last_error") == "output_truncated"
            stitch = bool(partial and not selected_tools and not validate and "```" not in partial and truncated)
            if stitch:
                chosen = chosen + [{"role": "assistant", "content": partial},
                                   {"role": "user", "content": "Continue a resposta exatamente após o trecho anterior."}]
            elif last or self.checkpoint.get("stage") == "recovering":
                artifacts = self.store.rows("SELECT path FROM task_artifacts WHERE run=? AND task=? ORDER BY path",
                                            self.run["id"], self.task["id"])
                paths = ", ".join(item["path"] for item in artifacts)
                chosen = chosen + [{"role": "user", "content":
                                    "Retome a tarefa a partir dos arquivos e checkpoints consolidados. "
                                    "Consulte arquivos antes de recriá-los. Entregue um resultado completo." +
                                    (" Arquivos já registrados na tarefa: " + paths if paths else "")}]
            window = model["context"] or 131072
            if cfg["tokens"] == "auto":
                predicted = estimate(chosen) + (estimate(selected_tools) if selected_tools else 0)
                max_output = min(max_output, max(32, window - min(predicted, window * 3 // 4)))
            limit = min(cfg.get("input", 32768), window - max_output)
            if same and last and last.code == "context":
                limit //= 2
            call = None
            dispatched = False
            begin = time.monotonic()

            def dispatch_mark():
                nonlocal dispatched
                dispatched = True

            before = self.current
            try:
                wait = self.router.metrics(provider, model)[0]
                if wait > 0:
                    if not same or wait > min(8, self.deadline - time.monotonic()):
                        raise Problem(429, "cooldown", "A rota está em período de espera.", retry=wait)
                    if self.cancel.event.wait(wait):
                        self.cancel.check()
                chosen, size, compacted = ContextManager.fit(chosen, selected_tools, limit)
                if stitch and not any(message.get("content") == partial for message in chosen):
                    stitch = False
                info = evidence(model, provider)
                account_policy, model_policy = self.gateway.api_policies.read(provider, model["id"])
                detail = {"reason": reason, "strategy": cfg["mode"], "compacted": compacted,
                          "financial": {key: info[key] for key in ("effective_cost", "cost_source", "cost_conflict")},
                          "quota": model_policy.get("quota", account_policy.get("quota", "unknown"))}
                ranked_metrics = next(metrics for _, p, item, metrics in ranked
                                      if (p["id"], item["id"]) == (route.provider, route.model))
                choice = {"engine": "local", "reason": reason, "route": asdict(route), "ranking": ranked_metrics,
                          "previous": asdict(before) if before else None}
                checkpoint = self.checkpoint | {
                    "route": asdict(route), "stage": "recovering" if last else "running",
                    "failures": self.failures, "usage": self.usage,
                    "strict_free": cfg["strict_free"], "decision_used": self.decider_used}
                call = self.adaptive.telemetry.reserve(self.run, self.task, provider, model, size, max_output, cfg,
                                                       detail, choice=choice, checkpoint=checkpoint)
                self.current, self.checkpoint = route, checkpoint
                result = self.router.complete(project, route, chosen, self.cancel, tools=selected_tools,
                                              max_tokens=max_output, purpose="automatic" if auto else "manual",
                                              adaptive=True, expected=provider, expected_model=model,
                                              strict_free=cfg["strict_free"], on_dispatch=dispatch_mark,
                                              transfer_from=(before or origin or self.preferred).provider,
                                              financial_origin=origin_id,
                                              replacement=switch and route != (before or self.preferred))
                finish = result["finish_reason"]
                if finish in {"length", "max_tokens", "max_output_tokens"}:
                    error = Problem(422, "output_truncated", "A resposta atingiu o limite de saída.")
                    error.completion = result
                    raise error
                if finish in {"content_filter", "safety", "refusal", "blocked"} or validate and not validate(result):
                    error = Problem(422, "invalid_result", "A resposta não atende ao formato ou à validação da tarefa.")
                    error.completion = result
                    raise error
                if stitch:
                    result["text"] = partial + result["text"]
                self.router.note(provider, model, elapsed=time.monotonic() - begin)
                self.record(result, route, call, begin, dispatched)
                return result
            except Problem as error:
                last = error
                payload = getattr(error, "completion", {})
                if error.code in {"invalid_result", "output_truncated"}:
                    self.router.note(provider, model, error)
                self.failures += 1
                self.record(payload, route, call, begin, dispatched, error)
                self.cancel.check()
                reason = error.code
                if reason in {"token_budget", "cancelled"} or (reason not in RECOVERABLE and reason != "cooldown"):
                    raise
                if not switch:
                    pending.clear()
                if (automatic_recovery and reason in RETRY_SAME and not same and
                        (not pending or reason in {"context", "artifact_format", "invalid_result"})):
                    delay = max(.15 * 2 ** min(self.failures - 1, 5), error.retry or 0)
                    if delay < self.deadline - time.monotonic() and self.failures < cfg["attempts"]:
                        if delay > .75 and not pending:
                            self.checkpoint["retry_at"] = time.time() + delay
                            self.event("route_checkpoint", "done", self.checkpoint, internal=True)
                            self.event("recovery", "recovering", {"reason": reason, "strategy": "deferred", "delay": delay})
                            raise Problem(429, "recovery_deferred", "A recuperação aguarda o prazo do provedor.", retry=delay)
                        if delay <= .75:
                            self.event("recovery", "recovering", {"reason": reason, "strategy": "same_model", "delay": delay})
                            if self.cancel.event.wait(delay):
                                self.cancel.check()
                            pending.insert(0, route)
                if pending and self.failures < cfg["attempts"]:
                    self.event("recovery", "recovering", {"reason": reason, "next": asdict(pending[0])})
        raise last or Problem(409, "recovery_limit", "Limite de tentativas de recuperação atingido.")

    def record(self, result, route, call, begin, dispatched, error=None):
        usage = result.get("usage", {})
        for key, value in usage.items():
            self.usage[key] = self.usage.get(key, 0) + value
        partial = ""
        if error:
            partial = redact(result.get("text") or self.checkpoint.get("partial", ""), self.secrets)[:8000]
        model = {"provider": route.provider, "requested": route.model,
                 "model": redact(result.get("model") or route.model, self.secrets),
                 "finish_reason": result.get("finish_reason"), "usage": dict(self.usage)}
        if dispatched:
            self.meta = model
        if error and dispatched:
            failed_routes = self.checkpoint.setdefault("failed_routes", [])
            identity = [route.provider, route.model]
            if identity not in failed_routes:
                failed_routes.append(identity)
        self.checkpoint |= {"failures": self.failures, "partial": partial,
                            "stage": "recovering" if error else "validated_response", "usage": dict(self.usage),
                            "last_model": self.meta, "last_error": error.code if error else None}
        self.adaptive.telemetry.finish(call, {"model": model["model"], "usage": usage,
                                             "finish_reason": model["finish_reason"],
                                             "elapsed_ms": round((time.monotonic() - begin) * 1000)},
                                       error=error.public() if error else None, checkpoint=self.checkpoint,
                                       dispatched=dispatched)
        if call is None:
            self.event("route_checkpoint", "done", self.checkpoint, internal=True)

    def specialized(self, cfg, ranked, local):
        candidate = cfg.get("decision_route")
        level = cfg.get("decision_level", "MEDIUM")
        if self.decider_used or not self.adaptive.decision.should_use_specialized(
                level, self.complexity, len(ranked), candidate):
            return None
        self.decider_used = True
        self.checkpoint["decision_used"] = True
        self.event("route_checkpoint", "done", self.checkpoint, internal=True)
        route = Route.read(candidate)
        call = None
        timer = None
        dispatched = False

        def dispatch_mark():
            nonlocal dispatched
            dispatched = True

        try:
            provider, _, model = self.gateway.snapshot(route.provider, route.model)
            metrics = {"complexity": self.complexity, "options": {
                f"option_{i}": metrics for i, (_, _, _, metrics) in enumerate(ranked)}}
            call = self.adaptive.telemetry.reserve(self.run, self.task, provider, model, estimate(metrics) + 192,
                                                    256, cfg, {"purpose": "decision"})
            signal = Cancel()
            timer = threading.Timer(4, signal.stop)
            timer.daemon = True
            with self.cancel.interrupt(signal.stop):
                timer.start()
                choice, usage = self.gateway.decide(self.run["project"], route, metrics, signal,
                                                    strict_free=cfg["strict_free"], on_dispatch=dispatch_mark)
            _, selected_provider, selected_model, _ = ranked[int(choice.removeprefix("option_"))]
            selected = Route("manual", selected_provider["id"], selected_model["id"])
            self.adaptive.telemetry.finish(call, {"usage": usage})
            self.event("decision", "done", {"engine": "specialized", "route": asdict(selected),
                                            "local": asdict(local), "choice": choice})
            return selected
        except Exception as failure:
            error = failure if isinstance(failure, Problem) else Problem(
                502, "decision_internal", "O adaptador de decisões falhou.")
            self.adaptive.telemetry.finish(call, {}, error=error.public(), dispatched=dispatched)
            self.cancel.check()
            self.event("decision", "fallback", {"engine": "local", "reason": error.code, "route": asdict(local)})
            return None
        finally:
            if timer:
                timer.cancel()
