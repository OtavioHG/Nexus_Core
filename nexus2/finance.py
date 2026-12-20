"""Catalog evidence and the provider's opt-in billing policy."""

import json
import re
import time
from decimal import Decimal, InvalidOperation

from .core import COST_MODES, DEFAULT_COST_POLICY, Problem

COSTS = ("free", "free_tier", "paid", "variable", "unknown", "local")
OVERRIDES = ("automatic", "free", "paid", "unknown")
MODE_LABELS = {
    "strict_free": "Modo 1 — Gratuito Estrito",
    "controlled": "Modo 2 — Controlado",
    "free": "Modo 3 — Livre",
}
CATALOG_TTL = 1800
LOCAL = {"ollama", "lmstudio", "local"}
OPENROUTER_BASE = "https://openrouter.ai/api/v1"
GROQ_PRICES = "https://console.groq.com/docs/models.md"

# These references explain the commercial context, independently of account eligibility.
COMMERCIAL = {
    "groq": ("https://console.groq.com/docs/billing-faqs",
             "A Groq oferece planos Free e Developer. O catálogo não identifica o plano da chave."),
    "nvidia": ("https://build.nvidia.com/explore",
               "A NVIDIA oferece endpoints gratuitos de desenvolvimento. O catálogo da API não informa a cobertura desta conta."),
    "gemini": ("https://ai.google.dev/gemini-api/docs/pricing",
               "O preço pode depender do modelo e do plano do projeto."),
    "deepseek": ("https://api-docs.deepseek.com/quick_start/pricing/",
                 "A API DeepSeek publica cobrança por tokens."),
}

MODEL_FIELDS = (
    "m.*, e.cost AS evidence_cost,e.source AS evidence_source,e.checked AS evidence_checked,"
    "e.details AS evidence_details,o.cost AS manual_cost,o.updated AS manual_checked,t.tested"
)
MODEL_JOINS = (
    " FROM models m JOIN providers p ON p.id=m.provider "
    "LEFT JOIN cost_evidence e ON (e.provider,e.account,e.model)=(m.provider,p.account,m.id) "
    "LEFT JOIN cost_overrides o ON (o.provider,o.account,o.model)=(m.provider,p.account,m.id) "
    "LEFT JOIN model_trials t ON (t.provider,t.account,t.model)=(m.provider,p.account,m.id) "
)


def price(value):
    try:
        parsed = Decimal(str(value))
        return parsed if parsed.is_finite() and parsed >= 0 else None
    except InvalidOperation:
        return None


def prices(row):
    values = row.get("pricing")
    if not isinstance(values, dict):
        return {}
    return {key: parsed for key, value in values.items() if (parsed := price(value)) is not None}


def groq_prices(markdown):
    """Read prices scoped to the Developer table and the exact linked model ID."""
    result = {}
    developer_table = False
    for line in markdown.splitlines():
        if line.startswith("#"):
            developer_table = False
        if not line.startswith("|"):
            continue
        columns = [part.strip() for part in line.strip("|").split("|")]
        if len(columns) < 4:
            continue
        if columns[0] == "MODEL ID":
            developer_table = "PRICE" in columns[2] and "DEVELOPER PLAN" in columns[3]
            continue
        match = re.search(r"\]\(/docs/model/([\w./-]+)\)", columns[0])
        if developer_table and match:
            quoted = re.fullmatch(r"\$(\d+(?:\.\d+)?) input\s*\$(\d+(?:\.\d+)?) output", columns[2])
            metered = re.fullmatch(r"\$(\d+(?:\.\d+)?) per (hour|1M characters)", columns[2])
            if quoted:
                result[match[1]] = {"entrada / 1M tokens": quoted[1], "saída / 1M tokens": quoted[2]}
            elif metered:
                result[match[1]] = {"hora" if metered[2] == "hour" else "1M caracteres": metered[1]}
            elif columns[2].replace(" ", "").lower() == "contactsales":
                result[match[1]] = {}
    return result


def classify(kind, row):
    if kind == "ollama" and (row.get("remote_model") or row.get("remote_host") or row["id"].lower().endswith("cloud")):
        return "variable"
    if kind in LOCAL:
        return "local" if kind != "local" else "unknown"
    values = prices(row)
    raw = row.get("pricing")
    if isinstance(raw, dict) and isinstance(raw.get("overrides"), list) and raw["overrides"]:
        return "variable"
    if any(value > 0 for value in values.values()):
        return "variable" if kind == "groq" else "paid"
    if (kind == "openrouter" and values.get("prompt") == values.get("completion") == 0
            and len(raw) == len(values) and all(value == 0 for value in values.values())):
        return "free"
    if kind in {"anthropic", "deepseek"} or kind == "minimax" and row["id"] == "MiniMax-M4-Highspeed":
        return "paid"
    return "unknown"


