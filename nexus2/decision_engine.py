"""NEXUS Decision Engine: hybrid local deterministic + optional specialized decision model adapters."""

import json
import re
from dataclasses import dataclass

from .core import Problem
from .finance import catalog_cost, evidence
from .router import COST_SCORE
from .token_intelligence import estimate, output_limit

DECISION_LEVELS = ("LOW", "MEDIUM", "HIGH", "EXTRA_HIGH")
LEVEL_INDEX = {level: idx for idx, level in enumerate(DECISION_LEVELS)}

# Researched specialized decision model catalog (OpenRouter Decisions / System One ecosystem).
# Each entry declares its exact supported primitives and pricing tier instead of assuming uniformity.
SPECIALIZED_DECISION_MODELS = {
    # Verified free OpenRouter Decisions models (prioritized first when compatible)
    "perplexity/pplx-decider-flash-v1.3:free": {
        "provider": "openrouter",
        "label": "Perplexity Decider Flash V1.3 (Free)",
        "tier": "free",
        "protocol": "openrouter_decisions",
        "primitives": ("choice", "noul", "score"),
        "multimodal": False,
        "latency": "fast",
        "status": "verified",
        "notes": "Modelo gratuito estruturado no protocolo OpenRouter Decisions.",
    },
    "perplexity/pplx-decider-v1.3:free": {
        "provider": "openrouter",
        "label": "Perplexity Decider V1.3 (Free)",
        "tier": "free",
        "protocol": "openrouter_decisions",
        "primitives": ("choice", "noul", "score"),
        "multimodal": False,
        "latency": "medium",
        "status": "verified",
        "notes": "Variante completa gratuita do Perplexity Decider no OpenRouter.",
    },
    "antdigital/lingdt-decision-fast-1.0:free": {
        "provider": "openrouter",
        "label": "Ant Digital LingDT Decision Fast 1.0 (Free)",
        "tier": "free",
        "protocol": "openrouter_decisions",
        "primitives": ("choice", "noul", "score"),
        "multimodal": False,
        "latency": "fast",
        "status": "verified",
        "notes": "Modelo de decisão rápido e gratuito compatível com OpenRouter Decisions.",
    },
    # Candidate models requested for investigation and integration
    "respan/span-01-lite:free": {
        "provider": "openrouter",
        "label": "Respan Span-01 Lite Free",
        "tier": "free",
        "protocol": "openrouter_decisions",
        "primitives": ("noul",),
        "multimodal": False,
        "latency": "fast",
        "status": "catalog",
        "notes": "Especializado em avaliação comportamental binária (noul) com custo zero; não assume multi-choice nativo.",
    },
    "respan/span-01-lite": {
        "provider": "openrouter",
        "label": "Respan Span-01 Lite",
        "tier": "paid",
        "protocol": "openrouter_decisions",
        "primitives": ("noul",),
        "multimodal": False,
        "latency": "fast",
        "status": "catalog",
        "notes": "Avaliador leve de spans e guardrails (noul).",
    },
    "respan/span-01": {
        "provider": "openrouter",
        "label": "Respan Span-01",
        "tier": "paid",
        "protocol": "openrouter_decisions",
        "primitives": ("noul",),
        "multimodal": False,
        "latency": "medium",
        "status": "catalog",
        "notes": "Modelo open-weight da Respan para pontuação de comportamento em traces (noul).",
    },
    "respan/span-02": {
        "provider": "openrouter",
        "label": "Respan Span-02",
        "tier": "paid",
        "protocol": "openrouter_decisions",
        "primitives": ("noul", "choice"),
        "multimodal": True,
        "latency": "medium",
        "status": "catalog",
        "notes": "Sucessor multimodal (texto e imagem) do Span-01 para monitoramento e guardrails.",
    },
    "liquid/d1-ultra": {
        "provider": "openrouter",
        "label": "LiquidAI d1-ultra",
        "tier": "paid",
        "protocol": "openrouter_decisions",
        "primitives": ("choice", "noul", "score", "multi_choice"),
        "multimodal": True,
        "latency": "medium",
        "status": "catalog",
        "notes": "Modelo de decisão omnimodal de alta precisão da Liquid AI (System One).",
    },
    "typesafe/jev-1.13": {
        "provider": "openrouter",
        "label": "TypeSafe Jev 1.13",
        "tier": "paid",
        "protocol": "openrouter_decisions",
        "primitives": ("choice", "noul", "score", "multi_choice", "box"),
        "multimodal": True,
        "latency": "fast",
        "status": "catalog",
        "notes": "Modelo System One de referência para roteamento tipado e guardrails (cobrança por input).",
    },
    "typesafe/jev-1.14": {
        "provider": "openrouter",
        "label": "TypeSafe Jev 1.14",
        "tier": "paid",
        "protocol": "openrouter_decisions",
        "primitives": ("choice", "noul", "score", "multi_choice", "box"),
        "multimodal": True,
        "latency": "fast",
        "status": "catalog",
        "notes": "Evolução do Jev 1.13 com probabilidades calibradas e respostas tipadas.",
    },
    "scaledown/classify-1": {
        "provider": "openrouter",
        "label": "ScaleDown Classify-1",
        "tier": "paid",
        "protocol": "openrouter_decisions",
        "primitives": ("choice", "noul", "score"),
        "multimodal": False,
        "latency": "fast",
        "status": "catalog",
        "notes": "Classificador compacto compatível com o contrato Jev/Decisions para roteamento e detecção de loops.",
    },
    "microsoft/decision-1": {
        "provider": "openrouter",
        "label": "Microsoft Decision-1",
        "tier": "paid",
        "protocol": "openrouter_decisions",
        "primitives": ("choice", "noul", "score"),
        "multimodal": False,
        "latency": "fast",
        "status": "catalog",
        "notes": "Modelo compacto de baixa latência da Microsoft para decisões operacionais e classificação.",
    },
    "cloudflare/clef": {
        "provider": "openrouter",
        "label": "Cloudflare Clef",
        "tier": "paid",
        "protocol": "openrouter_decisions",
        "primitives": ("choice", "noul", "score"),
        "multimodal": False,
        "latency": "fast",
        "status": "catalog",
        "notes": "Modelo aberto da Cloudflare compatível com a especificação Decisions/Jev.",
    },
    "cloudflare/clef-flash": {
        "provider": "openrouter",
        "label": "Cloudflare Clef Flash",
        "tier": "paid",
        "protocol": "openrouter_decisions",
        "primitives": ("choice", "noul", "score"),
        "multimodal": False,
        "latency": "fast",
        "status": "catalog",
        "notes": "Variante ultrarrápida do Cloudflare Clef para roteamento em baixa latência.",
    },
    "cloudflare/clef-omni": {
        "provider": "openrouter",
        "label": "Cloudflare Clef Omni",
        "tier": "paid",
        "protocol": "openrouter_decisions",
        "primitives": ("choice", "noul", "score"),
        "multimodal": True,
        "latency": "medium",
        "status": "experimental",
        "notes": "Variante multimodal do Cloudflare Clef; validar disponibilidade ativa no catálogo.",
    },
    "upstage/solar-decide": {
        "provider": "openrouter",
        "label": "Upstage Solar Decide",
        "tier": "paid",
        "protocol": "openrouter_decisions",
        "primitives": ("choice", "noul", "score"),
        "multimodal": False,
        "latency": "medium",
        "status": "catalog",
        "notes": "Modelo de decisão da Upstage com grande janela de contexto (até 512k tokens).",
    },
    "upstage/solar-decide-flash": {
        "provider": "openrouter",
        "label": "Upstage Solar Decide Flash",
        "tier": "paid",
        "protocol": "openrouter_decisions",
        "primitives": ("choice", "noul", "score"),
        "multimodal": False,
        "latency": "fast",
        "status": "experimental",
        "notes": "Variante de baixa latência do Solar Decide; validar disponibilidade ativa no catálogo.",
    },
    "openai/gpt-6-luna-decisions": {
        "provider": "openrouter",
        "label": "OpenAI GPT-6 Luna Decisions",
        "tier": "paid",
        "protocol": "openrouter_decisions",
        "primitives": ("choice", "noul", "score", "multi_choice"),
        "multimodal": False,
        "latency": "fast",
        "status": "experimental",
        "notes": "Variante Decisions da família GPT-6 Luna; sujeita à disponibilidade e autorização financeira.",
    },
    "together/tev1-4b-experimental": {
        "provider": "openrouter",
        "label": "Together Tev1 4B Experimental",
        "tier": "unknown",
        "protocol": "openrouter_decisions",
        "primitives": ("choice", "noul"),
        "multimodal": False,
        "latency": "fast",
        "status": "experimental",
        "notes": "Modelo experimental compacto de 4B parâmetros para classificação e roteamento.",
    },
    "jaredpalmer/kev-4b": {
        "provider": "openrouter",
        "label": "Jared Palmer Kev 4B",
        "tier": "unknown",
        "protocol": "openrouter_decisions",
        "primitives": ("choice", "noul"),
        "multimodal": False,
        "latency": "fast",
        "status": "experimental",
        "notes": "Modelo experimental compacto de 4B parâmetros; usar apenas quando presente no catálogo e autorizado.",
    },
}


