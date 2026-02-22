"""Core package for the AI hotel concierge voice agent."""

from __future__ import annotations

from typing import Any

__all__ = ["bot", "run_bot"]


def __getattr__(name: str) -> Any:
    if name in __all__:
        from ai_hotel_concierge.runtime import bot, run_bot

        exports = {"bot": bot, "run_bot": run_bot}
        return exports[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
