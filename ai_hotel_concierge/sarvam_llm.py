"""Compatibility aliases for legacy Sarvam LLM helper names."""

from __future__ import annotations

from pipecat.services.openai.base_llm import BaseOpenAILLMService
from pipecat.services.openai.llm import OpenAILLMService

from ai_hotel_concierge.openai_llm import (
    create_openai_llm_service,
    openai_model_supports_tool_calling,
    resolve_openai_llm_model,
)


def create_sarvam_llm_service(
    api_key: str, default_headers: dict[str, str] | None = None, model: str | None = None
) -> OpenAILLMService | BaseOpenAILLMService:
    _ = default_headers
    return create_openai_llm_service(api_key=api_key, model=model)


def resolve_sarvam_llm_model(model: str | None = None) -> str:
    return resolve_openai_llm_model(model)


def sarvam_model_supports_tool_calling(model: str) -> bool:
    return openai_model_supports_tool_calling(model)


__all__ = [
    "create_openai_llm_service",
    "create_sarvam_llm_service",
    "openai_model_supports_tool_calling",
    "resolve_openai_llm_model",
    "resolve_sarvam_llm_model",
    "sarvam_model_supports_tool_calling",
]
