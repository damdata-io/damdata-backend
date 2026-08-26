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
    if _db_pool is None or getattr(_db_pool, "closed", False):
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
        if not getattr(_db_pool, "closed", False):
            await _db_pool.close()
        _db_pool = None
        print("🔌 [Database] Async connection pool closed gracefully.")


def get_pool() -> AsyncConnectionPool:
    """Returns active pool or raises RuntimeError if not initialized."""
    if _db_pool is None or getattr(_db_pool, "closed", False):
        raise RuntimeError("Database connection pool is not initialized!")
    return _db_pool


@asynccontextmanager
async def get_db_context() -> AsyncGenerator[AsyncConnection, None]:
    """Context manager for acquiring a database connection from the pool."""
    global _db_pool
    if _db_pool is None or getattr(_db_pool, "closed", False):
        await init_db_pool()
    async with _db_pool.connection() as conn:
        yield conn


async def get_db() -> AsyncGenerator[AsyncConnection, None]:
    """FastAPI dependency for injecting an async database connection."""
    global _db_pool
    if _db_pool is None or getattr(_db_pool, "closed", False):
        await init_db_pool()
    async with _db_pool.connection() as conn:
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


async def apply_migrations() -> None:
    """
    Applies non-destructive schema migrations on startup (idempotent ALTER TABLE / CREATE TABLE IF NOT EXISTS).
    Ensures newly added columns and tables are created without needing manual SQL scripts.
    """
    global _db_pool
    if _db_pool is None or getattr(_db_pool, "closed", False):
        await init_db_pool()

    try:
        async with _db_pool.connection() as conn, conn.cursor() as cur:
            # 1. users table columns
            await cur.execute(
                """
                ALTER TABLE users ADD COLUMN IF NOT EXISTS is_admin BOOLEAN NOT NULL DEFAULT FALSE;
                ALTER TABLE users ADD COLUMN IF NOT EXISTS marketing_opt_in BOOLEAN NOT NULL DEFAULT TRUE;
                ALTER TABLE users ADD COLUMN IF NOT EXISTS unsubscribed_at TIMESTAMP WITH TIME ZONE;
                ALTER TABLE users ADD COLUMN IF NOT EXISTS trial_warning_sent_at TIMESTAMP WITH TIME ZONE;
                ALTER TABLE users ADD COLUMN IF NOT EXISTS trial_expired_sent_at TIMESTAMP WITH TIME ZONE;
                """
            )
            # 2. newsletter_subscribers table
            await cur.execute(
                """
                CREATE TABLE IF NOT EXISTS newsletter_subscribers (
                    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
                    email VARCHAR(255) NOT NULL UNIQUE,
                    source VARCHAR(50) NOT NULL DEFAULT 'LANDING_PAGE',
                    is_active BOOLEAN NOT NULL DEFAULT TRUE,
                    unsubscribed_at TIMESTAMP WITH TIME ZONE,
                    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
                );
                CREATE INDEX IF NOT EXISTS idx_newsletter_email ON newsletter_subscribers(email);
                CREATE INDEX IF NOT EXISTS idx_newsletter_active ON newsletter_subscribers(is_active) WHERE is_active = TRUE;
                """
            )
            # 3. support_tickets table
            await cur.execute(
                """
                CREATE TABLE IF NOT EXISTS support_tickets (
                    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
                    ticket_number SERIAL UNIQUE,
                    user_id UUID REFERENCES users(id) ON DELETE SET NULL,
                    email VARCHAR(255) NOT NULL,
                    full_name VARCHAR(255),
                    subject VARCHAR(255) NOT NULL,
                    message TEXT NOT NULL,
                    status VARCHAR(50) NOT NULL DEFAULT 'NEW',
                    priority VARCHAR(50) NOT NULL DEFAULT 'NORMAL',
                    source VARCHAR(50) NOT NULL DEFAULT 'AI_CHAT',
                    assigned_to VARCHAR(255),
                    ai_summary TEXT,
                    ai_suggested_reply TEXT,
                    staff_reply TEXT,
                    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
                    resolved_at TIMESTAMP WITH TIME ZONE
                );
                CREATE INDEX IF NOT EXISTS idx_support_tickets_status ON support_tickets(status);
                CREATE INDEX IF NOT EXISTS idx_support_tickets_email ON support_tickets(email);
                CREATE INDEX IF NOT EXISTS idx_support_tickets_user ON support_tickets(user_id);
                CREATE INDEX IF NOT EXISTS idx_support_tickets_created ON support_tickets(created_at DESC);
                """
            )
            await conn.commit()
            print("✅ [Database] Idempotent schema migrations verified and applied successfully.")
    except Exception as e:
        print(f"⚠️ [Database] Schema migration warning: {e}")
