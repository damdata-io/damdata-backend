"""
High-Performance Hybrid Sliding-Window Rate Limiter.
Supports both In-Memory (collections.deque) and Distributed Redis (Lua Script) engines.
"""

import asyncio
import logging
import time
import uuid
from collections import defaultdict, deque
from typing import Any

import redis.asyncio as aioredis

logger = logging.getLogger("damdata.limiter")

LUA_SLIDING_WINDOW = """
local key = KEYS[1]
local now = tonumber(ARGV[1])
local window = tonumber(ARGV[2])
local limit = tonumber(ARGV[3])
local member = ARGV[4]

-- 1. Prune expired entries outside the sliding window
local clear_before = now - window
redis.call('ZREMRANGEBYSCORE', key, '-inf', clear_before)

-- 2. Check current count in window
local current_count = redis.call('ZCARD', key)

if current_count < limit then
    -- Quota allowed
    redis.call('ZADD', key, now, member)
    redis.call('EXPIRE', key, math.ceil(window + 1))

    local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
    local oldest_time = now
    if oldest and #oldest >= 2 then
        oldest_time = tonumber(oldest[2])
    end
    local reset_epoch = math.floor(oldest_time + window)
    local remaining = math.max(0, limit - (current_count + 1))
    return {1, limit, remaining, reset_epoch, 0}
else
    -- Quota exceeded
    redis.call('EXPIRE', key, math.ceil(window + 1))

    local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
    local oldest_time = now
    if oldest and #oldest >= 2 then
        oldest_time = tonumber(oldest[2])
    end
    local reset_epoch = math.floor(oldest_time + window)
    local retry_after = math.max(1, reset_epoch - math.floor(now))
    return {0, limit, 0, reset_epoch, retry_after}
end
"""


