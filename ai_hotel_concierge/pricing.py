"""Model pricing constants and cost computation helpers.

All returned costs are in Indian Rupees (INR).
"""

from __future__ import annotations

from loguru import logger

# OpenAI — USD per 1M tokens (converted to INR using USD_TO_INR)
USD_TO_INR = 91.0
GPT_4_1_INPUT_USD_PER_M = 2.00
GPT_4_1_CACHED_USD_PER_M = 0.50
GPT_4_1_OUTPUT_USD_PER_M = 8.00

GPT_4_1_MINI_INPUT_USD_PER_M = 0.40
GPT_4_1_MINI_CACHED_USD_PER_M = 0.10
GPT_4_1_MINI_OUTPUT_USD_PER_M = 1.60

GPT_4O_MINI_INPUT_USD_PER_M = 0.15
GPT_4O_MINI_CACHED_USD_PER_M = 0.075
GPT_4O_MINI_OUTPUT_USD_PER_M = 0.60

# Sarvam — native INR pricing (update USD_TO_INR as exchange rate changes)
SAARAS_V3_INR_PER_HOUR = 30.0          # charged per second of audio
BULBUL_V3_INR_PER_10K_CHARS = 30.0


def compute_llm_cost_inr(
    model_name: str, input_tokens: int, output_tokens: int, cached_tokens: int = 0
) -> float:
    """Return INR cost for an LLM call. Unknown models return 0.0."""
    name = (model_name or "").lower()
    if name == "gpt-4.1":
        uncached_input = max(0, input_tokens - cached_tokens)
        cost_usd = (
            uncached_input * GPT_4_1_INPUT_USD_PER_M
            + cached_tokens * GPT_4_1_CACHED_USD_PER_M
            + output_tokens * GPT_4_1_OUTPUT_USD_PER_M
        ) / 1_000_000
        return round(cost_usd * USD_TO_INR, 3)
    if name == "gpt-4.1-mini":
        uncached_input = max(0, input_tokens - cached_tokens)
        cost_usd = (
            uncached_input * GPT_4_1_MINI_INPUT_USD_PER_M
            + cached_tokens * GPT_4_1_MINI_CACHED_USD_PER_M
            + output_tokens * GPT_4_1_MINI_OUTPUT_USD_PER_M
        ) / 1_000_000
        return round(cost_usd * USD_TO_INR, 3)
    if name == "gpt-4o-mini":
        uncached_input = max(0, input_tokens - cached_tokens)
        cost_usd = (
            uncached_input * GPT_4O_MINI_INPUT_USD_PER_M
            + cached_tokens * GPT_4O_MINI_CACHED_USD_PER_M
            + output_tokens * GPT_4O_MINI_OUTPUT_USD_PER_M
        ) / 1_000_000
        return round(cost_usd * USD_TO_INR, 3)
    logger.warning("compute_llm_cost_inr: unknown model '{}'; returning 0.0", model_name)
    return 0.0


def compute_stt_cost_inr(model_name: str, audio_duration_seconds: float) -> float:
    """Return INR cost for a Sarvam STT call. Unknown models return 0.0."""
    name = (model_name or "").lower()
    if "saaras" in name:
        hours = audio_duration_seconds / 3600.0
        return round(hours * SAARAS_V3_INR_PER_HOUR, 3)
    logger.warning("compute_stt_cost_inr: unknown model '{}'; returning 0.0", model_name)
    return 0.0


def compute_tts_cost_inr(model_name: str, input_chars: int) -> float:
    """Return INR cost for a Sarvam TTS call. Unknown models return 0.0."""
    name = (model_name or "").lower()
    if "bulbul" in name:
        ten_k_blocks = input_chars / 10_000.0
        return round(ten_k_blocks * BULBUL_V3_INR_PER_10K_CHARS, 3)
    logger.warning("compute_tts_cost_inr: unknown model '{}'; returning 0.0", model_name)
    return 0.0