def identify(kind, row, source, docs, public_prices):
    cost = row["cost"]
    if kind == "groq" and cost == "unknown" and row["id"] in public_prices:
        tariff = public_prices[row["id"]]
        return {"cost": "variable", "source": GROQ_PRICES,
                "details": {"note": "Tabela Developer/Enterprise da Groq. O plano da chave não foi verificado.",
                            "developer_pricing": tariff}}
    if kind in COMMERCIAL and cost in {"unknown", "variable"}:
        reference, note = COMMERCIAL[kind]
    else:
        reference, note = docs, ""
    return {"cost": cost, "source": reference or source,
            "details": {"note": note, "pricing": row.get("pricing", {}),
                        "price_cap": source == "api" and kind == "openrouter" and cost == "free"}}


def billing_context(kind, data):
    if kind != "openrouter":
        return None
    result = {}
    if type(data.get("is_free_tier")) is bool:
        result["is_free_tier"] = data["is_free_tier"]
    daily = data.get("free_model_daily_requests")
    if isinstance(daily, dict) and type(daily.get("remaining")) is int and daily["remaining"] >= 0:
        result["free_requests_remaining"] = daily["remaining"]
    for key in ("limit", "limit_remaining", "usage"):
        value = price(data.get(key))
        if value is not None:
            result[key] = str(value)
    return result | {"source": "https://openrouter.ai/docs/api/api-reference/api-keys/get-current-key"}


def evidence(model, provider, now=None):
    now = time.time() if now is None else now
    automatic = model.get("evidence_cost")
    checked = model.get("evidence_checked")
    source = model.get("evidence_source")
    details = json.loads(model["evidence_details"]) if model.get("evidence_details") else {}
    if automatic is None:
        automatic = "local" if provider["kind"] == "lmstudio" else model["cost"]
        if (model["source"] == "manual" and provider["kind"] != "lmstudio" or
                provider["kind"] == "groq" and automatic == "free_tier"):
            automatic = "unknown"
        checked, source = model["updated"], model["source"]
        if provider["kind"] in COMMERCIAL and automatic == "unknown":
            source, details["note"] = COMMERCIAL[provider["kind"]]
        if provider["kind"] == "openrouter" and automatic == "free" and model["source"] == "api":
            details["price_cap"] = True
    if model["source"] != "manual":
        checked = min(checked, model["updated"])
    if provider["kind"] == "groq" and automatic == "paid":
        automatic = "variable"
        details["note"] = COMMERCIAL["groq"][1]
    fresh = (model["available"] and checked > now - CATALOG_TTL) or automatic == "local" and provider["kind"] == "lmstudio"
    manual = model.get("manual_cost")
    effective = manual or (automatic if fresh or automatic in {"paid", "unknown", "variable"} else "unknown")
    conflict = fresh and (
        manual == "free" and automatic in {"paid", "variable"} or
        manual == "paid" and automatic in {"free", "local"}
    )
    return {"automatic_cost": automatic, "cost_source": source, "cost_checked": checked,
            "manual_cost": manual, "effective_cost": effective, "cost_stale": not fresh,
            "cost_conflict": bool(conflict), "cost_details": details}


def local_route(provider, model):
    return provider["kind"] == "lmstudio" or (
        provider["kind"] == "ollama" and model["cost"] == "local" and model["source"] == "api"
        and model["available"] and time.time() - model["updated"] < CATALOG_TTL)


def verified_cost(provider, model, info, now=None):
    """Cost supported by the adapter and current evidence for the active credential."""
    if local_route(provider, model):
        return "local"
    if info["automatic_cost"] == "paid":
        return "paid"
    if (info["cost_stale"] or model.get("evidence_cost") is None
            or info["cost_details"].get("catalog", {}).get("available") is False):
        return "unknown"
    if info["automatic_cost"] == "free_tier" and quota_available(info, now):
        return "free_tier"
    if (provider["kind"] == "openrouter" and provider["base"] == OPENROUTER_BASE
            and provider["verified"] and provider.get("billing")
            and json.loads(provider["billing"]).get("is_free_tier") is True and info["automatic_cost"] == "free"
            and model["id"].endswith(":free") and info["cost_details"].get("price_cap") is True):
        return "free"
    return "unknown"


