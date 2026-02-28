"""Async DB query functions for the metrics dashboard.

Both functions return safe zero/empty defaults when pool is None — they must
never raise exceptions (DB failures must not crash the server).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

import asyncpg
from loguru import logger


_SUMMARY_SQL = """
WITH call_stats AS (
    SELECT
        COUNT(*)                                                              AS total_calls,
        COALESCE(
            (COUNT(*) FILTER (WHERE NOT callback_requested))::float
                / NULLIF(COUNT(*), 0) * 100,
            0
        )                                                                     AS resolution_rate,
        COALESCE(
            SUM(EXTRACT(EPOCH FROM (call_end_time - call_start_time)) / 60),
            0
        )                                                                     AS total_minutes
    FROM calls
    WHERE call_start_time >= $1
      AND call_start_time <  $2
      AND status = 'completed'
),
cost_stats AS (
    SELECT COALESCE(SUM(mi.cost_estimate), 0) AS total_cost_inr
    FROM model_invocations mi
    JOIN calls c ON mi.call_id = c.call_id
    WHERE c.call_start_time >= $1
      AND c.call_start_time <  $2
      AND c.status = 'completed'
)
SELECT cs.*, cost_stats.total_cost_inr
FROM call_stats cs, cost_stats;
"""

_TIMESERIES_SQL = """
WITH daily_calls AS (
    SELECT
        DATE(call_start_time AT TIME ZONE 'UTC')                              AS day,
        COUNT(*)                                                              AS total_calls,
        COUNT(*) FILTER (WHERE NOT callback_requested)                        AS resolved_calls
    FROM calls
    WHERE call_start_time >= $1
      AND call_start_time <  $2
      AND status = 'completed'
    GROUP BY day
),
daily_cost AS (
    SELECT
        DATE(mi.timestamp AT TIME ZONE 'UTC')                                 AS day,
        SUM(mi.cost_estimate)                                                 AS cost_inr
    FROM model_invocations mi
    JOIN calls c ON mi.call_id = c.call_id
    WHERE c.call_start_time >= $1
      AND c.call_start_time <  $2
      AND c.status = 'completed'
    GROUP BY day
)
SELECT
    dc.day,
    dc.total_calls,
    ROUND(
        (dc.resolved_calls::float / NULLIF(dc.total_calls, 0) * 100)::numeric,
        1
    )                                                                         AS resolution_rate,
    COALESCE(cost.cost_inr, 0)                                               AS cost_inr
FROM daily_calls dc
LEFT JOIN daily_cost cost ON dc.day = cost.day
ORDER BY dc.day;
"""


async def fetch_summary(
    pool: asyncpg.Pool | None,
    from_dt: datetime,
    to_dt: datetime,
) -> dict[str, Any]:
    """Return aggregate KPI metrics for the given period.

    Returns zeroed defaults if pool is unavailable or the query fails.
    """
    defaults: dict[str, Any] = {
        "total_calls": 0,
        "resolution_rate": 0.0,
        "total_minutes": 0.0,
        "total_cost_inr": 0.0,
    }
    if pool is None:
        return defaults
    try:
        row = await pool.fetchrow(_SUMMARY_SQL, from_dt, to_dt)
        if row is None:
            return defaults
        return {
            "total_calls": int(row["total_calls"]),
            "resolution_rate": round(float(row["resolution_rate"]), 1),
            "total_minutes": round(float(row["total_minutes"]), 1),
            "total_cost_inr": round(float(row["total_cost_inr"]), 2),
        }
    except Exception as exc:
        logger.warning("metrics fetch_summary failed: {}", exc)
        return defaults


async def fetch_timeseries(
    pool: asyncpg.Pool | None,
    from_dt: datetime,
    to_dt: datetime,
) -> dict[str, list]:
    """Return per-day timeseries data for the given period.

    Returns empty lists if pool is unavailable or the query fails.
    """
    defaults: dict[str, list] = {
        "dates": [],
        "calls": [],
        "cost_inr": [],
        "resolution_rate": [],
    }
    if pool is None:
        return defaults
    try:
        rows = await pool.fetch(_TIMESERIES_SQL, from_dt, to_dt)
        result: dict[str, list] = {"dates": [], "calls": [], "cost_inr": [], "resolution_rate": []}
        for row in rows:
            result["dates"].append(row["day"].isoformat())
            result["calls"].append(int(row["total_calls"]))
            result["cost_inr"].append(round(float(row["cost_inr"]), 2))
            result["resolution_rate"].append(
                float(row["resolution_rate"]) if row["resolution_rate"] is not None else 0.0
            )
        return result
    except Exception as exc:
        logger.warning("metrics fetch_timeseries failed: {}", exc)
        return defaults


# Whitelisted sort columns — values are safe SQL expressions (no user input reaches the query)
_SORT_COLUMNS: dict[str, str] = {
    "call_start": "c.call_start_time",
    "guest_name": "c.call_id",       # guest slug is embedded in call_id
    "room": "c.room_number",
    "status": "c.status",
}

_CALLS_LIST_SQL_TMPL = """
SELECT
    c.call_id,
    c.call_start_time,
    c.room_number,
    c.primary_intent,
    c.callback_requested,
    c.status,
    EXTRACT(EPOCH FROM (c.call_end_time - c.call_start_time))  AS duration_seconds,
    COALESCE(mi.total_cost, 0)                                  AS cost_inr