def normalize_decision_level(value, default="MEDIUM"):
    if value is None:
        return default
    if not isinstance(value, str):
        raise Problem(400, "decision_level", "Nível de decisão inválido. Use LOW, MEDIUM, HIGH ou EXTRA_HIGH.")
    normalized = value.strip().upper().replace(" ", "_").replace("-", "_")
    if normalized not in DECISION_LEVELS:
        raise Problem(400, "decision_level", "Nível de decisão inválido. Use LOW, MEDIUM, HIGH ou EXTRA_HIGH.")
    return normalized


def decision_model_spec(model_id):
    return SPECIALIZED_DECISION_MODELS.get(model_id)


def catalog_decision_models():
    items = []
    for model_id, spec in SPECIALIZED_DECISION_MODELS.items():
        items.append({"id": model_id} | spec | {"primitives": list(spec["primitives"])})
    tier_order = {"free": 0, "unknown": 1, "paid": 2}
    latency_order = {"fast": 0, "medium": 1, "slow": 2}
    return sorted(items, key=lambda item: (tier_order.get(item["tier"], 3),
                                           latency_order.get(item["latency"], 2), item["id"]))


@dataclass(frozen=True)
class RequestClassification:
    category: str
    complexity_score: int
    level: str
    needs_tools: bool
    needs_code: bool
    needs_reasoning: bool
    recommended_strategy: str
    recommended_agents: tuple
    output_budget: int
    compaction_mode: str
    consolidation_strategy: str


