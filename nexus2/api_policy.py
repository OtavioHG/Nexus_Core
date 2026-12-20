"""Account-scoped API permissions, global cost-policy authorization, and request counters."""

import json
import time

from .core import Problem, bounded, encode, flag
from .finance import MODE_LABELS, build_diagnostic, evidence, verified_cost

FLAGS = {"automatic", "probe", "free", "consume_credits", "paid", "unknown_cost"}
DECLARATIONS = {"quota", "credits"}
LIMITS = {"daily", "monthly"}


def normalize_policy(data):
    if not isinstance(data, dict) or data.keys() - FLAGS - DECLARATIONS - LIMITS:
        raise Problem(400, "api_policy", "Política de API inválida.")
    result = {}
    for key, value in data.items():
        if value is None or key in DECLARATIONS and value == "unknown":
            continue
        if key in FLAGS:
            result[key] = flag(value, key)
        elif key in LIMITS:
            result[key] = bounded(value, 1, 100_000_000, key)
        elif value in ("yes", "no"):
            result[key] = value
        else:
            raise Problem(400, "api_policy", "Selecione Sim, Não ou Desconhecido.")
    return result


class APIPolicyManager:
    def __init__(self, store):
        self.store = store

    @staticmethod
    def save(db, provider, account, model, policy):
        db.execute("INSERT OR REPLACE INTO api_policies VALUES (?,?,?,?)",
                   (provider, account, model, encode(normalize_policy(policy))))

    def read(self, provider, model="", db=None):
        if db is None:
            with self.store.db() as connection:
                return self.read(provider, model, connection)
        entries = db.execute("SELECT model,spec FROM api_policies WHERE provider=? AND account=? AND model IN ('',?)",
                             (provider["id"], provider["account"], model))
        found = {row["model"]: json.loads(row["spec"]) for row in entries}
        return found.get("", {}), found.get(model, {}) if model else {}

    def authorize(self, provider, model, purpose, db=None, reserve=False, check_limits=True, policies=None,
                  info=None, cost_policy=None):
        if db is None:
            with self.store.db(reserve) as connection:
                return self.authorize(provider, model, purpose, connection, reserve, check_limits, policies,
                                      info, cost_policy)
        scopes = tuple(policies if policies is not None else self.read(provider, model["id"], db))
        info = evidence(model, provider) if info is None else info
        cost_policy = self.store.cost_policy(db) if cost_policy is None else cost_policy
        provider_label = provider.get("label") or provider["id"]

        proven = verified_cost(provider, model, info)
        effective_tier = proven
        if info["manual_cost"] == "paid":
            effective_tier = "paid"
        elif info["manual_cost"] == "unknown" and effective_tier != "paid":
            effective_tier = "unknown"
        is_local = effective_tier == "local"
        is_verified_free = effective_tier in {"free", "free_tier"}
        is_paid = effective_tier == "paid"
        is_unknown = effective_tier == "unknown"
        uses_credits = (not is_local) and (
            not is_verified_free
            or (effective_tier == "free_tier"
                and info["cost_details"].get("request_quota", {}).get("uses_credits") is not False)
        )

        # 1. Explicit per-account and per-model scope restrictions apply in every global mode.
        for level, scope in zip(("account", "model"), scopes, strict=True):
            origin_path = (
                f"Provedores → {provider_label} → Política da chave"
                if level == "account"
                else f"Biblioteca de modelos → {provider_label} / {model['id']} → Política de API"
            )
            policy_name = "Política da chave (Conta)" if level == "account" else "Política do modelo"
            if purpose in {"automatic", "decision"} and scope.get("automatic") is False:
                raise self.denied(
                    level, "automatic", "O roteamento automático foi bloqueado neste escopo.",
                    provider=provider, model=model, purpose=purpose, policy_name=policy_name,
                    config_origin=origin_path,
                    resolution=f"Abra {origin_path} e altere 'Permitir roteamento automático' para 'Sim' ou 'Não definido'."
                )
            if purpose in {"metadata", "probe"} and scope.get("probe") is False:
                raise self.denied(
                    level, "probe", "A consulta de disponibilidade foi bloqueada neste escopo.",
                    provider=provider, model=model, purpose=purpose, policy_name=policy_name,
                    config_origin=origin_path,
                    resolution=f"Abra {origin_path} e altere 'Permitir microtestes de disponibilidade' para 'Sim'."
                )
            if purpose == "probe" and level == "account" and scope.get("probe") is not True:
                raise self.denied(
                    level, "probe_opt_in", "Autorize microtestes para esta chave antes de inferir.",
                    provider=provider, model=model, purpose=purpose, policy_name=policy_name,
                    config_origin=origin_path, missing="probe",
                    resolution=f"Abra Provedores → {provider_label} → Política da chave e selecione 'Sim' em 'Permitir microtestes de disponibilidade'."
                )
            if purpose == "metadata":
                continue
            if not is_local and is_verified_free and scope.get("free") is False:
                raise self.denied(
                    level, "free", "O uso de modelos gratuitos foi bloqueado neste escopo.",
                    provider=provider, model=model, purpose=purpose, policy_name=policy_name,
                    config_origin=origin_path,
                    resolution=f"Abra {origin_path} e altere 'Permitir modelos gratuitos' para 'Sim' ou 'Não definido'."
                )
            if is_paid and scope.get("paid") is False:
                raise self.denied(
                    level, "paid", "O uso de modelos pagos foi bloqueado neste escopo.",
                    provider=provider, model=model, purpose=purpose, policy_name=policy_name,
                    config_origin=origin_path,
                    resolution=f"Abra {origin_path} e altere 'Permitir modelos pagos' para 'Sim' ou 'Não definido'."
                )
            if is_unknown and scope.get("unknown_cost") is False:
                raise self.denied(
                    level, "unknown_cost", "O uso de rotas com custo desconhecido foi bloqueado neste escopo.",
                    provider=provider, model=model, purpose=purpose, policy_name=policy_name,
                    config_origin=origin_path,
                    resolution=f"Abra {origin_path} e altere 'Permitir rotas com custo desconhecido' para 'Sim' ou 'Não definido'."
                )
            if uses_credits and scope.get("consume_credits") is False:
                raise self.denied(
                    level, "consume_credits", "O consumo de créditos foi bloqueado neste escopo.",
                    provider=provider, model=model, purpose=purpose, policy_name=policy_name,
                    config_origin=origin_path,
                    resolution=f"Abra {origin_path} e altere 'Permitir consumo de créditos' para 'Sim' ou 'Não definido'."
                )

        # 2. Global cost-policy authorization (Mode 2 Controlled & Mode 3 Free).
        if purpose != "metadata" and not is_local and cost_policy.get("mode") != "strict_free":
            mode = cost_policy.get("mode", "controlled")
            mode_label = MODE_LABELS.get(mode, mode)
            config_origin = f"Configurações → Política de custos e consumo ({mode_label})"
            paid_allowed = (
                scopes[1].get("paid") is True
                or scopes[0].get("paid") is True
                or cost_policy.get("allow_paid") is True
            )
            credits_allowed = (
                scopes[1].get("consume_credits") is True
                or scopes[0].get("consume_credits") is True
                or cost_policy.get("allow_credits") is True
            )
            unknown_allowed = (
                scopes[1].get("unknown_cost") is True
                or scopes[0].get("unknown_cost") is True
                or cost_policy.get("allow_unknown_cost") is True
            )
            if is_paid:
                if not paid_allowed:
                    reason = "O modelo é pago e não possui autorização para modelos pagos."
                    raise Problem(
                        403, "billing_policy", "Bloqueio de cobrança: " + reason,
                        origin="internal", eligibility="BLOCKED_PAID", rule="finance.paid_permission",
                        diagnostic=build_diagnostic(
                            provider, model, purpose,
                            policy=f"{mode_label} (Global / Chave)",
                            missing_permission="paid",
                            config_origin=config_origin,
                            reason=reason,
                            resolution=(
                                f"Ative 'Permitir modelos pagos' em Provedores → {provider_label} → Política da chave "
                                "(ou em Configurações → Política de custos e consumo) e autorize o consumo de créditos."
                            ),
                        ),
                    )
                if not credits_allowed:
                    reason = "O modelo pago exige autorização explícita para consumo de créditos."
                    raise Problem(
                        403, "billing_policy", "Bloqueio de cobrança: " + reason,
                        origin="internal", eligibility="BLOCKED_PAID", rule="finance.credits_required",
                        diagnostic=build_diagnostic(
                            provider, model, purpose,
                            policy=f"{mode_label} (Global / Chave)",
                            missing_permission="consume_credits",
                            config_origin=config_origin,
                            reason=reason,
                            resolution=(
                                f"Ative 'Permitir consumo de créditos' em Provedores → {provider_label} → Política da chave "
                                "ou em Configurações → Política de custos e consumo."
                            ),
                        ),
                    )
            elif is_unknown:
                if info["automatic_cost"] == "free_tier" and not (unknown_allowed and credits_allowed):
                    reason = "A franquia gratuita esgotou e não há autorização explícita para custo desconhecido e consumo de créditos."
                    raise Problem(
                        403, "billing_policy", "Bloqueio de cobrança: " + reason,
                        origin="internal", eligibility="BLOCKED_RATE_LIMIT", rule="finance.free_quota",
                        diagnostic=build_diagnostic(
                            provider, model, purpose,
                            policy=f"{mode_label} (Franquia esgotada)",
                            missing_permission="unknown_cost,consume_credits",
                            config_origin=config_origin,
                            reason=reason,
                            resolution=(
                                f"Aguarde a renovação da franquia gratuita ou autorize 'Permitir rotas com custo desconhecido' "
                                f"e 'Permitir consumo de créditos' em Provedores → {provider_label} → Política da chave "
                                "ou em Configurações → Política de custos e consumo."
                            ),
                        ),
                    )
                if not unknown_allowed:
                    reason = (
                        "Esta rota possui custo desconhecido ou variável (potencialmente cobrável) "
                        "e exige autorização explícita para rotas com custo desconhecido."
                    )
                    raise Problem(
                        403, "billing_policy", "Bloqueio de cobrança: " + reason,
                        origin="internal", eligibility="BLOCKED_UNKNOWN_COST", rule="finance.unknown_cost_permission",
                        diagnostic=build_diagnostic(
                            provider, model, purpose,
                            policy=f"{mode_label} (Global / Chave)",
                            missing_permission="unknown_cost",
                            config_origin=config_origin,
                            reason=reason,
                            resolution=(
                                f"Ative 'Permitir rotas com custo desconhecido' em Provedores → {provider_label} → Política da chave "
                                "(ou em Configurações → Política de custos e consumo)."
                            ),
                        ),
                    )
                if not credits_allowed:
                    reason = (
                        "Esta rota possui custo desconhecido ou variável (pode consumir créditos) "
                        "e exige autorização explícita para consumo de créditos."
                    )
                    raise Problem(
                        403, "billing_policy", "Bloqueio de cobrança: " + reason,
                        origin="internal", eligibility="BLOCKED_UNKNOWN_COST", rule="finance.credits_required",
                        diagnostic=build_diagnostic(
                            provider, model, purpose,
                            policy=f"{mode_label} (Global / Chave)",
                            missing_permission="consume_credits",
                            config_origin=config_origin,
                            reason=reason,
                            resolution=(
                                f"Ative 'Permitir consumo de créditos' em Provedores → {provider_label} → Política da chave "
                                "(ou em Configurações → Política de custos e consumo)."
                            ),
                        ),
                    )

        # 3. Financial / request rate limits (global, account, and model).
        if purpose == "metadata" or not check_limits:
            return
        global_limits = (
            []
            if is_local
            else [
                (scope_name, cost_policy[limit_key])
                for limit_key, scope_name in (("daily_limit", "daily"), ("monthly_limit", "monthly"))
                if cost_policy.get(limit_key) is not None
            ]
        )
        has_scope_limits = any(LIMITS.intersection(scope) for scope in scopes)
        if not global_limits and not has_scope_limits:
            return
        now = time.gmtime()
        day, month = time.strftime("%Y-%m-%d", now), time.strftime("%Y-%m", now)
        periods = {"daily": day, "monthly": month}

        for scope_name, limit_value in global_limits:
            period = periods[scope_name]
            row = db.execute("SELECT requests FROM global_windows WHERE scope=? AND period=?",
                             (scope_name, period)).fetchone()
            if row and row[0] >= limit_value:
                period_label = "diário" if scope_name == "daily" else "mensal"
                reason = f"Limite global {period_label} de {limit_value} chamadas (UTC) atingido."
                raise Problem(
                    429, "quota_exhausted", reason,
                    origin="internal", eligibility="BLOCKED_RATE_LIMIT", rule=f"global.{scope_name}",
                    diagnostic=build_diagnostic(
                        provider, model, purpose,
                        policy="Limite global de consumo",
                        missing_permission=f"global_{scope_name}_limit",
                        config_origin="Configurações → Política de custos e consumo",
                        reason=reason,
                        resolution="Aumente ou remova o limite diário/mensal em Configurações → Política de custos e consumo.",
                    ),
                )

        provider_id, account = provider["id"], provider["account"]
        scopes_with_limits = [("", scopes[0]), (model["id"], scopes[1])]
        for identity, scope in scopes_with_limits:
            for key in ("daily", "monthly"):
                if key not in scope:
                    continue
                period = periods[key]
                args = (provider_id, account, identity, period)
                row = db.execute("SELECT requests FROM api_windows WHERE provider=? AND account=? AND model=? AND period=?",
                                 args).fetchone()
                if row and row[0] >= scope[key]:
                    level_name = "modelo" if identity else "chave"
                    period_label = "diário" if key == "daily" else "mensal"
                    origin_path = (
                        f"Biblioteca de modelos → {provider_label} / {model['id']} → Política de API"
                        if identity
                        else f"Provedores → {provider_label} → Política da chave"
                    )
                    reason = f"Limite {period_label} de {scope[key]} chamadas configurado para esta {level_name} atingido."
                    raise Problem(
                        429, "quota_exhausted", "Limite de chamadas configurado para esta chave ou modelo.",
                        origin="internal", eligibility="BLOCKED_RATE_LIMIT",
                        rule=f"{'model' if identity else 'account'}.{key}",
                        diagnostic=build_diagnostic(
                            provider, model, purpose,
                            policy=f"Limite de chamadas ({'Modelo' if identity else 'Conta'})",
                            missing_permission=f"{'model' if identity else 'account'}_{key}_limit",
                            config_origin=origin_path,
                            reason=reason,
                            resolution=f"Ajuste o limite {period_label} em {origin_path}.",
                        ),
                    )

        if reserve:
            for scope_name, _ in global_limits:
                period = periods[scope_name]
                db.execute("DELETE FROM global_windows WHERE scope=? AND period<? AND length(period)=length(?)",
                           (scope_name, period, period))
                db.execute("INSERT INTO global_windows VALUES (?,?,1) ON CONFLICT DO UPDATE SET requests=requests+1",
                           (scope_name, period))
            for identity, scope in scopes_with_limits:
                for key in ("daily", "monthly"):
                    if key not in scope:
                        continue
                    period = periods[key]
                    args = (provider_id, account, identity, period)
                    db.execute("DELETE FROM api_windows WHERE provider=? AND account=? AND model=? "
                               "AND period<? AND length(period)=length(?)", (*args, period))
                    db.execute("INSERT INTO api_windows VALUES (?,?,?,?,1) ON CONFLICT DO UPDATE SET requests=requests+1",
                               args)

    @staticmethod
    def denied(level, rule, message, *, provider=None, model=None, purpose="manual", policy_name=None,
               config_origin=None, resolution=None, missing=None):
        scope = "Conta" if level == "account" else "Modelo"
        diagnostic = None
        if provider is not None and model is not None:
            diagnostic = build_diagnostic(
                provider, model, purpose,
                policy=policy_name or f"Política de API ({scope})",
                missing_permission=missing or rule,
                config_origin=config_origin or f"Política de API ({scope})",
                reason=message,
                resolution=resolution or "Ajuste a política da chave em Provedores ou a política do modelo na Biblioteca de modelos.",
            )
        return Problem(403, "api_policy", f"{scope}. {message}", origin="internal",
                       eligibility="BLOCKED_PROVIDER_POLICY", rule=f"{level}.{rule}",
                       diagnostic=diagnostic)