def build_diagnostic(provider, model, purpose="manual", *, policy, missing_permission, config_origin, reason, resolution):
    provider_id = provider["id"] if isinstance(provider, dict) else str(provider or "")
    model_id = model["id"] if isinstance(model, dict) else str(model or "")
    route_desc = f"{purpose} ({provider_id}/{model_id})" if provider_id or model_id else str(purpose)
    return {
        "provider": provider_id,
        "model": model_id,
        "route": route_desc,
        "policy": policy,
        "missing_permission": missing_permission,
        "config_origin": config_origin,
        "reason": reason,
        "resolution": resolution,
    }


def policy_summary(cost_policy):
    policy = DEFAULT_COST_POLICY | (cost_policy or {})
    mode = policy.get("mode", "controlled")
    if mode not in COST_MODES:
        mode = "controlled"
    strict_free = mode == "strict_free"
    if mode == "strict_free":
        summary = "Somente rotas com custo zero comprovado são permitidas; custos desconhecidos e pagos estão bloqueados globalmente."
        warning = None
    elif mode == "controlled":
        enabled = []
        if policy.get("allow_credits"):
            enabled.append("consumo de créditos")
        if policy.get("allow_paid"):
            enabled.append("modelos pagos")
        if policy.get("allow_unknown_cost"):
            enabled.append("custo desconhecido")
        suffix = (" Autorizações globais ativas: " + ", ".join(enabled) + ".") if enabled else (
            " Autorizações globais de cobrança desativadas; permissões individuais por chave/modelo controlam o consumo."
        )
        summary = "Bloqueio global Strict Free desativado." + suffix
        warning = "Rotas com custo desconhecido ou pago podem gerar cobranças quando autorizadas globalmente ou na chave." if enabled else None
    else:
        summary = "Restrição global de custo zero removida; limites financeiros e restrições individuais continuam ativos."
        warning = "Atenção: o Modo Livre permite chamadas em modelos pagos e com custo desconhecido conforme suas autorizações, o que pode gerar cobranças diretas nos provedores."
    limits = []
    if policy.get("daily_limit"):
        limits.append(f"limite diário global de {policy['daily_limit']} chamadas")
    if policy.get("monthly_limit"):
        limits.append(f"limite mensal global de {policy['monthly_limit']} chamadas")
    if limits:
        summary += " Limites ativos: " + " e ".join(limits) + "."
    return {
        "mode": mode,
        "mode_label": MODE_LABELS[mode],
        "strict_free": strict_free,
        "allow_credits": bool(policy.get("allow_credits")),
        "allow_paid": bool(policy.get("allow_paid")),
        "allow_unknown_cost": bool(policy.get("allow_unknown_cost")),
        "daily_limit": policy.get("daily_limit"),
        "monthly_limit": policy.get("monthly_limit"),
        "summary": summary,
        "warning": warning,
    }


