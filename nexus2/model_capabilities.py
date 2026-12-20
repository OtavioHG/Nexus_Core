"""Documented capability defaults for exact model IDs."""

from .decision_engine import SPECIALIZED_DECISION_MODELS

# https://console.groq.com/docs/models
GROQ_OSS = {"openai/gpt-oss-20b", "openai/gpt-oss-120b"}
NEMOTRON_VL = "nvidia/nemotron-3.5-super-vl-120b-a12b"
# OpenRouter Decisions / System One specialized models (verified + researched catalog).
DECIDERS = frozenset(SPECIALIZED_DECISION_MODELS.keys())


def capabilities(kind, model, caps, window=None):
    if kind == "groq" and model in GROQ_OSS:
        return caps | {"chat", "reasoning", "coding"}, window or 131072
    if kind == "nvidia" and model == NEMOTRON_VL and "chat" in caps:
        return caps | {"reasoning", "image", "tools", "json"}, window
    if kind == "openrouter" and (model in DECIDERS or "decision" in caps):
        return (caps - {"chat", "tools", "json"}) | {"decision"}, window
    return caps, window


def reasoning_options(kind, model, probe=False):
    if kind == "groq" and model in GROQ_OSS:
        return {"reasoning_effort": "low"}
    if probe and kind == "nvidia" and model == NEMOTRON_VL:
        return {"chat_template_kwargs": {"enable_thinking": False}}
    if probe and kind == "nvidia" and model == "nvidia/nemotron-3-super-120b-a12b":
        return {"chat_template_kwargs": {"enable_thinking": False}}
    return {}


def probe_limit(kind, model):
    if kind == "nvidia" and model["id"] == NEMOTRON_VL:
        return 8
    if kind == "groq" and model["id"] in GROQ_OSS or "reasoning" in model["caps"]:
        return 128
    return 8
