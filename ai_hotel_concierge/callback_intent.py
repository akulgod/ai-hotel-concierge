"""LLM-driven callback intent classification helpers."""

from __future__ import annotations

import json
import time
from typing import Any, Literal, TypedDict
from urllib.error import URLError
from urllib.request import Request, urlopen

from loguru import logger

from ai_hotel_concierge.types import TokenUsage

CallbackMarker = Literal["CALLBACK_REQUIRED", "NO_CALLBACK"]


class CallbackIntent(TypedDict):
    marker: CallbackMarker
    guest_name: str
    topic: str
    requested_by_guest: bool
    is_critical_unresolved: bool
    cancel_callback: bool


class CallbackIntentResult(TypedDict):
    intent: CallbackIntent
    token_usage: TokenUsage
    latency_ms: int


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


def _empty_usage() -> TokenUsage:
    return {"prompt_tokens": 0, "completion_tokens": 0, "cached_tokens": 0}


def classify_callback_intent(
    *,
    api_key: str,
    model: str,
    latest_user_query: str,
    latest_assistant_response: str,
    participant_name: str,
) -> CallbackIntentResult:
    system_prompt = (
        "Classify whether a hotel concierge manager callback is required for "
        "the latest user query. "
        "Return JSON only with fields marker, guest_name, topic, "
        "requested_by_guest, is_critical_unresolved, cancel_callback. "
        "marker must be CALLBACK_REQUIRED or NO_CALLBACK. Choose CALLBACK_REQUIRED when "
        "the guest explicitly asks for a manager callback or when the issue is unresolved "
        "and critical (access/lockout, safety, medical urgency, payment/billing blocker). "
        "Choose NO_CALLBACK for non-critical unsupported requests that can be politely declined "
        "without manager escalation. Set cancel_callback=true when the guest clearly says they "
        "do not want a manager callback anymore. "
        "topic must be a brief, specific description of the actual guest concern — "
        "e.g. 'broken AC in room 204', 'billing dispute for restaurant charges'. "
        "Never use generic phrases like 'manager callback requested'."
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

    t0 = time.perf_counter()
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
            "intent": {
                "marker": "NO_CALLBACK",
                "guest_name": participant_name or "Guest",
                "topic": latest_user_query.strip(),
                "requested_by_guest": False,
                "is_critical_unresolved": False,
                "cancel_callback": False,
            },
            "token_usage": _empty_usage(),
            "latency_ms": 0,
        }
    latency_ms = int((time.perf_counter() - t0) * 1000)

    response_payload: dict[str, Any] = {}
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

    # Extract token usage from the API response
    usage_raw = response_payload.get("usage", {}) if isinstance(response_payload, dict) else {}
    cached_tokens = int(
        (usage_raw.get("prompt_tokens_details") or {}).get("cached_tokens", 0)
    )
    usage: TokenUsage = {
        "prompt_tokens": int(usage_raw.get("prompt_tokens", 0)),
        "completion_tokens": int(usage_raw.get("completion_tokens", 0)),
        "cached_tokens": cached_tokens,
    }

    guest_name = _to_string(parsed.get("guest_name"), participant_name or "Guest") or "Guest"
    topic = _to_string(parsed.get("topic"), latest_user_query.strip())
    topic = topic or latest_user_query.strip()
    marker = _normalize_marker(parsed.get("marker"))
    requested_by_guest = _to_bool(parsed.get("requested_by_guest"), False)
    is_critical_unresolved = _to_bool(parsed.get("is_critical_unresolved"), False)
    cancel_callback = _to_bool(parsed.get("cancel_callback"), False)

    return {
        "intent": {
            "marker": marker,
            "guest_name": guest_name,
            "topic": topic,
            "requested_by_guest": requested_by_guest,
            "is_critical_unresolved": is_critical_unresolved,
            "cancel_callback": cancel_callback,
        },
        "token_usage": usage,
        "latency_ms": latency_ms,
    }
