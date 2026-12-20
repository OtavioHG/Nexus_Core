"""Opt-in availability checks, independent of financial classification."""

import json
import threading
import time
from urllib.parse import quote, urlsplit

from .core import Cancel, Problem, encode, flag
from .finance import evidence, local_route, verified_cost
from .gateway import decode_body, error_frame
from .model_capabilities import probe_limit

STATES = {
    "rate_limit": "rate_limited", "quota_exhausted": "quota_exhausted", "payment": "unknown",
    "authentication": "invalid_authentication", "credential_missing": "invalid_authentication",
    "not_found": "model_missing", "model": "model_missing", "provider": "unavailable", "capability": "incompatible",
    "unavailable": "unavailable", "provider_disabled": "unavailable", "forbidden": "unavailable",
    "upstream_server": "temporary_error", "timeout": "temporary_error", "connection": "temporary_error",
    "dns": "temporary_error", "tls": "temporary_error", "interrupted": "temporary_error"
}


class MicroProbe:
    def __init__(self, store, gateway):
        self.store, self.gateway = store, gateway
        self.lock = threading.Lock()
        self.active = set()

    def run(self, project, key, model_id, data):
        infer = flag(data.get("infer", False), "microteste de inferência")
        try:
            provider, token, model = self.gateway.snapshot(key, model_id)
        except Problem as error:
            if error.code not in STATES:
                raise
            return self.local_state(error)
        scope = "probe" if infer else "metadata"
        identity = (key, model_id, provider["account"])
        if not local_route(provider, model) and not (
                self.store.settings()["remote"] and self.store.project(project)["settings"]["remote"]):
            raise Problem(403, "privacy", "O projeto permite apenas modelos locais.")
        denial = self.gateway.eligibility(provider, model, {"chat"}, scope, check_limits=False)
        if denial:
            if denial.code in STATES:
                return self.local_state(denial)
            raise denial
        with self.lock:
            saved = self.store.rows("SELECT result FROM model_probes WHERE (provider,model,account,revision)=(?,?,?,?) "
                                    "AND expires>?", *identity, provider["revision"], time.time(), decoded=("result",))
            if saved:
                prior = saved[0]["result"]
                if (prior.get("model_updated"), prior.get("evidence_checked")) == (
                        model["updated"], model.get("evidence_checked")) and (
                        not infer or prior["method"] == "inference"):
                    return prior | {"cached": True}
            if identity in self.active or len(self.active) >= 4:
                return {"state": "unknown", "result": "NOT_TESTED", "reason": "in_progress", "cached": False}
            self.active.add(identity)
        try:
            begin = time.monotonic()
            result = {"state": "unknown", "result": "NOT_TESTED", "method": "catalog", "checked": time.time(),
                      "cached": False, "model_updated": model["updated"],
                      "evidence_checked": model.get("evidence_checked"),
                      "verified_cost": verified_cost(provider, model, evidence(model, provider))}
            delay = 300
            method = "metadata"
            attempt = Cancel()
            timer = threading.Timer(12, attempt.stop)
            timer.daemon = True
            timer.start()
            try:
                if not provider["enabled"]:
                    raise Problem(403, "provider_disabled", "Provedor desativado.")
                if provider["kind"] == "groq" and not infer:
                    path = urlsplit(provider["base"]).path + "/models/" + quote(model_id, safe="")
                    with self.gateway.transport.open(provider, self.store.reveal(token), path, None, attempt) as response:
                        raw = decode_body(response)
                    error_frame(raw)
                    result |= {"method": "metadata", "listed": raw.get("id") == model_id}
                elif infer:
                    method = result["method"] = "inference"
                    cap = probe_limit(provider["kind"], model)
                    answer = self.gateway.generate(key, model_id, [{"role": "user", "content": "Responda OK."}],
                                                   attempt, lambda _: None, project=project, expected=provider,
                                                   max_tokens=cap, purpose=scope, adaptive=True)
                    status = "available" if (answer["text"].strip().rstrip(".").upper() == "OK"
                                             and answer["finish_reason"] not in {"length", "max_tokens"}) else "unknown"
                    result |= {"state": status, "limit": cap, "usage": answer["usage"],
                               "result": "PASS" if status == "available" else "FAIL",
                               "upstream_status": answer["upstream_status"], "authentication": "accepted",
                               "response_streamed": answer["response_streamed"]}
                elif provider["verified"] and provider["checked"] and time.time() - provider["checked"] < 300:
                    result["listed"] = bool(model["available"] and model["source"] == "api")
                    if not model["available"]:
                        result["state"] = "unavailable"
            except Problem as error:
                if error.code in {"billing_policy", "api_policy", "privacy", "route_changed"}:
                    raise
                if error.code == "cancelled" and attempt.event.is_set():
                    error = Problem(504, "timeout", "O microteste atingiu o prazo de 12 segundos.", origin="transport")
                result |= {"state": STATES.get(error.code, "unknown"), "method": method, "reason": error.code,
                           "result": "FAIL", "origin": error.origin,
                           "upstream_status": getattr(error, "upstream_status", None),
                           "authentication": "rejected" if error.code == "authentication" else "unconfirmed"}
                delay = max(60, error.retry or 0)
            finally:
                timer.cancel()
            result |= {"expires": time.time() + delay, "latency_ms": round((time.monotonic() - begin) * 1000, 1)}
            with self.store.db(True) as db:
                db.execute("INSERT OR REPLACE INTO model_probes SELECT ?,?,?,?,?,? FROM providers "
                           "WHERE id=? AND revision=? AND EXISTS (SELECT 1 FROM models WHERE provider=? AND id=?)",
                           (*identity, provider["revision"], encode(result), result["expires"],
                            key, provider["revision"], key, model_id))
            return result
        finally:
            with self.lock:
                self.active.discard(identity)


    @staticmethod
    def local_state(error):
        result = {"state": STATES[error.code], "reason": error.code, "method": "catalog",
                  "checked": time.time(), "cached": False, "result": "BLOCKED", "origin": error.origin,
                  "upstream_status": getattr(error, "upstream_status", None)}
        if error.diagnostic:
            result["diagnostic"] = error.diagnostic
        return result
