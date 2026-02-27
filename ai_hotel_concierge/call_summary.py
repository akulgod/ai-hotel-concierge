"""Call-level summary helpers for session persistence."""

from __future__ import annotations

import json
import time
from typing import Any, TypedDict
from urllib.error import URLError
from urllib.request import Request, urlopen

from loguru import logger

from ai_hotel_concierge.types import TokenUsage


class CallSummary(TypedDict):
    query: str
    resolution_provided: str


class CallSummaryResult(TypedDict):
    summary: CallSummary
    token_usage: TokenUsage
    latency_ms: int


def _clean_text(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    return value.strip()


def _dedupe_items(values: list[str]) -> list[str]:
    deduped: list[str] = []
    seen: set[str] = set()
    for value in values:
        normalized = value.casefold()
        if normalized in seen:
            continue
        deduped.append(value)
        seen.add(normalized)
    return deduped


def _summarize_topic_list(topics: list[str], empty_text: str) -> str:
    clean_topics = _dedupe_items([_clean_text(topic) for topic in topics if _clean_text(topic)])
    if not clean_topics:
        return empty_text
    if len(clean_topics) == 1:
        return clean_topics[0]
    if len(clean_topics) == 2:
        return f"{clean_topics[0]} and {clean_topics[1]}"
    return ", ".join(clean_topics[:-1]) + f", and {clean_topics[-1]}"


def _fallback_summary(
    transcript_turns: list[dict[str, Any]],
    callback_topics: list[str],
    callback_requested: bool,
) -> CallSummary:
    user_turns = [
        _clean_text(turn.get("content"))
        for turn in transcript_turns
        if turn.get("role") == "user" and _clean_text(turn.get("content"))
    ]
    assistant_turns = [
        _clean_text(turn.get("content"))
        for turn in transcript_turns
        if turn.get("role") == "assistant" and _clean_text(turn.get("content"))
    ]

    distinct_user_turns = _dedupe_items(user_turns)
    distinct_assistant_turns = _dedupe_items(
        [text for text in assistant_turns if text != "Front desk, how may I help you?"]
    )

    if distinct_user_turns:
        topic_summary = _summarize_topic_list(
            distinct_user_turns[:3], "general assistance during the call"
        )
        query = f"Guest asked for {topic_summary}."
    else:
        query = "Guest did not state a clear request."

    if distinct_assistant_turns:
        provided_summary = _summarize_topic_list(
            distinct_assistant_turns[:2], "available concierge support"
        )
        resolution_core = f"Agent provided {provided_summary}."
    else:
        resolution_core = "Agent provided available concierge support."

    if callback_requested and callback_topics:
        callback_summary = _summarize_topic_list(callback_topics, "follow-up assistance")
        callback_text = f"Manager callback requested for {callback_summary}."
    else:
        callback_text = "No manager callback was scheduled."

    return {
        "query": query,
        "resolution_provided": f"{resolution_core} {callback_text}",
    }


def _empty_usage() -> TokenUsage:
    return {"prompt_tokens": 0, "completion_tokens": 0, "cached_tokens": 0}


def summarize_call_needs_and_resolution(
    *,
    api_key: str,
    model: str,
    transcript_turns: list[dict[str, Any]],
    callback_topics: list[str],
    callback_requested: bool,
    guest_name: str,
    room_number: str,
) -> CallSummaryResult:
    """Generate English call-level query/resolution summary with deterministic fallback."""

    fallback = _fallback_summary(transcript_turns, callback_topics, callback_requested)
    if not transcript_turns:
        return {"summary": fallback, "token_usage": _empty_usage(), "latency_ms": 0}

    system_prompt = (
        "Summarize a hotel concierge call in English using JSON only. "
        "Return {\"query\": string, \"resolution_provided\": string}. "
        "query: summarize the overall guest needs in 1 short sentence. "
        "resolution_provided: summarize how the concierge helped and what remained unresolved, "
        "including callback outcome in 1-2 short sentences. "
        "Use transcript and callback fields as source of truth."
    )
    payload = {
        "model": model,
        "temperature": 0.2,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": system_prompt},
            {
                "role": "user",
                "content": json.dumps(
                    {
                        "guest_name": guest_name,
                        "room_number": room_number,
                        "callback_requested": callback_requested,
                        "callback_topics": callback_topics,
                        "transcript_turns": transcript_turns,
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
        logger.warning("Call summary generation failed for transport reason: {}", exc)
        return {"summary": fallback, "token_usage": _empty_usage(), "latency_ms": 0}
    latency_ms = int((time.perf_counter() - t0) * 1000)

    try:
        response_payload = json.loads(raw_response)
        content = (
            response_payload.get("choices", [{}])[0]
            .get("message", {})
            .get("content", "{}")
        )
        parsed = json.loads(content)
    except (json.JSONDecodeError, IndexError, TypeError):
        logger.warning("Call summary generation returned non-JSON payload; using fallback summary")
        return {"summary": fallback, "token_usage": _empty_usage(), "latency_ms": latency_ms}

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

    query = _clean_text(parsed.get("query")) or fallback["query"]
    resolution = _clean_text(parsed.get("resolution_provided")) or fallback["resolution_provided"]
    return {
        "summary": {"query": query, "resolution_provided": resolution},
        "token_usage": usage,
        "latency_ms": latency_ms,
    }
