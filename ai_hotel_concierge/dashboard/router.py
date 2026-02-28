"""FastAPI router for the metrics dashboard.

Routes:
  GET /dashboard                  — serves the dashboard HTML page
  GET /calls-log                  — serves the call log table page
  GET /transcript/{call_id}       — serves the transcript viewer page
  GET /api/metrics/summary        — KPI aggregate for a date range
  GET /api/metrics/timeseries     — per-day breakdown for a date range
  GET /api/calls/list             — paginated call list for the log table
  GET /api/transcript/{call_id}   — transcript messages for a single call
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Query
from fastapi.responses import FileResponse, JSONResponse
from loguru import logger

from ai_hotel_concierge.db.connection import get_pool
from ai_hotel_concierge.dashboard.metrics_queries import (
    fetch_summary,
    fetch_timeseries,
    fetch_calls_list,
    fetch_transcript,
)

router = APIRouter()

_STATIC = Path(__file__).parent / "static"


def _parse_range(
    from_str: Optional[str],
    to_str: Optional[str],
    default_days: int = 30,
) -> tuple[datetime, datetime]:
    """Parse from/to ISO date strings into UTC datetimes.

    Defaults to the last *default_days* days when params are absent or invalid.
    """
    today = date.today()
    default_from = today - timedelta(days=default_days)
    default_to = today + timedelta(days=1)  # exclusive upper bound (midnight tonight)

    def _parse(s: Optional[str], fallback: date) -> datetime:
        if s:
            try:
                return datetime.combine(date.fromisoformat(s), datetime.min.time()).replace(
                    tzinfo=timezone.utc
                )
            except (ValueError, TypeError):
                logger.warning("dashboard: invalid date param '{}', using default", s)
        return datetime.combine(fallback, datetime.min.time()).replace(tzinfo=timezone.utc)

    from_dt = _parse(from_str, default_from)
    to_day = date.fromisoformat(to_str) + timedelta(days=1) if to_str else default_to
    to_dt = datetime.combine(to_day, datetime.min.time()).replace(tzinfo=timezone.utc)

    return from_dt, to_dt


def _extract_guest_name(call_id: str) -> str:
    """Best-effort extraction of guest name from call_id.

    call_id format: daily-hotel-{DDMMYY}-{guest_slug...}-{room_slug}-{4hex_suffix}
    parts[3:-2] gives the guest slug segments (handles multi-word names like "mary-anne").
    """
    parts = call_id.split("-")
    # Minimum valid: daily / hotel / DDMMYY / guest / room / xxxx = 6 parts
    if len(parts) < 6 or parts[0] != "daily" or parts[1] != "hotel":
        return "—"
    guest_parts = parts[3:-2]
    if not guest_parts:
        return "—"
    return " ".join(p.title() for p in guest_parts)


# ---------------------------------------------------------------------------
# Page routes — serve HTML files
# ---------------------------------------------------------------------------

@router.get("/dashboard", include_in_schema=False)
async def dashboard_page():
    return FileResponse(_STATIC / "dashboard.html", media_type="text/html")


@router.get("/calls-log", include_in_schema=False)
async def calls_log_page():
    return FileResponse(_STATIC / "calls-log.html", media_type="text/html")


@router.get("/transcript/{call_id:path}", include_in_schema=False)
async def transcript_page(call_id: str):
    return FileResponse(_STATIC / "transcript.html", media_type="text/html")


@router.get("/start-session", include_in_schema=False)
async def start_session_page():
    return FileResponse(_STATIC / "start-session.html", media_type="text/html")


# ---------------------------------------------------------------------------
# GET /api/metrics/summary
# ---------------------------------------------------------------------------

@router.get("/api/metrics/summary")
async def metrics_summary(
    from_date: Optional[str] = Query(None, alias="from"),
    to_date: Optional[str] = Query(None, alias="to"),
):
    """Return aggregate KPI metrics for the given date range."""
    from_dt, to_dt = _parse_range(from_date, to_date)
    pool = await get_pool()
    data = await fetch_summary(pool, from_dt, to_dt)
    data["period"] = {
        "from": from_dt.date().isoformat(),
        "to": (to_dt.date() - timedelta(days=1)).isoformat(),
    }
    return JSONResponse(data)


# ---------------------------------------------------------------------------
# GET /api/metrics/timeseries
# ---------------------------------------------------------------------------

@router.get("/api/metrics/timeseries")
async def metrics_timeseries(
    from_date: Optional[str] = Query(None, alias="from"),
    to_date: Optional[str] = Query(None, alias="to"),
):
    """Return per-day breakdown for charts."""
    from_dt, to_dt = _parse_range(from_date, to_date)
    pool = await get_pool()
    data = await fetch_timeseries(pool, from_dt, to_dt)
    return JSONResponse(data)


# ---------------------------------------------------------------------------
# GET /api/calls/list
# ---------------------------------------------------------------------------

@router.get("/api/calls/list")
async def calls_list(
    from_date: Optional[str] = Query(None, alias="from"),
    to_date: Optional[str] = Query(None, alias="to"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    sort_by: str = Query("call_start"),
    sort_dir: str = Query("desc"),
):
    """Return a paginated list of calls for the call log table."""
    from_dt, to_dt = _parse_range(from_date, to_date)
    pool = await get_pool()
    data = await fetch_calls_list(
        pool, from_dt, to_dt, limit=limit, offset=offset, sort_by=sort_by, sort_dir=sort_dir
    )
    # Enrich each call with a parsed guest name
    for call in data["calls"]:
        call["guest_name"] = _extract_guest_name(call["call_id"])
    return JSONResponse(data)


# ---------------------------------------------------------------------------
# GET /api/transcript/{call_id}
# ---------------------------------------------------------------------------

@router.get("/api/transcript/{call_id:path}")
async def transcript_data(call_id: str):
    """Return transcript messages for a single call."""
    pool = await get_pool()
    messages = await fetch_transcript(pool, call_id)
    return JSONResponse({"call_id": call_id, "messages": messages})