def decision(provider, model, capabilities=("chat",), now=None, *, info=None, purpose="manual",
             cost_policy=None, forced_strict_free=False):
    """Return a structured reason shared by the catalog, router and dispatch."""
    provider_label = provider.get("label") or provider["id"]
    if model["hidden"]:
        reason = "Modelo oculto no catálogo."
        return Problem(409, "hidden", reason, origin="internal",
                       eligibility="BLOCKED_MODEL_UNAVAILABLE", rule="catalog.hidden",
                       diagnostic=build_diagnostic(
                           provider, model, purpose,
                           policy="Visibilidade do catálogo",
                           missing_permission="model_visible",
                           config_origin=f"Biblioteca de modelos → {provider_label} / {model['id']}",
                           reason=reason,
                           resolution=f"Abra Biblioteca de modelos, filtre por 'Ocultos' e clique em 'Restaurar modelo' para {model['id']}."
                       ))
    if not model["available"]:
        reason = "Modelo indisponível no catálogo atual."
        return Problem(409, "unavailable", reason, origin="internal",
                       eligibility="BLOCKED_MODEL_UNAVAILABLE", rule="catalog.unavailable",
                       diagnostic=build_diagnostic(
                           provider, model, purpose,
                           policy="Disponibilidade no catálogo",
                           missing_permission="model_available",
                           config_origin=f"Catálogo do provedor {provider_label}",
                           reason=reason,
                           resolution=f"Abra Provedores → {provider_label} e clique em 'Testar conexão' para atualizar o catálogo."
                       ))
    if not set(capabilities).issubset(model["caps"]):
        reason = "Modelo incompatível com as capacidades solicitadas."
        return Problem(409, "capability", reason, origin="internal",
                       eligibility="BLOCKED_CONFIGURATION", rule="catalog.capability",
                       diagnostic=build_diagnostic(
                           provider, model, purpose,
                           policy="Capacidades do modelo",
                           missing_permission=",".join(sorted(set(capabilities) - set(model["caps"]))),
                           config_origin=f"Metadados do modelo {provider_label} / {model['id']}",
                           reason=reason,
                           resolution="Selecione outro modelo compatível com chat/ferramentas/JSON ou ajuste o cadastro manual do modelo."
                       ))
    if not provider["enabled"]:
        reason = "Provedor desativado."
        return Problem(403, "provider_disabled", reason, origin="internal",
                       eligibility="BLOCKED_CONFIGURATION", rule="provider.disabled",
                       diagnostic=build_diagnostic(
                           provider, model, purpose,
                           policy="Estado do provedor",
                           missing_permission="provider_enabled",
                           config_origin=f"Provedores → {provider_label}",
                           reason=reason,
                           resolution=f"Abra Provedores → {provider_label}, marque 'Provedor ativo' e salve."
                       ))
    if provider["kind"] not in LOCAL and not provider["has_key"]:
        reason = "Cadastre uma chave de API."
        return Problem(403, "credential_missing", reason, origin="internal",
                       eligibility="BLOCKED_INVALID_CREDENTIAL", rule="credential.missing",
                       diagnostic=build_diagnostic(
                           provider, model, purpose,
                           policy="Credencial do provedor",
                           missing_permission="api_key",
                           config_origin=f"Provedores → {provider_label}",
                           reason=reason,
                           resolution=f"Abra Provedores → {provider_label}, informe a chave de API e salve."
                       ))
    global_strict = bool(cost_policy and cost_policy.get("mode") == "strict_free")
    provider_blocked = bool(provider.get("blocked"))
    if not (global_strict or provider_blocked or forced_strict_free):
        return None
    info = evidence(model, provider, now) if info is None else info
    cost = verified_cost(provider, model, info, now)
    if info["manual_cost"] == "paid":
        cost = "paid"
    elif info["manual_cost"] == "unknown" and cost != "paid":
        cost = "unknown"
    if cost in {"free", "local", "free_tier"}:
        return None
    if global_strict:
        policy_name = MODE_LABELS["strict_free"] + " (Global)"
        config_origin = "Configurações → Política de custos e consumo (Modo 1 — Gratuito Estrito)"
        resolution = (
            "Abra Configurações → Política de custos e consumo e altere o modo para 'Modo 2 — Controlado' "
            "ou 'Modo 3 — Livre'. Se desejar manter o provedor desbloqueado, confira também "
            f"Provedores → {provider_label} → 'Bloquear possíveis cobranças'."
        )
    elif provider_blocked:
        policy_name = "Bloqueio de cobrança do provedor"
        config_origin = f"Provedores → {provider_label} → Bloquear possíveis cobranças (ativo)"
        resolution = (
            f"Abra Provedores → {provider_label}, desmarque 'Bloquear possíveis cobranças', "
            "configure as permissões em 'Política da chave' e salve."
        )
    else:
        policy_name = "Proteção herdada da rota de origem (Strict Free)"
        config_origin = "Rota de origem configurada com bloqueio de cobrança ativo"
        resolution = (
            "Desmarque 'Bloquear possíveis cobranças' no provedor de origem ou altere a rota da tarefa "
            "no Execution Center para um provedor autorizado."
        )
    if cost == "paid":
        reason, state, rule, missing = (
            "O modelo está classificado como pago.", "BLOCKED_PAID", "finance.paid", "verified_zero_cost"
        )
    elif info["automatic_cost"] == "free_tier":
        reason = "A franquia gratuita está esgotada ou a garantia sem cobrança expirou."
        state, rule, missing = "BLOCKED_RATE_LIMIT", "finance.free_quota", "free_quota"
    else:
        reason = "O NEXUS não pôde comprovar custo zero para esta credencial e rota."
        state, rule, missing = "BLOCKED_UNKNOWN_COST", "finance.unverified", "verified_zero_cost"
    return Problem(403, "billing_policy", "Bloqueio de cobrança ativo. " + reason,
                   origin="internal", eligibility=state, rule=rule,
                   diagnostic=build_diagnostic(
                       provider, model, purpose,
                       policy=policy_name,
                       missing_permission=missing,
                       config_origin=config_origin,
                       reason=reason,
                       resolution=resolution,
                   ))


def quota_available(info, now=None):
    # Only adapters with a documented provider-side no-overage guarantee may supply this evidence.
    quota = info["cost_details"].get("request_quota", {})
    now = time.time() if now is None else now
    return (quota.get("no_overage") is True and type(quota.get("remaining")) is int
            and quota["remaining"] > 0 and quota.get("expires", 0) > now)


def catalog_cost(info):
    cost = info["effective_cost"]
    return "unknown" if cost == "free_tier" and not quota_available(info) else cost
