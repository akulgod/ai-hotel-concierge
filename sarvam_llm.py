"""Factory for the Sarvam LLM service used by this app.

Pipecat currently exposes Sarvam chat models through its OpenAI-compatible service wrapper.
This keeps that integration in one place, so bot code stays provider-focused.
"""

import os

from pipecat.services.openai.llm import OpenAILLMService

TOOL_CALLING_MODELS = {"sarvam-30b", "sarvam-105b"}


def resolve_sarvam_llm_model(model: str | None = None) -> str:
    # Use a broadly available default. Tool-calling models can be selected via SARVAM_LLM_MODEL.
    return model or os.getenv("SARVAM_LLM_MODEL", "sarvam-m")


def sarvam_model_supports_tool_calling(model: str) -> bool:
    return model in TOOL_CALLING_MODELS


def create_sarvam_llm_service(
    api_key: str, default_headers: dict, model: str | None = None
):
    llm_model = resolve_sarvam_llm_model(model)
    return OpenAILLMService(
        api_key=api_key,
        model=llm_model,
        base_url="https://api.sarvam.ai/v1",
        default_headers=default_headers,
    )
