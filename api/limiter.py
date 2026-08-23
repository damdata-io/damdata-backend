"""
High-Performance In-Memory Sliding-Window Rate Limiter.
"""

import asyncio
import time
from collections import defaultdict, deque


class SlidingWindowRateLimiter:
    """
    Thread-safe and asynchronous in-memory sliding window rate limiter.
    Enforces per-minute quotas without external dependencies (e.g. Redis).
    """

    def __init__(self, window_seconds: float = 60.0):
        self.window_seconds = window_seconds
        # Maps key_id -> deque of request epoch timestamps
        self._history: dict[str, deque[float]] = defaultdict(deque)
        self._lock = asyncio.Lock()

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
        """Resets history for a specific key or all keys (useful in tests)."""
        async with self._lock:
            if key_id:
                self._history.pop(key_id, None)
            else:
                self._history.clear()


# Global singleton instance
rate_limiter = SlidingWindowRateLimiter(window_seconds=60.0)