FROM calls c
LEFT JOIN (
    SELECT call_id, SUM(cost_estimate) AS total_cost
    FROM model_invocations
    GROUP BY call_id
) mi ON mi.call_id = c.call_id
WHERE c.call_start_time >= $1
  AND c.call_start_time <  $2
ORDER BY {order_col} {order_dir}
LIMIT $3 OFFSET $4;
"""


def _build_calls_list_sql(sort_by: str, sort_dir: str) -> str:
    col = _SORT_COLUMNS.get(sort_by, "c.call_start_time")
    direction = "ASC" if sort_dir.upper() == "ASC" else "DESC"
    return _CALLS_LIST_SQL_TMPL.format(order_col=col, order_dir=direction)

_CALLS_COUNT_SQL = """
SELECT COUNT(*) AS total
FROM calls
WHERE call_start_time >= $1
  AND call_start_time <  $2;
"""

_TRANSCRIPT_SQL = """
SELECT speaker, message_text, sequence_number,
       timestamp AT TIME ZONE 'UTC' AS timestamp
FROM call_messages
WHERE call_id = $1
ORDER BY sequence_number;
"""

_TRANSCRIPT_FALLBACK_SQL = """
SELECT transcript
FROM call_recordings
WHERE call_id = $1;
"""


async def fetch_calls_list(
    pool: asyncpg.Pool | None,
    from_dt: datetime,
    to_dt: datetime,
    limit: int = 50,
    offset: int = 0,
    sort_by: str = "call_start",
    sort_dir: str = "desc",
) -> dict[str, Any]:
    """Return a paginated list of calls for the call log table."""
    defaults: dict[str, Any] = {"total": 0, "calls": []}
    if pool is None:
        return defaults
    try:
        total_row = await pool.fetchrow(_CALLS_COUNT_SQL, from_dt, to_dt)
        total = int(total_row["total"]) if total_row else 0
        sql = _build_calls_list_sql(sort_by, sort_dir)
        rows = await pool.fetch(sql, from_dt, to_dt, limit, offset)
        calls = []
        for idx, row in enumerate(rows, start=offset + 1):
            dur = row["duration_seconds"]
            calls.append({
                "serial": idx,
                "call_id": row["call_id"],
                "call_start_time": row["call_start_time"].isoformat(),
                "room_number": row["room_number"],
                "primary_intent": row["primary_intent"] or "—",
                "callback_requested": bool(row["callback_requested"]),
                "status": row["status"],
                "duration_seconds": round(float(dur)) if dur is not None else None,
                "cost_inr": round(float(row["cost_inr"]), 2),
            })
        return {"total": total, "calls": calls}
    except Exception as exc:
        logger.warning("metrics fetch_calls_list failed: {}", exc)
        return defaults


async def fetch_transcript(
    pool: asyncpg.Pool | None,
    call_id: str,
) -> list[dict[str, Any]]:
    """Return transcript messages for a single call.

    Falls back to call_recordings.transcript JSONB if call_messages is empty.
    Returns an empty list on failure or missing pool.
    """
    if pool is None:
        return []
    try:
        rows = await pool.fetch(_TRANSCRIPT_SQL, call_id)
        if rows:
            return [
                {
                    "speaker": row["speaker"],
                    "text": row["message_text"],
                    "timestamp": row["timestamp"].isoformat() if row["timestamp"] else None,
                }
                for row in rows
            ]
        # Fallback: JSONB transcript stored in call_recordings
        rec = await pool.fetchrow(_TRANSCRIPT_FALLBACK_SQL, call_id)
        if rec and rec["transcript"]:
            import json
            turns = json.loads(rec["transcript"]) if isinstance(rec["transcript"], str) else rec["transcript"]
            return [
                {
                    "speaker": t.get("role", "user"),
                    "text": t.get("content", ""),
                    "timestamp": t.get("timestamp"),
                }
                for t in turns
            ]
        return []
    except Exception as exc:
        logger.warning("metrics fetch_transcript failed (call_id={}): {}", call_id, exc)
        return []
