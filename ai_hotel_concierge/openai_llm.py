"""Factory for the OpenAI LLM service used by this app."""

from __future__ import annotations

import os

from pipecat.services.openai.base_llm import BaseOpenAILLMService
from pipecat.services.openai.llm import OpenAILLMService

DEFAULT_OPENAI_LLM_MODEL = "gpt-4.1"
DEFAULT_OPENAI_LLM_TEMPERATURE = 0.7
DEFAULT_OPENAI_LLM_TOP_P = 0.95
DEFAULT_OPENAI_UTILITY_MODEL = "gpt-4o-mini"

_TOOL_CALLING_MODEL_PREFIXES = ("gpt-", "o1", "o3", "o4")


def resolve_openai_llm_model(model: str | None = None) -> str:
    return model or os.getenv("OPENAI_LLM_MODEL", DEFAULT_OPENAI_LLM_MODEL)


def resolve_openai_utility_model() -> str:
    return os.getenv("OPENAI_UTILITY_MODEL", DEFAULT_OPENAI_UTILITY_MODEL)


def openai_model_supports_tool_calling(model: str) -> bool:
    normalized = (model or "").strip().lower()
    return normalized.startswith(_TOOL_CALLING_MODEL_PREFIXES)


def _resolve_float_env(name: str, default: float, min_value: float, max_value: float) -> float:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        value = float(raw)
    except ValueError:
        return default
    return max(min_value, min(max_value, value))


def resolve_openai_llm_temperature() -> float:
    return _resolve_float_env(
        "OPENAI_LLM_TEMPERATURE",
        default=DEFAULT_OPENAI_LLM_TEMPERATURE,
        min_value=0.0,
        max_value=2.0,
    )


def resolve_openai_llm_top_p() -> float:
    return _resolve_float_env(
        "OPENAI_LLM_TOP_P",
        default=DEFAULT_OPENAI_LLM_TOP_P,
        min_value=0.0,
        max_value=1.0,
    )


def create_openai_llm_service(
    api_key: str, model: str | None = None
) -> OpenAILLMService | BaseOpenAILLMService:
    llm_model = resolve_openai_llm_model(model)
    llm_temperature = resolve_openai_llm_temperature()
    llm_top_p = resolve_openai_llm_top_p()
    return OpenAILLMService(
        api_key=api_key,
        model=llm_model,
        params=BaseOpenAILLMService.InputParams(
            temperature=llm_temperature,
            top_p=llm_top_p,
        ),
    )