class DecisionAdapter:
    """Extensible interface for specialized external decision model protocols."""

    protocol = "base"

    def supports(self, provider, model_id, primitive="choice"):
        return False

    def build_request(self, model_id, metrics, *, primitive="choice"):
        raise NotImplementedError

    def parse_response(self, data, options, *, primitive="choice"):
        raise NotImplementedError


class OpenRouterDecisionsAdapter(DecisionAdapter):
    protocol = "openrouter_decisions"
    ENDPOINTS = ("/api/v1/decisions", "/api/alpha/decisions")

    def supports(self, provider, model_id, primitive="choice"):
        if provider.get("kind") != "openrouter":
            return False
        spec = decision_model_spec(model_id)
        if spec:
            return primitive in spec["primitives"] or (primitive == "choice" and "noul" in spec["primitives"])
        # Dynamically discovered OpenRouter decision-modality models support choice/noul.
        return True

    def preferred_primitive(self, model_id, requested="choice"):
        spec = decision_model_spec(model_id)
        if spec and requested not in spec["primitives"]:
            if "noul" in spec["primitives"]:
                return "noul"
        return requested

    def build_request(self, model_id, metrics, *, primitive="choice"):
        actual = self.preferred_primitive(model_id, primitive)
        options = metrics["options"]
        if actual == "noul":
            questions = {
                key: {
                    "type": "noul",
                    "instructions": f"A rota {key} é a melhor escolha para a complexidade e capacidades informadas?",
                    "criteria": {
                        "true": f"A rota {key} oferece melhor equilíbrio entre qualidade, custo, cota e latência.",
                        "false": f"Outra rota disponível é mais adequada que {key}.",
                    },
                }
                for key in options
            }
        else:
            questions = {
                "route": {
                    "type": "choice",
                    "instructions": (
                        "Escolha uma rota para a complexidade e as capacidades solicitadas. "
                        "Equilibre qualidade, latência, disponibilidade e custo."
                    ),
                    "criteria": {key: "Rota " + key for key in options},
                }
            }
        return {
            "model": model_id,
            "state": metrics,
            "provider": {"allow_fallbacks": False},
            "questions": questions,
        }, actual

    def parse_response(self, data, options, *, primitive="choice"):
        answers = data.get("answers")
        if not isinstance(answers, dict):
            raise Problem(502, "decision_response", "O motor especializado retornou uma resposta inválida.")
        if primitive == "noul":
            best_key, best_prob = None, -1.0
            for key in options:
                item = answers.get(key)
                if not isinstance(item, dict):
                    continue
                prob = item.get("probability", item.get("score"))
                if isinstance(prob, (int, float)) and prob > best_prob:
                    best_key, best_prob = key, float(prob)
                elif item.get("value") is True and best_key is None:
                    best_key, best_prob = key, 0.5
            if best_key not in options:
                raise Problem(502, "decision_response", "O motor especializado não pontuou opções válidas.")
            return best_key
        answer = answers.get("route")
        if (not isinstance(answer, dict) or answer.get("type") not in {"choice", None} or
                not isinstance(answer.get("choice"), str) or answer["choice"] not in options):
            raise Problem(502, "decision_response", "O motor especializado retornou uma recomendação inválida.")
        return answer["choice"]


