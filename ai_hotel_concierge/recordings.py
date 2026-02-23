"""Transcript and audio recording utilities."""

from __future__ import annotations

import json
import re
import wave
from datetime import datetime
from pathlib import Path
from typing import Any, Sequence

from loguru import logger

from ai_hotel_concierge.paths import RECORDINGS_DIR, ensure_runtime_dirs


def normalize_timestamp(value: Any) -> str | int | float | None:
    if value is None:
        return None
    if isinstance(value, (str, int, float)):
        return value
    return str(value)


def _sanitize_path_component(value: str, default: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", value or "")
    normalized = cleaned.strip("-_.")
    return normalized[:120] or default


def persist_call_recording(
    *,
    call_id: str,
    transcript_turns: Sequence[dict[str, Any]],
    audio_chunks: Sequence[bytes],
    audio_params: dict[str, Any],
    participant_name: str,
    room_number: str,
    recordings_dir: Path = RECORDINGS_DIR,
) -> None:
    ensure_runtime_dirs()

    date_bucket = datetime.utcnow().strftime("%d-%m-%y")
    customer_bucket = _sanitize_path_component(participant_name, default="Guest")
    room_bucket = _sanitize_path_component(room_number, default="unknown-room")
    call_dir = recordings_dir / date_bucket / customer_bucket / room_bucket
    call_dir.mkdir(parents=True, exist_ok=True)

    transcript_path = call_dir / f"{call_id}-transcript.json"
    with open(transcript_path, "w", encoding="utf-8") as f:
        json.dump(list(transcript_turns), f, indent=2, ensure_ascii=False)
    logger.info("Wrote transcript to {}", transcript_path)

    if audio_chunks and audio_params:
        sample_rate = audio_params.get("sample_rate", 24000)
        num_channels = audio_params.get("num_channels", 1)
        audio_path = call_dir / f"{call_id}-audio.wav"
        with wave.open(str(audio_path), "wb") as wf:
            wf.setnchannels(num_channels)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            wf.writeframes(b"".join(audio_chunks))
        logger.info("Wrote audio to {}", audio_path)
