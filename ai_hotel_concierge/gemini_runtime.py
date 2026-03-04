"""Gemini TTS runtime helpers and service factory."""

from __future__ import annotations

from typing import AsyncGenerator, Optional

from google.cloud import texttospeech_v1
from loguru import logger
from pipecat.frames.frames import ErrorFrame, Frame
from pipecat.services.google.tts import GeminiTTSService
from pipecat.utils.tracing.service_decorators import traced_tts

from ai_hotel_concierge.language import TTS_LANGUAGE_MAP


class _GeminiTTSWithRate(GeminiTTSService):
    """GeminiTTSService extended with speaking_rate support via StreamingAudioConfig."""

    def __init__(self, *, speaking_rate: float = 1.0, **kwargs):
        super().__init__(**kwargs)
        self._speaking_rate = speaking_rate

    @traced_tts
    async def run_tts(self, text: str, context_id: str) -> AsyncGenerator[Frame, None]:
        logger.debug(f"{self}: Generating TTS [{text}]")
        try:
            await self.start_ttfb_metrics()
            voice = texttospeech_v1.VoiceSelectionParams(
                language_code=self._settings["language"],
                name=self._voice_id,
                model_name=self._model,
            )
            streaming_config = texttospeech_v1.StreamingSynthesizeConfig(
                voice=voice,
                streaming_audio_config=texttospeech_v1.StreamingAudioConfig(
                    audio_encoding=texttospeech_v1.AudioEncoding.PCM,
                    sample_rate_hertz=self.sample_rate,
                    speaking_rate=self._speaking_rate,
                ),
            )
            async for frame in self._stream_tts(
                streaming_config, text, context_id, self._settings["prompt"]
            ):
                yield frame
        except Exception as e:
            yield ErrorFrame(error=f"Gemini TTS generation error: {str(e)}")


def create_gemini_tts_service(
    *,
    credentials_path: Optional[str],
    model: str,
    voice_id: str,
    target_language_code: str = "en-IN",
    speaking_rate: float = 1.0,
    prompt: Optional[str] = None,
) -> _GeminiTTSWithRate:
    """Create Gemini TTS service (gemini-2.5-flash-tts or gemini-2.5-pro-tts).

    credentials_path: path to a Google Cloud service account JSON file.
    Leave as None on Cloud Run — Application Default Credentials (ADC) are used automatically.
    speaking_rate: playback speed in [0.25, 2.0]; 1.0 is native speed.
    prompt: natural-language style instruction sent with every synthesis request.
    """
    language = TTS_LANGUAGE_MAP.get(target_language_code)
    return _GeminiTTSWithRate(
        credentials_path=credentials_path or None,
        model=model,
        voice_id=voice_id,
        speaking_rate=speaking_rate,
        params=GeminiTTSService.InputParams(language=language, prompt=prompt),
    )