class DecisionAdapterRegistry:
    def __init__(self):
        self._adapters = [OpenRouterDecisionsAdapter()]

    def register(self, adapter):
        self._adapters.insert(0, adapter)

    def resolve(self, provider, model_id, primitive="choice"):
        for adapter in self._adapters:
            if adapter.supports(provider, model_id, primitive=primitive):
                return adapter
        return None


ADAPTERS = DecisionAdapterRegistry()

_CODE_PATTERNS = re.compile(
    r"\b(html|css|javascript|typescript|python|sql|api|endpoint|app|site|p[aá]gina|sistema|"
    r"c[oó]digo|script|componente|calculadora|jogo|dashboard|teste|bug|refator|arquivo)\b",
    re.I,
)
_SECURITY_PATTERNS = re.compile(r"\b(seguran[çc]a|auth|jwt|oauth|tls|cripto|vulnerab|owasp|permiss[õo]es|auditoria)\b", re.I)
_ARCH_PATTERNS = re.compile(r"\b(arquitetura|migra[çc][ãa]o|distribu[íi]d|orquestra|microservi|escalab|multiagente|pipeline)\b", re.I)
_DOC_PATTERNS = re.compile(r"\b(documenta|readme|manual|changelog|guia|relat[oó]rio|especifica[çc][ãa]o)\b", re.I)


