"""Call-start guest profile parsing helpers."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, TypedDict

from loguru import logger

from ai_hotel_concierge.paths import PROJECT_ROOT


class GuestProfile(TypedDict, total=False):
    room_number: str
    guest_name: str
    likes: list[str]


def _as_dict(value: Any) -> dict[str, Any]:
    if hasattr(value, "model_dump"):
        value = value.model_dump()
    if isinstance(value, dict):
        return value
    return {}


def _normalize_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    return str(value).strip()


def _normalize_likes(value: Any) -> list[str] | None:
    if value is None:
        return None

    items: list[Any]
    if isinstance(value, str):
        items = value.split(",")
    elif isinstance(value, (list, tuple)):
        items = list(value)
    else:
        return None

    normalized = [_normalize_text(item) for item in items]
    return [item for item in normalized if item]


def _extract_profile_from_mapping(mapping: dict[str, Any]) -> GuestProfile | None:
    if not isinstance(mapping, dict):
        return None

    profile: GuestProfile = {}

    room_number = (
        mapping.get("room number")
        or mapping.get("room_number")
        or mapping.get("roomNumber")
        or mapping.get("room")
    )
    normalized_room = _normalize_text(room_number)
    if normalized_room:
        profile["room_number"] = normalized_room

    guest_name = (
        mapping.get("guest name")
        or mapping.get("guest_name")
        or mapping.get("guestName")
        or mapping.get("guest")
    )
    normalized_guest = _normalize_text(guest_name)
    if normalized_guest:
        profile["guest_name"] = normalized_guest

    if "likes" in mapping:
        likes = _normalize_likes(mapping.get("likes"))
        if likes is not None:
            profile["likes"] = likes

    return profile or None


def _merge_profiles(primary: GuestProfile | None, secondary: GuestProfile | None) -> GuestProfile | None:
    if not primary and not secondary:
        return None
    merged: GuestProfile = {}
    if primary:
        merged.update(primary)
    if secondary:
        for key, value in secondary.items():
            if key not in merged:
                merged[key] = value
    return merged


def parse_profile_from_call_start_payload(body: Any) -> GuestProfile | None:
    """Extract guest profile from runtime call payload."""

    body_mapping = _as_dict(body)
    if not body_mapping:
        return None

    direct_profile = _extract_profile_from_mapping(body_mapping)
    dialin_profile = _extract_profile_from_mapping(_as_dict(body_mapping.get("dialin_settings")))
    return _merge_profiles(direct_profile, dialin_profile)


def load_profile_from_json_path(path: str | Path | None) -> GuestProfile | None:
    """Load fallback guest profile from a JSON file."""

    if not path:
        return None

    profile_path = Path(path).expanduser()
    if not profile_path.is_absolute():
        profile_path = PROJECT_ROOT / profile_path

    if not profile_path.exists():
        logger.warning("Call-start guest profile file not found: {}", profile_path)
        return None

    try:
        with open(profile_path, encoding="utf-8") as file:
            payload = json.load(file)
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("Could not load call-start guest profile file {}: {}", profile_path, exc)
        return None

    if not isinstance(payload, dict):
        logger.warning("Call-start guest profile file must contain a JSON object: {}", profile_path)
        return None

    profile = _extract_profile_from_mapping(payload)
    if not profile:
        logger.warning("Call-start guest profile file has no supported keys: {}", profile_path)
        return None
    return profile


def resolve_guest_profile(call_start_body: Any, fallback_path: str | Path | None) -> GuestProfile | None:
    """Resolve guest profile from payload first, then fallback file."""

    payload_profile = parse_profile_from_call_start_payload(call_start_body)
    if payload_profile:
        return payload_profile
    return load_profile_from_json_path(fallback_path)
