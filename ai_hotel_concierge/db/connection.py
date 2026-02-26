"""asyncpg connection pool management for PostgreSQL 16.

DB failures must never crash a live call (invariant #9). All errors are logged
as warnings and the pool functions return None on failure.
"""

from __future__ import annotations

import asyncio
import os

import asyncpg
from loguru import logger

_pool: asyncpg.Pool | None = None
_pool_lock: asyncio.Lock | None = None


def _get_pool_lock() -> asyncio.Lock:
    """Return (and lazily create) the module-level pool lock.

    A module-level ``asyncio.Lock()`` cannot be created at import time because
    there may be no running event loop yet (Python 3.10 raises RuntimeError).
    """
    global _pool_lock
    if _pool_lock is None:
        _pool_lock = asyncio.Lock()
    return _pool_lock


def _build_dsn() -> str:
    """Build a PostgreSQL DSN from environment variables.

    Uses DATABASE_URL if set, otherwise constructs from individual POSTGRES_*
    variables.
    """
    explicit = os.getenv("DATABASE_URL")
    if explicit:
        return explicit

    host = os.getenv("POSTGRES_HOST", "localhost")
    port = os.getenv("POSTGRES_PORT", "5432")
    db = os.getenv("POSTGRES_DB", "hotel_concierge")
    user = os.getenv("POSTGRES_USER", "hotel_concierge_user")
    password = os.getenv("POSTGRES_PASSWORD", "")
    return f"postgresql://{user}:{password}@{host}:{port}/{db}"


async def get_pool() -> asyncpg.Pool | None:
    """Return the singleton asyncpg pool, creating it on first call.

    Uses double-checked locking so concurrent calls don't create duplicate
    pools.  Returns None (and logs a warning) if the pool cannot be created.
    """
    global _pool
    # Fast path — no lock needed when pool already exists.
    if _pool is not None:
        return _pool

    async with _get_pool_lock():
        # Re-check after acquiring the lock (another coroutine may have won).
        if _pool is not None:
            return _pool

        dsn = _build_dsn()
        try:
            _pool = await asyncpg.create_pool(dsn=dsn, min_size=1, max_size=5)
            logger.info("Database connection pool created successfully")
            return _pool
        except Exception as exc:
            logger.warning("Failed to create database pool (DB writes will be skipped): {}", exc)
            _pool = None
            return None


async def close_pool() -> None:
    """Close the connection pool if it is open."""
    global _pool
    if _pool is not None:
        try:
            await _pool.close()
            logger.info("Database connection pool closed")
        except Exception as exc:
            logger.warning("Error closing database pool: {}", exc)
        finally:
            _pool = None
