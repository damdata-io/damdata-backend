"""
Asynchronous PostgreSQL Connection Pool Manager using psycopg-pool.
"""

import time
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from psycopg import AsyncConnection
from psycopg_pool import AsyncConnectionPool

from api.config import get_settings

# Global async connection pool instance
_db_pool: AsyncConnectionPool | None = None


async def init_db_pool() -> AsyncConnectionPool:
    """Initializes the global asynchronous connection pool."""
    global _db_pool
    if _db_pool is None:
        settings = get_settings()
        _db_pool = AsyncConnectionPool(
            conninfo=settings.database_conn_str,
            min_size=settings.DB_MIN_CONNECTIONS,
            max_size=settings.DB_MAX_CONNECTIONS,
            timeout=settings.DB_TIMEOUT,
            open=False,
        )
        await _db_pool.open(wait=True)
        print(
            f"🔌 [Database] Async connection pool opened (Min: {settings.DB_MIN_CONNECTIONS}, Max: {settings.DB_MAX_CONNECTIONS})"
        )
    return _db_pool


async def close_db_pool():
    """Closes the global asynchronous connection pool gracefully."""
    global _db_pool
    if _db_pool is not None:
        await _db_pool.close()
        _db_pool = None
        print("🔌 [Database] Async connection pool closed gracefully.")


def get_pool() -> AsyncConnectionPool:
    """Returns active pool or raises RuntimeError if not initialized."""
    if _db_pool is None:
        raise RuntimeError("Database connection pool is not initialized!")
    return _db_pool


@asynccontextmanager
async def get_db_context() -> AsyncGenerator[AsyncConnection, None]:
    """Context manager for acquiring a database connection from the pool."""
    pool = get_pool()
    async with pool.connection() as conn:
        yield conn


async def get_db() -> AsyncGenerator[AsyncConnection, None]:
    """FastAPI dependency for injecting an async database connection."""
    pool = get_pool()
    async with pool.connection() as conn:
        yield conn


async def check_db_health() -> tuple[bool, float, str | None]:
    """
    Performs a lightweight healthcheck query to verify database connectivity.
    Returns: (is_healthy, latency_ms, error_message)
    """
    if _db_pool is None:
        return False, 0.0, "Database connection pool is not initialized"

    start_time = time.perf_counter()
    try:
        async with _db_pool.connection() as conn, conn.cursor() as cur:
            await cur.execute("SELECT 1;")
            await cur.fetchone()
        latency_ms = round((time.perf_counter() - start_time) * 1000, 2)
        return True, latency_ms, None
    except Exception as e:
        latency_ms = round((time.perf_counter() - start_time) * 1000, 2)
        return False, latency_ms, str(e)
