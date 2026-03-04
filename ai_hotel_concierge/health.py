"""Startup connectivity health checks for all external services."""

from __future__ import annotations

import asyncio
import os

import aiohttp
import openai
from loguru import logger

from ai_hotel_concierge.db.connection import get_pool


async def check_services() -> None:
    """Check connectivity to DB, OpenAI, Sarvam, and Gemini at startup."""

    # DB
    try:
        pool = await get_pool()
        if pool is not None:
            await pool.fetchval("SELECT 1")
            logger.opt(colors=True).info("<bold>[ DB       ] ✓  Connected</bold>")
        else:
            logger.opt(colors=True).warning("<bold>[ DB       ] ✗  Unavailable — pool returned None</bold>")
    except Exception as exc:
        logger.opt(colors=True).warning("<bold>[ DB       ] ✗  Unavailable — {}</bold>", exc)

    # OpenAI
    try:
        client = openai.AsyncOpenAI(api_key=os.getenv("OPENAI_API_KEY"))
        await client.models.list()
        logger.opt(colors=True).info("<bold>[ OpenAI   ] ✓  Connected</bold>")
    except Exception as exc:
        logger.opt(colors=True).error("<bold>[ OpenAI   ] ✗  Failed — {}</bold>", exc)

    # Sarvam
    try:
        sarvam_key = os.getenv("SARVAM_API_KEY", "")
        async with aiohttp.ClientSession() as session:
            async with session.get(
                "https://api.sarvam.ai/",
                headers={"API-Subscription-Key": sarvam_key},
                timeout=aiohttp.ClientTimeout(total=5),
            ) as resp:
                logger.opt(colors=True).info(
                    "<bold>[ Sarvam   ] ✓  Reachable (HTTP {})</bold>", resp.status
                )
    except Exception as exc:
        logger.opt(colors=True).error("<bold>[ Sarvam   ] ✗  Unreachable — {}</bold>", exc)

    # Gemini (Google Cloud)
    try:
        import google.auth
        import google.auth.transport.requests
        from google.oauth2 import service_account

        _GEMINI_SCOPES = ["https://www.googleapis.com/auth/cloud-platform"]
        credentials_path = os.getenv("GOOGLE_CREDENTIALS_PATH")

        def _load_and_refresh():
            if credentials_path:
                creds = service_account.Credentials.from_service_account_file(
                    credentials_path, scopes=_GEMINI_SCOPES
                )
            else:
                creds, _ = google.auth.default(scopes=_GEMINI_SCOPES)
            creds.refresh(google.auth.transport.requests.Request())

        await asyncio.to_thread(_load_and_refresh)
        logger.opt(colors=True).info("<bold>[ Gemini   ] ✓  Credentials valid</bold>")
    except Exception as exc:
        logger.opt(colors=True).error("<bold>[ Gemini   ] ✗  Failed — {}</bold>", exc)
