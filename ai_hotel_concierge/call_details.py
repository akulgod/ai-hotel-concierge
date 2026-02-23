"""Per-call details persistence helpers."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, TypedDict

from loguru import logger

from ai_hotel_concierge.paths import CALL_DETAILS_PATH, ensure_runtime_dirs

CallDetailsRecord = TypedDict(
    "CallDetailsRecord",
    {
        "time": str,
        "room number": str,
        "guest name": str,
        "query": str,
        "resolution provided": str,
        "callback requested": bool,
        "transcript": list[dict[str, Any]],
    },
)


def append_call_details(
    *,
    room_number: str,
    guest_name: str,
    query: str,
    resolution_provided: str,
    callback_requested: bool,
    transcript: list[dict[str, Any]],
    path: Path = CALL_DETAILS_PATH,
) -> None:
    ensure_runtime_dirs()

    record: CallDetailsRecord = {
        "time": datetime.utcnow().isoformat() + "Z",
        "room number": room_number,
        "guest name": guest_name,
        "query": query,
        "resolution provided": resolution_provided,
        "callback requested": callback_requested,
        "transcript": list(transcript),
    }

    existing: list[CallDetailsRecord] = []
    if path.exists():
        try:
            with open(path, encoding="utf-8") as file:
                payload = json.load(file)
            if isinstance(payload, list):
                existing = payload
        except (OSError, json.JSONDecodeError):
            existing = []

    existing.append(record)
    with open(path, "w", encoding="utf-8") as file:
        json.dump(existing, file, indent=2, ensure_ascii=False)

    logger.info("Call details persisted to {} (total_records={})", path, len(existing))
