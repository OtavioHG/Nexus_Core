"""NEXUS Quota Manager: distinguishes internal NEXUS quotas from external provider limits."""

import json
import time

from .core import encode
from .finance import policy_summary


class QuotaManager:
    def __init__(self, store, gateway, router):
        self.store = store
        self.gateway = gateway
        self.router = router

    def record_event(self, scope, code, *, provider=None, model=None, retry_after=None, detail=None):
        """Record an internal or provider quota/rate-limit event for observability."""
        try:
            with self.store.db(True) as db:
                db.execute(
                    "INSERT INTO quota_events(scope,provider,model,code,retry_after,detail,created) "
                    "VALUES (?,?,?,?,?,?,?)",
                    (scope, provider, model, code, retry_after, encode(detail or {}), time.time()),
                )
                db.execute("DELETE FROM quota_events WHERE created < ?", (time.time() - 86400 * 14,))
        except Exception:
            pass

    def status(self, *, api_key_id=None):
        now_gm = time.gmtime()
        day, month = time.strftime("%Y-%m-%d", now_gm), time.strftime("%Y-%m", now_gm)
        settings = self.store.settings()
        cp = settings["cost_policy"]

        with self.store.db() as db:
            global_rows = {
                (row["scope"], row["period"]): row["requests"]
                for row in db.execute("SELECT scope,period,requests FROM global_windows")
            }
            api_windows = [
                dict(row)
                for row in db.execute(
                    "SELECT provider,model,period,requests FROM api_windows WHERE period IN (?,?) ORDER BY provider,model",
                    (day, month),
                )
            ]
            recent_events = [
                dict(row) | {"detail": json.loads(row["detail"])}
                for row in db.execute(
                    "SELECT id,scope,provider,model,code,retry_after,detail,created "
                    "FROM quota_events ORDER BY id DESC LIMIT 30"
                )
            ]
            key_usage = None
            if api_key_id:
                key_usage = [
                    dict(row)
                    for row in db.execute(
                        "SELECT period,requests,tokens,estimated_tokens,updated FROM api_key_usage "
                        "WHERE key_id=? AND period IN (?,?)",
                        (api_key_id, day, month),
                    )
                ]

        providers_info = []
        now_mono = time.monotonic()
        for provider in self.gateway.providers():
            pid = provider["id"]
            rev = provider["revision"]
            with self.router.lock:
                provider_cooldown = max(0.0, self.router.provider_wait.get((pid, rev), 0.0) - now_mono)
                model_cooldowns = {
                    model_id: round(max(0.0, until - now_mono), 1)
                    for (p, r, model_id), (until, _, _, _) in self.router.health.items()
                    if p == pid and r == rev and until > now_mono
                }
            billing = json.loads(provider["billing"]) if isinstance(provider.get("billing"), str) else provider.get("billing")
            providers_info.append({
                "id": pid,
                "label": provider["label"],
                "kind": provider["kind"],
                "enabled": bool(provider["enabled"]),
                "blocked_billing": bool(provider["blocked"]),
                "internal_policy": provider.get("api_policy", {}),
                "provider_billing": billing,
                "provider_rate_limits": provider.get("rate_limits"),
                "cooldown_seconds": round(provider_cooldown, 1),
                "model_cooldowns": model_cooldowns,
            })

        return {
            "timestamp": time.time(),
            "internal_quotas": {
                "cost_policy": policy_summary(cp),
                "global_requests": {
                    "daily": {"period": day, "used": global_rows.get(("daily", day), 0), "limit": cp.get("daily_limit")},
                    "monthly": {"period": month, "used": global_rows.get(("monthly", month), 0), "limit": cp.get("monthly_limit")},
                },
                "scoped_windows": api_windows,
                "token_budgets": {
                    k: settings.get("adaptive", {}).get(k)
                    for k in ("task_budget", "agent_budget", "run_budget", "team_budget", "project_budget")
                },
                "api_key_usage": key_usage,
            },
            "provider_quotas": providers_info,
            "recent_events": recent_events,
        }
