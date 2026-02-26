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


def persist_audio_only(
    *,
    call_id: str,
    audio_chunks: Sequence[bytes],
    audio_params: dict[str, Any],
    participant_name: str,
    room_number: str,
    recordings_dir: Path = RECORDINGS_DIR,
) -> str | None:
    """Write only the audio WAV file and return its absolute path.

    Returns None if there is no audio data to persist.
    """
    if not audio_chunks or not audio_params:
        return None

    ensure_runtime_dirs()

    date_bucket = datetime.utcnow().strftime("%d-%m-%y")
    customer_bucket = _sanitize_path_component(participant_name, default="Guest")
    room_bucket = _sanitize_path_component(room_number, default="unknown-room")
    call_dir = recordings_dir / date_bucket / customer_bucket / room_bucket
    call_dir.mkdir(parents=True, exist_ok=True)

    sample_rate = audio_params.get("sample_rate", 24000)
    num_channels = audio_params.get("num_channels", 1)
    audio_path = call_dir / f"{call_id}-audio.wav"
    with wave.open(str(audio_path), "wb") as wf:
        wf.setnchannels(num_channels)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"".join(audio_chunks))
    logger.info("Wrote audio to {}", audio_path)
    return str(audio_path)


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
    query: str,
    resolution_provided: str,
    callback_requested: bool,
    callback_topics: Sequence[str],
    recordings_dir: Path = RECORDINGS_DIR,
) -> None:
    """Write session JSON + audio WAV to local disk.

    .. deprecated::
        Superseded by :func:`persist_audio_only` (audio WAV only) + DB persistence in
        ``runtime.py``. Retained for backward compatibility — do not remove (invariant #11).
    """
    ensure_runtime_dirs()

    date_bucket = datetime.utcnow().strftime("%d-%m-%y")
    customer_bucket = _sanitize_path_component(participant_name, default="Guest")
    room_bucket = _sanitize_path_component(room_number, default="unknown-room")
    call_dir = recordings_dir / date_bucket / customer_bucket / room_bucket
    call_dir.mkdir(parents=True, exist_ok=True)

    session_payload = {
        "time": datetime.utcnow().isoformat() + "Z",
        "room number": room_number,
        "guest name": participant_name,
        "query": query,
        "resolution provided": resolution_provided,
        "callback requested": bool(callback_requested),
        "callback topics": [str(topic).strip() for topic in callback_topics if str(topic).strip()],
        "transcript": list(transcript_turns),
    }
    session_path = call_dir / f"{call_id}-session.json"
    with open(session_path, "w", encoding="utf-8") as f:
        json.dump(session_payload, f, indent=2, ensure_ascii=False)
    logger.info("Wrote call session to {}", session_path)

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
