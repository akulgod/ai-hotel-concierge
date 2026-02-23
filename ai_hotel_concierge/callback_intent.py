"""LLM-driven callback intent classification helpers."""

from __future__ import annotations

import json
from typing import Any, Literal, TypedDict
from urllib.error import URLError
from urllib.request import Request, urlopen

from loguru import logger

CallbackMarker = Literal["CALLBACK_REQUIRED", "NO_CALLBACK"]


class CallbackIntent(TypedDict):
    marker: CallbackMarker
    guest_name: str
    topic: str
    preferred_time_or_note: str
    requested_by_guest: bool
    is_critical_unresolved: bool
    cancel_callback: bool


def _normalize_marker(value: str | None) -> CallbackMarker:
    normalized = (value or "").strip().upper()
    return "CALLBACK_REQUIRED" if normalized == "CALLBACK_REQUIRED" else "NO_CALLBACK"


def _to_string(value: Any, default: str = "") -> str:
    if isinstance(value, str):
        return value.strip()
    return default


def _to_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"true", "yes", "1"}:
            return True
        if normalized in {"false", "no", "0"}:
            return False
    return default


def classify_callback_intent(
    *,
    api_key: str,
    model: str,
    facts: dict[str, Any],
    latest_user_query: str,
    latest_assistant_response: str,
    participant_name: str,
) -> CallbackIntent:
    system_prompt = (
        "Classify whether a hotel concierge manager callback is required for "
        "the latest user query. "
        "Return JSON only with fields marker, guest_name, topic, preferred_time_or_note, "
        "requested_by_guest, is_critical_unresolved, cancel_callback. "
        "marker must be CALLBACK_REQUIRED or NO_CALLBACK. Choose CALLBACK_REQUIRED when "
        "the guest explicitly asks for a manager callback or when the issue is unresolved "
        "and critical (access/lockout, safety, medical urgency, payment/billing blocker). "
        "Choose NO_CALLBACK for non-critical unsupported requests that can be politely declined "
        "without manager escalation. Set cancel_callback=true when the guest clearly says they "
        "do not want a manager callback anymore."
    )
    payload = {
        "model": model,
        "temperature": 0,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": system_prompt},
            {
                "role": "user",
                "content": json.dumps(
                    {
                        "facts": facts,
                        "latest_user_query": latest_user_query,
                        "latest_assistant_response": latest_assistant_response,
                        "participant_name": participant_name,
                    },
                    ensure_ascii=False,
                ),
            },
        ],
    }

    request = Request(
        "https://api.openai.com/v1/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )

    try:
        with urlopen(request, timeout=20) as response:
            raw_response = response.read().decode("utf-8")
    except URLError as exc:
        logger.warning(
            "Callback intent classification failed for transport reason; "
            "skipping callback enforcement for this turn: {}",
            exc,
        )
        return {
            "marker": "NO_CALLBACK",
            "guest_name": participant_name or "Guest",
            "topic": latest_user_query.strip(),
            "preferred_time_or_note": "",
            "requested_by_guest": False,
            "is_critical_unresolved": False,
            "cancel_callback": False,
        }

    try:
        response_payload = json.loads(raw_response)
        content = (
            response_payload.get("choices", [{}])[0]
            .get("message", {})
            .get("content", "{}")
        )
        parsed = json.loads(content)
    except (json.JSONDecodeError, IndexError, TypeError):
        logger.warning(
            "Callback intent classification returned non-JSON payload; "
            "skipping callback enforcement for this turn"
        )
        parsed = {"marker": "NO_CALLBACK"}

    guest_name = _to_string(parsed.get("guest_name"), participant_name or "Guest") or "Guest"
    topic = _to_string(parsed.get("topic"), latest_user_query.strip())
    topic = topic or latest_user_query.strip()
    preferred_time_or_note = _to_string(parsed.get("preferred_time_or_note"), "")
    marker = _normalize_marker(parsed.get("marker"))
    requested_by_guest = _to_bool(parsed.get("requested_by_guest"), False)
    is_critical_unresolved = _to_bool(parsed.get("is_critical_unresolved"), False)
    cancel_callback = _to_bool(parsed.get("cancel_callback"), False)

    return {
        "marker": marker,
        "guest_name": guest_name,
        "topic": topic,
        "preferred_time_or_note": preferred_time_or_note,
        "requested_by_guest": requested_by_guest,
        "is_critical_unresolved": is_critical_unresolved,
        "cancel_callback": cancel_callback,
    }
