"""
FastAPI server for the hotel concierge voice agent.

Supports two modes:
  - **Single-call (CLI)**: `uv run bot.py` — unchanged, for local development.
  - **Multi-call (server)**: `uvicorn server:app` — dispatches concurrent calls
    via `POST /join`, each running as an asyncio task.

`GET /` redirects to `/start-session` (the guest-facing entry point).
"""

from __future__ import annotations

import asyncio
import os
import re
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime

import aiohttp
import openai
from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse
from loguru import logger

from pipecat.runner.types import DailyRunnerArguments
from pipecat.transports.daily.utils import (
    DailyMeetingTokenParams,
    DailyMeetingTokenProperties,
    DailyRESTHelper,
    DailyRoomParams,
    DailyRoomProperties,
)

from ai_hotel_concierge.dashboard.router import router as dashboard_router
from ai_hotel_concierge.db.connection import close_pool, get_pool
from ai_hotel_concierge.runtime import bot

load_dotenv(override=True)

MAX_CONCURRENT_CALLS: int = int(os.getenv("MAX_CONCURRENT_CALLS", "5"))
DAILY_ROOM_TTL_HOURS: float = float(os.getenv("DAILY_ROOM_TTL_HOURS", "1.0"))

# call_id -> asyncio.Task  (active pipeline tasks)
_active_calls: dict[str, asyncio.Task] = {}


def _room_name_component(value: str, *, default: str, maxlen: int) -> str:
    """Sanitize a string for use as a Daily room name component (lowercase alphanumeric + hyphens)."""
    cleaned = re.sub(r"[^a-z0-9]+", "-", value.lower().strip())
    return (cleaned.strip("-") or default)[:maxlen]


# ---------------------------------------------------------------------------
# Startup service health checks
# ---------------------------------------------------------------------------

async def _check_services() -> None:
    """Check connectivity to DB, OpenAI, and Sarvam at startup. Logs bold status lines."""
    # DB check
    try:
        pool = await get_pool()
        if pool is not None:
            await pool.fetchval("SELECT 1")
            logger.opt(colors=True).info("<bold>[ DB       ] ✓  Connected</bold>")
        else:
            logger.opt(colors=True).warning("<bold>[ DB       ] ✗  Unavailable — pool returned None</bold>")
    except Exception as exc:
        logger.opt(colors=True).warning("<bold>[ DB       ] ✗  Unavailable — {}</bold>", exc)

    # OpenAI check
    try:
        client = openai.AsyncOpenAI(api_key=os.getenv("OPENAI_API_KEY"))
        await client.models.list()
        logger.opt(colors=True).info("<bold>[ OpenAI   ] ✓  Connected</bold>")
    except Exception as exc:
        logger.opt(colors=True).error("<bold>[ OpenAI   ] ✗  Failed — {}</bold>", exc)

    # Sarvam check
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


# ---------------------------------------------------------------------------
# Lifespan
# ---------------------------------------------------------------------------

@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Server starting (MAX_CONCURRENT_CALLS={})", MAX_CONCURRENT_CALLS)
    await _check_services()
    yield
    # Shutdown: cancel active pipeline tasks, then close the DB pool.
    for call_id, task in list(_active_calls.items()):
        logger.info("Cancelling active call {} on shutdown", call_id)
        task.cancel()
    if _active_calls:
        await asyncio.wait(_active_calls.values(), timeout=10.0)
    _active_calls.clear()
    await close_pool()
    logger.info("Server shutdown complete")


app = FastAPI(
    title="Hotel Concierge Voice Agent",
    description="Prototype AI voice concierge using Sarvam STT/TTS, OpenAI LLM, and Daily.co",
    lifespan=lifespan,
)
app.include_router(dashboard_router)


# ---------------------------------------------------------------------------
# GET / — redirect to guest-facing entry point
# ---------------------------------------------------------------------------

