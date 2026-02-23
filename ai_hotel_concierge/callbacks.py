"""Callback request persistence helpers."""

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
    topics: list[str]
    requested_by_guest: bool
    critical_unresolved: bool
    timestamp: str


def append_aggregated_callback_request(
    *,
    call_id: str,
    participant_id: str,
    participant_name: str,
    from_number: str,
    guest_name: str,
    topics: list[str],
    requested_by_guest: bool,
    critical_unresolved: bool,
    path: Path = CALLBACK_REQUESTS_PATH,
) -> None:
    ensure_runtime_dirs()
    logger.info(
        "Scheduling aggregated manager callback: call_id={} participant_id={} guest_name={} "
        "topics_count={} requested_by_guest={} critical_unresolved={}",
        call_id,
        participant_id or "-",
        guest_name or "Guest",
        len(topics),
        requested_by_guest,
        critical_unresolved,
    )

    record: CallbackRequestRecord = {
        "call_id": call_id,
        "participant_id": participant_id,
        "participant_name": participant_name,
        "from_number": from_number,
        "guest_name": guest_name,
        "topics": list(topics),
        "requested_by_guest": requested_by_guest,
        "critical_unresolved": critical_unresolved,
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

    logger.info(
        "Aggregated manager callback persisted to {} (total_requests={})", path, len(existing)
    )
