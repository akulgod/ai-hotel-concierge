"""Facts loading and system prompt rendering."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ai_hotel_concierge.paths import HOTEL_FACTS_PATH, SYSTEM_PROMPT_TEMPLATE_PATH


def load_hotel_facts(path: Path = HOTEL_FACTS_PATH) -> dict[str, Any]:
    if not path.exists():
        raise FileNotFoundError(f"Hotel facts file not found: {path}")

    try:
        with open(path, encoding="utf-8") as f:
            facts = json.load(f)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Hotel facts JSON is invalid: {path}") from exc

    if not isinstance(facts, dict) or not facts:
        raise ValueError(f"Hotel facts must be a non-empty JSON object: {path}")

    return facts


def load_system_prompt_template(path: Path = SYSTEM_PROMPT_TEMPLATE_PATH) -> str:
    if not path.exists():
        raise FileNotFoundError(f"System prompt template not found: {path}")

    with open(path, encoding="utf-8") as f:
        template = f.read().strip()

    if "{{FACTS_JSON}}" not in template or "{{CALLBACK_INSTRUCTION}}" not in template:
        raise ValueError(
            "System prompt template must include {{FACTS_JSON}} and "
            "{{CALLBACK_INSTRUCTION}} placeholders."
        )

    return template


def build_concierge_system_prompt(facts: dict[str, Any], tool_calling_enabled: bool) -> str:
    facts_text = json.dumps(facts, indent=2, ensure_ascii=False)
    callback_instruction = (
        "Say a brief polite no if needed, then clearly say a manager will call them back. "
        "Then call the schedule_manager_callback tool exactly once in the same user turn. "
        "Set guest_name, topic, and preferred_time_or_note only from the guest's words. "
        "Use Guest if no name was provided and use an empty string if no preferred time or note "
        "was provided. Never skip this tool call when callback is required."
        if tool_calling_enabled
        else "Say a brief polite no if needed, then clearly say a manager will call them back and "
        "ask for their name and preferred callback time."
    )
    template = load_system_prompt_template()
    return template.replace("{{FACTS_JSON}}", facts_text).replace(
        "{{CALLBACK_INSTRUCTION}}", callback_instruction
    )