@app.get("/")
async def root():
    """Redirect to the guest-facing session start page."""
    return RedirectResponse(url="/start-session")


# ---------------------------------------------------------------------------
# POST /join — create a Daily room and spawn a bot task
# ---------------------------------------------------------------------------

@app.post("/join")
async def join(request: Request):
    """Create a new Daily room, spawn a concierge bot, and return the room URL."""
    if len(_active_calls) >= MAX_CONCURRENT_CALLS:
        return JSONResponse(
            status_code=503,
            content={
                "error": "concurrency_limit",
                "detail": f"Max concurrent calls ({MAX_CONCURRENT_CALLS}) reached. Try again later.",
            },
        )

    daily_api_key = os.getenv("DAILY_API_KEY")
    if not daily_api_key:
        return JSONResponse(
            status_code=500,
            content={"error": "config_error", "detail": "DAILY_API_KEY is not set on the server."},
        )

    # Parse optional body (guest metadata, room_number, etc.)
    try:
        body = await request.json()
    except Exception:
        body = {}

    # Build a structured room name mirroring the local recording path:
    # hotel-{DDMMYY}-{guest}-{room}  (e.g. hotel-270226-priya-204)
    date_str = datetime.utcnow().strftime("%d%m%y")
    guest_slug = _room_name_component(str(body.get("guest name", "")), default="guest", maxlen=10)
    room_slug = _room_name_component(str(body.get("room number", "")), default="room", maxlen=8)
    suffix = uuid.uuid4().hex[:4]
    room_name = f"hotel-{date_str}-{guest_slug}-{room_slug}-{suffix}"

    # Create a fresh Daily room and token with cloud recording enabled.
    # enable_recording="cloud" on the room permits recording; start_cloud_recording=True
    # on the token triggers it automatically when the bot joins.
    room_properties = DailyRoomProperties(
        enable_recording="cloud",
        exp=time.time() + (DAILY_ROOM_TTL_HOURS * 60 * 60),
        eject_at_room_exp=True,
    )
    token_properties = DailyMeetingTokenProperties(start_cloud_recording=True)
    async with aiohttp.ClientSession() as session:
        rest = DailyRESTHelper(daily_api_key=daily_api_key, aiohttp_session=session)
        room = await rest.create_room(DailyRoomParams(name=room_name, properties=room_properties))
        token = await rest.get_token(
            room.url,
            expiry_time=DAILY_ROOM_TTL_HOURS * 60 * 60,
            params=DailyMeetingTokenParams(properties=token_properties),
        )

    room_url: str = room.url
    call_id = f"daily-{room_name}"

    # Build runner arguments — `body` carries guest metadata through to
    # extract_participant_metadata() inside the pipeline.
    runner_args = DailyRunnerArguments(room_url=room_url, token=token, body=body)
    runner_args.handle_sigint = False

    async def _run_bot_task() -> None:
        try:
            await bot(runner_args)
        except asyncio.CancelledError:
            logger.info("Call {} cancelled", call_id)
        except Exception:
            logger.exception("Call {} crashed", call_id)

    task = asyncio.create_task(_run_bot_task(), name=f"call-{call_id}")

    def _on_task_done(t: asyncio.Task) -> None:
        _active_calls.pop(call_id, None)
        logger.info("Call {} finished (active={})", call_id, len(_active_calls))

    task.add_done_callback(_on_task_done)
    _active_calls[call_id] = task

    logger.info("Spawned call {} (active={})", call_id, len(_active_calls))
    return {"room_url": room_url, "call_id": call_id}


# ---------------------------------------------------------------------------
# GET /calls — active call status
# ---------------------------------------------------------------------------

@app.get("/calls")
async def calls():
    """Return a snapshot of active concurrent calls."""
    return {
        "active_count": len(_active_calls),
        "max_concurrent": MAX_CONCURRENT_CALLS,
        "active_call_ids": list(_active_calls.keys()),
    }