class HybridDecisionEngine:
    """Hybrid deterministic + optional specialized decision engine with 4 configurable levels."""

    def __init__(self, router):
        self.router = router

    def classify_request(self, prompt, *, task=None, configured_level=None, dependencies=0, team_size=1):
        text = (prompt or "") + ("\n" + task.get("prompt", "") if isinstance(task, dict) else "")
        tokens = estimate(text)
        needs_code = bool(_CODE_PATTERNS.search(text))
        is_security = bool(_SECURITY_PATTERNS.search(text))
        is_arch = bool(_ARCH_PATTERNS.search(text))
        is_doc = bool(_DOC_PATTERNS.search(text))

        if is_security:
            category = "security"
            agents = ("architect", "fullstack", "security", "reviewer")
        elif is_arch and needs_code:
            category = "engineering_complex"
            agents = ("planner", "architect", "fullstack", "reviewer", "tester")
        elif needs_code:
            category = "coding"
            agents = ("planner", "fullstack", "reviewer", "tester")
        elif is_doc:
            category = "documentation"
            agents = ("analyst", "writer", "reviewer")
        else:
            category = "general"
            agents = ("planner", "analyst")

        score = 0
        if tokens >= 250 or needs_code:
            score += 1
        if tokens >= 800 or dependencies >= 1 or is_arch or is_security:
            score += 1
        if tokens >= 2000 or dependencies >= 2 or (is_security and needs_code) or team_size >= 4:
            score += 1
        score = min(3, score)

        auto_level = DECISION_LEVELS[score]
        level = normalize_decision_level(configured_level, default=auto_level) if configured_level else auto_level
        level_idx = LEVEL_INDEX[level]

        output_budgets = {"LOW": 2048, "MEDIUM": 4096, "HIGH": 8192, "EXTRA_HIGH": 12288}
        compaction = "aggressive" if level == "LOW" else ("balanced" if level == "MEDIUM" else "preserve_artifacts")
        consolidation = "direct" if level == "LOW" else ("reference_artifacts" if level in {"MEDIUM", "HIGH"} else "incremental_verified")
        strategy = "sequential" if team_size <= 2 else ("hybrid" if level_idx >= 2 else "auto")

        return RequestClassification(
            category=category,
            complexity_score=score,
            level=level,
            needs_tools=needs_code or is_doc,
            needs_code=needs_code,
            needs_reasoning=level_idx >= 2 or is_arch or is_security,
            recommended_strategy=strategy,
            recommended_agents=agents,
            output_budget=output_budgets[level],
            compaction_mode=compaction,
            consolidation_strategy=consolidation,
        )

    def should_use_specialized(self, level, complexity, num_candidates, configured_route):
        """Use local deterministic decisions whenever sufficient; avoid unnecessary external calls."""
        if not configured_route or num_candidates < 2:
            return False
        lvl = normalize_decision_level(level, default="MEDIUM")
        if lvl == "LOW":
            return False
        if lvl == "MEDIUM":
            return complexity >= 2 and num_candidates >= 2
        # HIGH and EXTRA_HIGH can consult a specialized model when multiple eligible candidates exist.
        return complexity >= 1

    def rank(self, candidates, task, tools, complexity, preferred, *, level=None):
        lvl = normalize_decision_level(level, default=DECISION_LEVELS[min(3, max(0, complexity))]) if level else DECISION_LEVELS[min(3, max(0, complexity))]
        lvl_idx = LEVEL_INDEX[lvl]
        ranked = []
        coding = task["agent"] in {"backend", "frontend", "fullstack", "reviewer", "tester"}
        for provider, model in candidates:
            caps = set(model["caps"])
            cooldown, failures, latency, successes = self.router.metrics(provider, model)
            cost_info = evidence(model, provider)
            cost = catalog_cost(cost_info)
            quota = provider.get("billing")
            remaining = json.loads(quota).get("limit_remaining") if quota else None
            out_cap = output_limit(provider, model)
            ctx_cap = model["context"] or 8192
            quality_score = successes - (failures * 2)
            metrics = {
                "cost": cost,
                "context": model["context"],
                "output": out_cap,
                "failures": failures,
                "successes": successes,
                "quality_score": quality_score,
                "latency_ms": round(latency * 1000),
                "tools": "tools" in caps,
                "reasoning": "reasoning" in caps,
                "coding": "coding" in caps,
                "quota_exhausted": remaining == "0",
                "preferred": (provider["id"], model["id"]) == preferred,
                "decision_level": lvl,
            }
            if lvl == "LOW":
                # LOW: prioritize free/local, low latency, and zero failures.
                score = (
                    bool(cooldown),
                    bool(tools and not metrics["tools"]),
                    COST_SCORE[cost],
                    remaining == "0",
                    failures,
                    latency or 0.5,
                    not metrics["preferred"],
                    -min(successes, 8),
                    provider["id"],
                    model["id"],
                )
            elif lvl == "EXTRA_HIGH":
                # EXTRA_HIGH: prioritize capability match (reasoning + coding + context + output + observed quality)
                # while still respecting cost hierarchy and avoiding failing/cooling routes.
                score = (
                    bool(cooldown),
                    bool(tools and not metrics["tools"]),
                    remaining == "0",
                    COST_SCORE[cost],
                    failures,
                    not metrics["reasoning"],
                    coding and not metrics["coding"],
                    -min(ctx_cap, 262144),
                    -out_cap,
                    -min(successes, 12),
                    not metrics["preferred"],
                    latency or 1,
                    provider["id"],
                    model["id"],
                )
            else:
                # MEDIUM / HIGH: balanced cost, capability, reliability, and latency.
                score = (
                    bool(cooldown),
                    bool(tools and not metrics["tools"]),
                    COST_SCORE[cost],
                    remaining == "0",
                    failures,
                    (complexity >= 2 or lvl_idx >= 2) and not metrics["reasoning"],
                    coding and not metrics["coding"],
                    -min(successes, 8),
                    not metrics["preferred"],
                    latency or 1,
                    -min(ctx_cap, 262144),
                    -out_cap,
                    provider["id"],
                    model["id"],
                )
            ranked.append((score, provider, model, metrics))
        return sorted(ranked, key=lambda row: row[0])