class SlidingWindowRateLimiter:
    """
    Hybrid sliding window rate limiter.
    - If Redis is configured and available, enforces distributed sliding-window quotas
      via atomic Redis Lua script across multi-worker / cluster environments.
    - If Redis is unconfigured or encounters connection errors, seamlessly falls back
      to in-memory (collections.deque) rate limiting with zero downtime.
    """

    def __init__(self, window_seconds: float = 60.0):
        self.window_seconds = window_seconds
        # In-memory storage: Maps key_id -> deque of request epoch timestamps
        self._history: dict[str, deque[float]] = defaultdict(deque)
        self._lock = asyncio.Lock()

        # Redis distributed backend
        self._redis: aioredis.Redis | None = None
        self._lua_script: Any = None

    async def init_redis(self, redis_target: str | Any | None) -> bool:
        """
        Initializes the Redis backend for distributed rate limiting.
        Accepts a Redis connection URL (str) or an existing aioredis.Redis instance.
        Returns True if connected successfully, False otherwise.
        """
        if not redis_target:
            self._redis = None
            self._lua_script = None
            return False

        try:
            if isinstance(redis_target, str):
                client = aioredis.from_url(
                    redis_target,
                    encoding="utf-8",
                    decode_responses=True,
                    socket_timeout=1.0,
                    socket_connect_timeout=1.0,
                )
                await client.ping()
                self._redis = client
            else:
                self._redis = redis_target

            self._lua_script = self._redis.register_script(LUA_SLIDING_WINDOW)
            logger.info("✅ [RateLimiter] Distributed Redis rate limiter initialized.")
            return True
        except Exception as e:
            logger.warning(
                "⚠️ [RateLimiter] Failed to initialize Redis (%s). Falling back to in-memory mode.",
                e,
            )
            self._redis = None
            self._lua_script = None
            return False

    async def close_redis(self) -> None:
        """Gracefully closes Redis connection pool on shutdown."""
        if self._redis is not None:
            try:
                if hasattr(self._redis, "aclose"):
                    await self._redis.aclose()
                elif hasattr(self._redis, "close"):
                    await self._redis.close()
            except Exception as e:
                logger.debug("Error while closing Redis connection: %s", e)
            finally:
                self._redis = None
                self._lua_script = None

    @property
    def is_redis_active(self) -> bool:
        """Returns True if Redis distributed rate limiting is currently active."""
        return self._redis is not None and self._lua_script is not None

    async def check_rate_limit(
        self,
        key_id: str,
        limit_per_minute: int,
    ) -> tuple[bool, int, int, int, int]:
        """
        Evaluates whether a request should be allowed under sliding window quota.

        Returns:
            tuple[bool, int, int, int, int]:
            - is_allowed (bool): True if under limit, False if rate limited.
            - limit (int): Max allowed requests per minute.
            - remaining (int): Number of remaining calls in the current window.
            - reset_epoch (int): Unix epoch timestamp when oldest slot expires.
            - retry_after (int): Number of seconds to wait before retrying.
        """
        if self.is_redis_active:
            try:
                return await self._check_rate_limit_redis(key_id, limit_per_minute)
            except Exception as e:
                logger.warning(
                    "⚠️ [RateLimiter] Redis error during rate limit check (%s). Falling back to in-memory.",
                    e,
                )
                return await self._check_rate_limit_memory(key_id, limit_per_minute)

        return await self._check_rate_limit_memory(key_id, limit_per_minute)

    async def _check_rate_limit_redis(
        self,
        key_id: str,
        limit_per_minute: int,
    ) -> tuple[bool, int, int, int, int]:
        """Executes atomic Lua script on Redis sorted set."""
        now = time.time()
        redis_key = f"rate_limit:{key_id}"
        member = f"{now}:{uuid.uuid4().hex[:8]}"

        res = await self._lua_script(
            keys=[redis_key],
            args=[str(now), str(self.window_seconds), str(limit_per_minute), member],
            client=self._redis,
        )

        is_allowed = bool(res[0])
        limit = int(res[1])
        remaining = int(res[2])
        reset_epoch = int(res[3])
        retry_after = int(res[4])

        return is_allowed, limit, remaining, reset_epoch, retry_after

    async def _check_rate_limit_memory(
        self,
        key_id: str,
        limit_per_minute: int,
    ) -> tuple[bool, int, int, int, int]:
        """In-memory sliding window rate limiter fallback using collections.deque."""
        now = time.time()
        window_start = now - self.window_seconds

        async with self._lock:
            timestamps = self._history[key_id]

            # 1. Prune expired entries outside the current 60s sliding window
            while timestamps and timestamps[0] <= window_start:
                timestamps.popleft()

            # 2. Check if quota exceeded
            current_count = len(timestamps)

            if current_count >= limit_per_minute:
                # Earliest timestamp dictates when the next token becomes available
                oldest_timestamp = timestamps[0]
                reset_epoch = int(oldest_timestamp + self.window_seconds)
                retry_after = max(1, reset_epoch - int(now))
                return False, limit_per_minute, 0, reset_epoch, retry_after

            # 3. Quota allowed: Record request timestamp
            timestamps.append(now)
            remaining = max(0, limit_per_minute - (current_count + 1))
            reset_epoch = int(timestamps[0] + self.window_seconds) if timestamps else int(now + self.window_seconds)
            retry_after = 0

            return True, limit_per_minute, remaining, reset_epoch, retry_after

    async def reset(self, key_id: str | None = None):
        """Resets history for a specific key or all keys (useful in tests and administration)."""
        async with self._lock:
            if key_id:
                self._history.pop(key_id, None)
            else:
                self._history.clear()

        if self._redis is not None:
            try:
                if key_id:
                    await self._redis.delete(f"rate_limit:{key_id}")
                else:
                    keys_to_delete = []
                    if hasattr(self._redis, "scan_iter"):
                        try:
                            async for key in self._redis.scan_iter("rate_limit:*"):
                                keys_to_delete.append(key)
                        except TypeError:
                            if hasattr(self._redis, "keys"):
                                keys_to_delete = await self._redis.keys("rate_limit:*")
                    elif hasattr(self._redis, "keys"):
                        keys_to_delete = await self._redis.keys("rate_limit:*")

                    if keys_to_delete:
                        await self._redis.delete(*keys_to_delete)
            except Exception as e:
                logger.warning("⚠️ [RateLimiter] Failed to clear Redis keys during reset: %s", e)


# Global singleton instance
rate_limiter = SlidingWindowRateLimiter(window_seconds=60.0)
