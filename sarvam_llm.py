"""Factory for the Sarvam LLM service used by this app.

Pipecat currently exposes Sarvam chat models through its OpenAI-compatible service wrapper.
This keeps that integration in one place, so bot code stays provider-focused.
"""

import os

from pipecat.services.openai.base_llm import BaseOpenAILLMService
from pipecat.services.openai.llm import OpenAILLMService

TOOL_CALLING_MODELS = {"sarvam-30b", "sarvam-105b"}
DEFAULT_SARVAM_LLM_TEMPERATURE = 0.7
DEFAULT_SARVAM_LLM_TOP_P = 0.95


def resolve_sarvam_llm_model(model: str | None = None) -> str:
    # Use a broadly available default. Tool-calling models can be selected via SARVAM_LLM_MODEL.
    return model or os.getenv("SARVAM_LLM_MODEL", "sarvam-m")


def sarvam_model_supports_tool_calling(model: str) -> bool:
    return model in TOOL_CALLING_MODELS


def _resolve_float_env(name: str, default: float, min_value: float, max_value: float) -> float:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        value = float(raw)
    except ValueError:
        return default
    return max(min_value, min(max_value, value))


def create_sarvam_llm_service(
    api_key: str, default_headers: dict, model: str | None = None
):
    llm_model = resolve_sarvam_llm_model(model)
    llm_temperature = _resolve_float_env(
        "SARVAM_LLM_TEMPERATURE",
        default=DEFAULT_SARVAM_LLM_TEMPERATURE,
        min_value=0.0,
        max_value=2.0,
    )
    llm_top_p = _resolve_float_env(
        "SARVAM_LLM_TOP_P",
        default=DEFAULT_SARVAM_LLM_TOP_P,
        min_value=0.0,
        max_value=1.0,
    )
    return OpenAILLMService(
        api_key=api_key,
        model=llm_model,
        base_url="https://api.sarvam.ai/v1",
        default_headers=default_headers,
        params=BaseOpenAILLMService.InputParams(
            temperature=llm_temperature,
            top_p=llm_top_p,
        ),
    )
