"""
FastAPI server for the hotel concierge voice agent.

Supports two modes:
  - **Single-call (CLI)**: `uv run bot.py` — unchanged, for local development.
  - **Multi-call (server)**: `uvicorn server:app` — dispatches concurrent calls
    via `POST /join`, each running as an asyncio task.

The existing `GET /` endpoint is preserved as a stable entry point.
"""

from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager

import aiohttp
from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse
from loguru import logger

from pipecat.runner.daily import configure as daily_configure
from pipecat.runner.types import DailyRunnerArguments

from ai_hotel_concierge.db.connection import close_pool
from ai_hotel_concierge.runtime import bot

load_dotenv(override=True)

MAX_CONCURRENT_CALLS: int = int(os.getenv("MAX_CONCURRENT_CALLS", "5"))
DAILY_ROOM_TTL_HOURS: float = float(os.getenv("DAILY_ROOM_TTL_HOURS", "1.0"))

# call_id -> asyncio.Task  (active pipeline tasks)
_active_calls: dict[str, asyncio.Task] = {}


# ---------------------------------------------------------------------------
# Lifespan
# ---------------------------------------------------------------------------

@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Server starting (MAX_CONCURRENT_CALLS={})", MAX_CONCURRENT_CALLS)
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


# ---------------------------------------------------------------------------
# GET / — info page (stable entry point)
# ---------------------------------------------------------------------------

@app.get("/", response_class=HTMLResponse)
async def root():
    """Instructions to run the voice agent."""
    return """
    <!DOCTYPE html>
    <html>
    <head><title>Hotel Concierge Voice Agent</title></head>
    <body>
    <h1>Hotel Concierge Voice Agent</h1>
    <p>To talk to the concierge, run the voice agent and open the client URL:</p>
    <pre>uv run bot.py</pre>
    <p>Or use <code>POST /join</code> to start a new concurrent call via the server.</p>
    <p>Requires <code>SARVAM_API_KEY</code>, <code>OPENAI_API_KEY</code>,
    and <code>DAILY_API_KEY</code> (for server mode) in <code>.env</code>.</p>
    </body>
    </html>
    """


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

    # Create a fresh Daily room and token.
    async with aiohttp.ClientSession() as session:
        config = await daily_configure(
            session,
            api_key=daily_api_key,
            room_exp_duration=DAILY_ROOM_TTL_HOURS,
        )

    room_url: str = config.room_url
    token: str = config.token

    # Derive a call_id from the room name (matches resolve_call_id logic).
    from ai_hotel_concierge.call_context import extract_room_name, sanitize_identifier

    room_name = sanitize_identifier(extract_room_name(room_url))
    call_id = f"daily-{room_name}" if room_name else room_url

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
