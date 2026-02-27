"""Shared type definitions for the hotel concierge package."""

from __future__ import annotations

from typing import TypedDict


class TokenUsage(TypedDict):
    """Token usage counts returned by an OpenAI API call."""

    prompt_tokens: int
    completion_tokens: int
    cached_tokens: int
