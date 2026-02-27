"""Facts loading and system prompt rendering."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ai_hotel_concierge.facts_renderer import render_facts_as_text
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


def build_concierge_system_prompt(facts: dict[str, Any]) -> str:
    facts_text = render_facts_as_text(facts)
    callback_instruction = (
        "For unsupported non-critical requests, say a brief polite no and continue helping with "
        "what you can. Mention manager callback only if the guest explicitly asks for a manager "
        "or if the issue is critical unresolved (access/lockout, safety, medical urgency, or "
        "payment/billing blocker). If the guest later declines callback, acknowledge and continue "
        "without further callback mention."
    )
    template = load_system_prompt_template()
    return template.replace("{{FACTS_JSON}}", facts_text).replace(
        "{{CALLBACK_INSTRUCTION}}", callback_instruction
    )
