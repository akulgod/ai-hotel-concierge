"""Sarvam runtime helpers (headers, model resolution, and service factories)."""

from __future__ import annotations

import os
import random

from loguru import logger
from pipecat.services.sarvam._sdk import sdk_headers
from pipecat.services.sarvam.stt import SarvamSTTService
from pipecat.services.sarvam.tts import SarvamTTSService
from pipecat.transcriptions.language import Language
from websockets.asyncio.client import connect as websocket_connect
from websockets.protocol import State

from ai_hotel_concierge.paths import DEFAULT_TTS_MODEL

_LAST_TTS_SPEAKER: str | None = None
_ALLOWED_TTS_SPEAKERS: list[str] = ["rohan", "sunny", "priya"]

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

    pool = [s for s in _ALLOWED_TTS_SPEAKERS if s != _LAST_TTS_SPEAKER]
    if not pool:
        pool = list(_ALLOWED_TTS_SPEAKERS)

    selected = random.SystemRandom().choice(pool)
    _LAST_TTS_SPEAKER = selected
    logger.info(
        "Selected session TTS speaker '{}' for model '{}' (pool={})",
        selected,
        tts_model,
        len(pool),
    )
    return selected


class _SarvamTTSServiceNoAutoPing(SarvamTTSService):
    """SarvamTTSService with the websockets library's built-in keepalive disabled.

    Cloud Run can drop or delay transport-level WebSocket ping/pong frames, causing
    the connection to close with 1011 "keepalive ping timeout". Disabling websockets'
    automatic pings (ping_interval=None) avoids the conflict; Sarvam's own application-
    level keepalive (sent by _keepalive_task_handler every 20s) keeps the connection alive.
    """

    async def _connect_websocket(self):
        try:
            if self._websocket and self._websocket.state is State.OPEN:
                return
            self._websocket = await websocket_connect(
                self._websocket_url,
                additional_headers={"api-subscription-key": self._api_key, **sdk_headers()},
                ping_interval=None,
            )
            logger.debug("Connected to Sarvam TTS Websocket (auto-ping disabled)")
            await self._send_config()
            await self._call_event_handler("on_connected")
        except Exception as e:
            await self.push_error(
                error_msg=f"Error connecting to Sarvam TTS Websocket: {e}", exception=e
            )
            self._websocket = None
            await self._call_event_handler("on_connection_error", f"{e}")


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
    return _SarvamTTSServiceNoAutoPing(
        api_key=api_key,
        model=model,
        voice_id=voice_id,
        sample_rate=22050,
        params=SarvamTTSService.InputParams(language=language, pace=1.2),
    )
