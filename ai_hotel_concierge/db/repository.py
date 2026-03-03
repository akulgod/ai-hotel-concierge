"""Async insert/upsert functions for all database tables.

Every function wraps its database write in try/except and logs failures as
warnings — DB errors must never crash a live call (invariant #9).
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Sequence

import asyncpg
from loguru import logger


async def insert_call(
    pool: asyncpg.Pool,
    *,
    call_id: str,
    room_number: str,
    call_start_time: datetime,
    call_end_time: datetime,
    handled_by: str,
    status: str = "completed",
    primary_intent: str | None = None,
    intent_confidence: float | None = None,
    resolution_summary: str | None = None,
    callback_requested: bool = False,
) -> None:
    """Insert a row into the calls table."""
    try:
        await pool.execute(
            """
            INSERT INTO calls (
                call_id, room_number, call_start_time, call_end_time,
                handled_by, status, primary_intent, intent_confidence,
                resolution_summary, callback_requested
            ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)
            """,
            call_id,
            room_number,
            call_start_time,
            call_end_time,
            handled_by,
            status,
            primary_intent,
            intent_confidence,
            resolution_summary,
            callback_requested,
        )
        logger.info("Inserted call record: call_id={}", call_id)
    except Exception as exc:
        logger.warning("Failed to insert call record (call_id={}): {}", call_id, exc)


async def insert_call_messages(
    pool: asyncpg.Pool,
    *,
    call_id: str,
    transcript_turns: Sequence[dict[str, Any]],
) -> None:
    """Batch-insert all transcript messages into call_messages."""
    if not transcript_turns:
        return
    try:
        rows = []
        for idx, turn in enumerate(transcript_turns):
            speaker = turn.get("role", "user")
            message_text = turn.get("content", "") or ""
            raw_ts = turn.get("timestamp")
            if isinstance(raw_ts, str):
                try:
                    ts = datetime.fromisoformat(raw_ts.replace("Z", "+00:00"))
                except (ValueError, TypeError):
                    ts = datetime.now(timezone.utc)
            elif isinstance(raw_ts, (int, float)):
                try:
                    ts = datetime.utcfromtimestamp(raw_ts)
                except (ValueError, OSError):
                    ts = datetime.now(timezone.utc)
            else:
                ts = datetime.now(timezone.utc)
            turn_latency_ms = int(turn.get("turn_latency_ms", 0) or 0)
            rows.append((call_id, speaker, message_text, idx + 1, ts, turn_latency_ms))

        await pool.executemany(
            """
            INSERT INTO call_messages (call_id, speaker, message_text, sequence_number, timestamp, turn_latency_ms)
            VALUES ($1, $2, $3, $4, $5, $6)
            """,
            rows,
        )
        logger.info("Inserted {} call messages for call_id={}", len(rows), call_id)
    except Exception as exc:
        logger.warning(
            "Failed to insert call messages (call_id={}, count={}): {}",
            call_id,
            len(transcript_turns),
            exc,
        )


async def insert_call_recording(
    pool: asyncpg.Pool,
    *,
    call_id: str,
    audio_path: str | None,
    transcript_turns: Sequence[dict[str, Any]],
    transcript_confidence: float | None = None,
) -> None:
    """Insert a row into call_recordings with audio path and transcript JSONB."""
    try:
        transcript_json = json.dumps(list(transcript_turns), ensure_ascii=False)
        await pool.execute(
            """
            INSERT INTO call_recordings (call_id, audio_s3_url, transcript, transcript_confidence)
            VALUES ($1, $2, $3::jsonb, $4)
            """,
            call_id,
            audio_path,
            transcript_json,
            transcript_confidence,
        )
        logger.info("Inserted call recording for call_id={}", call_id)
    except Exception as exc:
        logger.warning("Failed to insert call recording (call_id={}): {}", call_id, exc)


async def insert_model_invocations(
    pool: asyncpg.Pool,
    *,
    call_id: str,
    invocations: Sequence[dict[str, Any]],
) -> None:
    """Batch-insert model invocation records.

    Each dict in *invocations* should have keys:
        model_type, model_name, input_tokens, output_tokens, cached_tokens, latency_ms, cost_estimate
    """
    if not invocations:
        return
    try:
        rows = []
        for inv in invocations:
            rows.append((
                call_id,
                inv["model_type"],
                inv["model_name"],
                inv.get("input_tokens", 0),
                inv.get("output_tokens", 0),
                inv.get("latency_ms", 0),
                inv.get("cost_estimate", 0.0),
                inv.get("cached_tokens", 0),
            ))
        await pool.executemany(
            """
            INSERT INTO model_invocations
                (call_id, model_type, model_name, input_tokens, output_tokens,
                 latency_ms, cost_estimate, cached_tokens)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
            """,
            rows,
        )
        logger.info("Inserted {} model invocations for call_id={}", len(rows), call_id)
    except Exception as exc:
        logger.warning(
            "Failed to insert model invocations (call_id={}): {}", call_id, exc
        )


async def insert_call_action(
    pool: asyncpg.Pool,
    *,
    call_id: str,
    department: str,
    action_type: str,
    extracted_details: dict[str, Any],
    idempotency_key: str,
    processing_status: str = "pending",
) -> None:
    """Insert a call_actions row. Uses ON CONFLICT DO NOTHING for idempotency."""
    try:
        details_json = json.dumps(extracted_details, ensure_ascii=False)
        await pool.execute(
            """
            INSERT INTO call_actions
                (call_id, department, action_type, extracted_details,
                 idempotency_key, processing_status)
            VALUES ($1, $2, $3, $4::jsonb, $5, $6)
            ON CONFLICT (idempotency_key) DO NOTHING
            """,
            call_id,
            department,
            action_type,
            details_json,
            idempotency_key,
            processing_status,
        )
        logger.info(
            "Inserted call action: call_id={} type={} key={}",
            call_id,
            action_type,
            idempotency_key,
        )
    except Exception as exc:
        logger.warning(
            "Failed to insert call action (call_id={}, key={}): {}",
            call_id,
            idempotency_key,
            exc,
        )
