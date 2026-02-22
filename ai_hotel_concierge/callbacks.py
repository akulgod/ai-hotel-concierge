"""Callback request persistence and callback intent helpers."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import TypedDict

from loguru import logger

from ai_hotel_concierge.paths import CALLBACK_REQUESTS_PATH, ensure_runtime_dirs


class CallbackRequestRecord(TypedDict):
    call_id: str
    participant_id: str
    participant_name: str
    from_number: str
    guest_name: str
    topic: str
    preferred_time_or_note: str
    timestamp: str


def append_callback_request(
    *,
    call_id: str,
    participant_id: str,
    participant_name: str,
    from_number: str,
    guest_name: str,
    topic: str,
    preferred_time_or_note: str,
    path: Path = CALLBACK_REQUESTS_PATH,
) -> None:
    ensure_runtime_dirs()
    logger.info(
        "Scheduling manager callback: call_id={} participant_id={} guest_name={} topic={} "
        "preferred_time_or_note={}",
        call_id,
        participant_id or "-",
        guest_name or "Guest",
        (topic or "-").strip(),
        (preferred_time_or_note or "-").strip(),
    )

    record: CallbackRequestRecord = {
        "call_id": call_id,
        "participant_id": participant_id,
        "participant_name": participant_name,
        "from_number": from_number,
        "guest_name": guest_name,
        "topic": topic,
        "preferred_time_or_note": preferred_time_or_note,
        "timestamp": datetime.utcnow().isoformat() + "Z",
    }

    existing: list[CallbackRequestRecord] = []
    if path.exists():
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, list):
                existing = data
        except (json.JSONDecodeError, OSError):
            existing = []

    existing.append(record)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(existing, f, indent=2)

    logger.info("Manager callback persisted to {} (total_requests={})", path, len(existing))


def assistant_requested_callback(text: str) -> bool:
    lowered = (text or "").lower()
    indicators = (
        "a manager will call you back",
        "manager will call",
        "manager can call",
        "call you back",
        "callback",
        "call back",
        "[callback_required]",
        "callback required",
        "not covered in facts",
        "not covered by facts",
    )
    return any(indicator in lowered for indicator in indicators)


def user_requested_manager_callback(text: str) -> bool:
    lowered = (text or "").lower()
    indicators = (
        "manager callback",
        "callback",
        "call back",
        "call me back",
        "manager call",
        "manager to call",
        "speak to manager",
        "talk to manager",
    )
    return any(indicator in lowered for indicator in indicators)


def assistant_signals_unhandled_request(text: str) -> bool:
    """Detect likely unsupported-request language even without explicit callback phrase."""
    lowered = (text or "").lower()
    indicators = (
        "cannot",
        "can't",
        "unable",
        "do not have",
        "don't have",
        "not available",
        "not listed in the facts",
        "not in the facts",
        "i'm sorry, i don't",
        "sorry, i don't",
        "i cannot do that",
    )
    return any(indicator in lowered for indicator in indicators)
