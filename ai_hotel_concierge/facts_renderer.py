"""Renders hotel facts dict as a compact plain-text block for LLM injection.

Produces significantly fewer tokens than JSON formatting by eliminating
structural overhead (braces, quotes, commas, indentation). Each top-level
section in the facts dict becomes one line; key:value pairs are pipe-separated.

Example output:
    [hotel] name: The Grand Heritage | address: 123 MG Road, Bangalore 560001
    [amenities] wifi: Free, all rooms | pool: Rooftop, 6 AM–10 PM
"""

from __future__ import annotations

from typing import Any


def _render_value(value: Any) -> str:
    if isinstance(value, list):
        return ", ".join(str(item) for item in value)
    return str(value)


def render_facts_as_text(facts: dict[str, Any]) -> str:
    """Convert a facts dict to a compact line-per-section plain-text block.

    Each top-level key becomes a labelled line ``[section] k: v | k: v ...``.
    Nested dicts are flattened into pipe-separated key:value pairs on that line.
    Lists are joined with commas.
    """
    lines = []
    for section, content in facts.items():
        if isinstance(content, dict):
            pairs = " | ".join(f"{k}: {_render_value(v)}" for k, v in content.items())
            lines.append(f"[{section}] {pairs}")
        elif isinstance(content, list):
            lines.append(f"[{section}] {_render_value(content)}")
        else:
            lines.append(f"[{section}] {content}")
    return "\n".join(lines)
