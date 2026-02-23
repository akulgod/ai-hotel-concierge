"""Compatibility wrapper for legacy Sarvam LLM helper names."""

from ai_hotel_concierge.sarvam_llm import (
    create_openai_llm_service,
    create_sarvam_llm_service,
    openai_model_supports_tool_calling,
    resolve_openai_llm_model,
    resolve_sarvam_llm_model,
    sarvam_model_supports_tool_calling,
)

__all__ = [
    "create_openai_llm_service",
    "create_sarvam_llm_service",
    "openai_model_supports_tool_calling",
    "resolve_openai_llm_model",
    "resolve_sarvam_llm_model",
    "sarvam_model_supports_tool_calling",
]
