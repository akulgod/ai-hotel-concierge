"""Sarvam runtime helpers (headers, model resolution, and service factories)."""

from __future__ import annotations

import os
import random

from loguru import logger
from pipecat.services.sarvam.stt import SarvamSTTService
from pipecat.services.sarvam.tts import SarvamTTSService, get_speakers_for_model
from pipecat.transcriptions.language import Language

from ai_hotel_concierge.paths import DEFAULT_TTS_MODEL, DEFAULT_TTS_SPEAKER

_LAST_TTS_SPEAKER: str | None = None

_TTS_LANGUAGE_MAP: dict[str, Language] = {
    "en-IN": Language.EN_IN,
    "hi-IN": Language.HI_IN,
    "bn-IN": Language.BN_IN,
    "pa-IN": Language.PA_IN,
    "gu-IN": Language.GU_IN,
    "od-IN": Language.OR_IN,
    "ta-IN": Language.TA_IN,
    "te-IN": Language.TE_IN,
    "kn-IN": Language.KN_IN,
    "ml-IN": Language.ML_IN,
}


def get_sarvam_headers() -> dict[str, str]:
    key = os.getenv("SARVAM_API_KEY") or ""
    return {"api-subscription-key": key}


def resolve_sarvam_tts_model() -> str:
    return os.getenv("SARVAM_TTS_MODEL", DEFAULT_TTS_MODEL)


def choose_session_tts_speaker(tts_model: str) -> str:
    global _LAST_TTS_SPEAKER

    forced_speaker = os.getenv("SARVAM_TTS_SPEAKER")
    if forced_speaker:
        logger.info(
            "Using forced TTS speaker '{}' from SARVAM_TTS_SPEAKER for model '{}'",
            forced_speaker,
            tts_model,
        )
        _LAST_TTS_SPEAKER = forced_speaker
        return forced_speaker

    speakers = get_speakers_for_model(tts_model)
    if not speakers:
        logger.warning(
            "No speaker list returned for model '{}'; falling back to '{}'",
            tts_model,
            DEFAULT_TTS_SPEAKER,
        )
        _LAST_TTS_SPEAKER = DEFAULT_TTS_SPEAKER
        return DEFAULT_TTS_SPEAKER

    pool = [speaker for speaker in speakers if speaker != _LAST_TTS_SPEAKER]
    if not pool:
        pool = speakers

    selected = random.SystemRandom().choice(pool)
    _LAST_TTS_SPEAKER = selected
    logger.info(
        "Selected session TTS speaker '{}' for model '{}' (available_speakers={})",
        selected,
        tts_model,
        len(speakers),
    )
    return selected


def create_sarvam_stt_service(api_key: str, model: str = "saaras:v3") -> SarvamSTTService:
    """Create STT service with explicit SDK-aligned parameter object."""
    return SarvamSTTService(
        api_key=api_key,
        model=model,
        params=SarvamSTTService.InputParams(mode="transcribe"),
    )


def create_sarvam_tts_service(
    api_key: str,
    *,
    model: str,
    voice_id: str,
    target_language_code: str = "en-IN",
) -> SarvamTTSService:
    """Create TTS service with explicit SDK-aligned parameter object."""
    language = _TTS_LANGUAGE_MAP.get(target_language_code, Language.EN_IN)
    return SarvamTTSService(
        api_key=api_key,
        model=model,
        voice_id=voice_id,
        params=SarvamTTSService.InputParams(language=language),
    )
