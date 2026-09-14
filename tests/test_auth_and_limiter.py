"""
Unit & Integration Tests for API Key Authentication, Tier Quotas, and Sliding-Window Rate Limiting.
"""

import unittest
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import status
from fastapi.testclient import TestClient

from api.limiter import SlidingWindowRateLimiter, rate_limiter
from api.main import app
from api.schemas.auth import PlanTier
from api.security import generate_api_key, hash_api_key


class TestApiKeyAuthenticationAndLimiter(unittest.IsolatedAsyncioTestCase):
    """Test suite for API key generation, tier enforcement, and sliding window rate limiting."""

    def setUp(self):
        self.client = TestClient(app, raise_server_exceptions=False)

    async def asyncSetUp(self):
        await rate_limiter.reset()

    def test_01_key_generation_and_hashing(self):
        """Verifies cryptographic API key generator formats prefix and hashes correctly."""
        raw_key, prefix, key_hash = generate_api_key("dam_live")

        self.assertTrue(raw_key.startswith("dam_live_"))
        self.assertTrue(prefix.startswith("dam_live_"))
        self.assertEqual(len(key_hash), 64)  # SHA-256 hex is 64 chars
        self.assertEqual(hash_api_key(raw_key), key_hash)

        # Empty key hashing returns empty string
        self.assertEqual(hash_api_key(""), "")

    async def test_02_sliding_window_rate_limiter_in_memory(self):
        """Verifies sliding window rate limiter admits up to quota and throttles subsequent requests."""
        limiter = SlidingWindowRateLimiter(window_seconds=60.0)
        key_id = "test-key-123"
        limit = 3

        # Call 1: Allowed, remaining = 2
        allowed, lim, rem, reset_epoch, retry_after = await limiter.check_rate_limit(key_id, limit)
        self.assertTrue(allowed)
        self.assertEqual(rem, 2)
        self.assertEqual(lim, 3)

        # Call 2: Allowed, remaining = 1
        allowed, _, rem, _, _ = await limiter.check_rate_limit(key_id, limit)
        self.assertTrue(allowed)
        self.assertEqual(rem, 1)

        # Call 3: Allowed, remaining = 0
        allowed, _, rem, _, _ = await limiter.check_rate_limit(key_id, limit)
        self.assertTrue(allowed)
        self.assertEqual(rem, 0)

        # Call 4: BLOCKED (Rate limit reached)
        allowed, _, rem, reset_epoch, retry_after = await limiter.check_rate_limit(key_id, limit)
        self.assertFalse(allowed)
        self.assertEqual(rem, 0)
        self.assertGreater(retry_after, 0)
        self.assertGreater(reset_epoch, 0)

    def test_03_missing_api_key_header_returns_401(self):
        """Verifies missing X-API-Key header returns HTTP 401 Unauthorized."""
        response = self.client.get("/api/v1/auth/me")
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        data = response.json()
        self.assertIn("Missing X-API-Key", data["detail"])

    @patch("api.dependencies.get_db_context")
    def test_04_invalid_api_key_returns_401(self, mock_get_db):
        """Verifies invalid X-API-Key returns HTTP 401 Unauthorized."""
        mock_cursor = AsyncMock()
        mock_cursor.fetchone.return_value = None  # Key not found in DB

        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__aenter__.return_value = mock_cursor

        @asynccontextmanager
        async def mock_ctx():
            yield mock_conn

        mock_get_db.side_effect = mock_ctx

        response = self.client.get(
            "/api/v1/auth/me",
            headers={"X-API-Key": "dam_live_invalidkey123456789"},
        )
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertIn("Invalid API key", response.json()["detail"])

    @patch("api.dependencies.get_db_context")
    def test_05_revoked_api_key_returns_401(self, mock_get_db):
        """Verifies deactivated/revoked API key returns HTTP 401 Unauthorized."""
        key_id = uuid.uuid4()
        now = datetime.now(UTC)
        mock_row = (
            key_id,
            "Revoked Key",
            "dam_live_test",
            "hash123",
            "PRO",
            120,
            10000,
            False,
            None,
            None,
            now,
        )

        mock_cursor = AsyncMock()
        mock_cursor.fetchone.return_value = mock_row
        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__aenter__.return_value = mock_cursor

        @asynccontextmanager
        async def mock_ctx():
            yield mock_conn

        mock_get_db.side_effect = mock_ctx

        response = self.client.get(
            "/api/v1/auth/me",
            headers={"X-API-Key": "dam_live_revoked12345"},
        )
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertIn("revoked or deactivated", response.json()["detail"])

    @patch("api.dependencies.get_db_context")
    def test_06_expired_api_key_returns_401(self, mock_get_db):
        """Verifies expired API key returns HTTP 401 Unauthorized."""
        key_id = uuid.uuid4()
        now = datetime.now(UTC)
        expired_date = now - timedelta(days=2)
        mock_row = (
            key_id,
            "Expired Trial",
            "dam_live_test",
            "hash123",
            "TRIAL",
            10,
            50,
            True,
            expired_date,
            None,
            now,
        )

        mock_cursor = AsyncMock()
        mock_cursor.fetchone.return_value = mock_row
        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__aenter__.return_value = mock_cursor

        @asynccontextmanager
        async def mock_ctx():
            yield mock_conn

        mock_get_db.side_effect = mock_ctx

        response = self.client.get(
            "/api/v1/auth/me",
            headers={"X-API-Key": "dam_live_expired12345"},
        )
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertIn("expired", response.json()["detail"])

    @patch("api.dependencies.get_db_context")
    def test_07_basic_tier_blocked_from_api_with_403(self, mock_get_db):
        """Verifies BASIC tier key is blocked with HTTP 403 Forbidden with upgrade prompt."""
        key_id = uuid.uuid4()
        now = datetime.now(UTC)
        mock_row = (
            key_id,
            "Basic User",
            "dam_live_basic",
            "hash123",
            "BASIC",
            0,
            500,
            True,
            None,
            None,
            now,
        )

        mock_cursor = AsyncMock()
        mock_cursor.fetchone.return_value = mock_row
        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__aenter__.return_value = mock_cursor

        @asynccontextmanager
        async def mock_ctx():
            yield mock_conn

        mock_get_db.side_effect = mock_ctx

        response = self.client.get(
            "/api/v1/auth/me",
            headers={"X-API-Key": "dam_live_basic12345"},
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertIn("API access is disabled for the BASIC tier", response.json()["detail"])
        self.assertIn("upgrade", response.json()["detail"].lower())

    @patch("api.dependencies.get_db_context")
    def test_08_pro_key_authenticated_with_rate_limit_headers(self, mock_get_db):
        """Verifies valid PRO key returns 200 OK and sets X-RateLimit headers."""
        key_id = uuid.uuid4()
        now = datetime.now(UTC)
        mock_row = (
            key_id,
            "Pro Client Warsaw",
            "dam_live_pro1234",
            "hash123",
            "PRO",
            120,
            10000,
            True,
            None,
            None,
            now,
        )

        mock_cursor = AsyncMock()
        mock_cursor.fetchone.return_value = mock_row
        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__aenter__.return_value = mock_cursor
        mock_conn.commit = AsyncMock()

        @asynccontextmanager
        async def mock_ctx():
            yield mock_conn

        mock_get_db.side_effect = mock_ctx

        response = self.client.get(
            "/api/v1/auth/me",
            headers={"X-API-Key": "dam_live_prosecretkey123456789"},
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertEqual(data["name"], "Pro Client Warsaw")
        self.assertEqual(data["tier"], PlanTier.PRO.value)
        self.assertEqual(data["rate_limit_per_minute"], 120)

        # Check Rate Limit Headers
        self.assertEqual(response.headers.get("X-RateLimit-Limit"), "120")
        self.assertEqual(response.headers.get("X-RateLimit-Remaining"), "119")
        self.assertIsNotNone(response.headers.get("X-RateLimit-Reset"))

    @patch("api.dependencies.get_db_context")
    def test_09_rate_limit_exceeded_returns_429(self, mock_get_db):
        """Verifies exceeding rate limit returns HTTP 429 Too Many Requests with Retry-After header."""
        key_id = uuid.uuid4()
        now = datetime.now(UTC)
        mock_row = (
            key_id,
            "Low Quota Client",
            "dam_live_low",
            "hash123",
            "TRIAL",
            2,
            50,
            True,
            None,
            None,
            now,
        )

        mock_cursor = AsyncMock()
        mock_cursor.fetchone.return_value = mock_row
        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__aenter__.return_value = mock_cursor
        mock_conn.commit = AsyncMock()

        @asynccontextmanager
        async def mock_ctx():
            yield mock_conn

        mock_get_db.side_effect = mock_ctx

        # Request 1: OK
        res1 = self.client.get("/api/v1/auth/me", headers={"X-API-Key": "dam_live_key"})
        self.assertEqual(res1.status_code, status.HTTP_200_OK)

        # Request 2: OK
        res2 = self.client.get("/api/v1/auth/me", headers={"X-API-Key": "dam_live_key"})
        self.assertEqual(res2.status_code, status.HTTP_200_OK)

        # Request 3: 429 Too Many Requests
        res3 = self.client.get("/api/v1/auth/me", headers={"X-API-Key": "dam_live_key"})
        self.assertEqual(res3.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
        self.assertIn("Retry-After", res3.headers)
        self.assertEqual(res3.headers.get("X-RateLimit-Remaining"), "0")
        self.assertIn("Rate limit exceeded", res3.json()["detail"])

    async def test_10_sliding_window_rate_limiter_redis_backend(self):
        """Verifies distributed Redis rate limiting backend executes Lua script and formats response correctly."""
        limiter = SlidingWindowRateLimiter(window_seconds=60.0)

        mock_redis = AsyncMock()
        mock_script = AsyncMock()
        mock_redis.register_script = MagicMock(return_value=mock_script)

        await limiter.init_redis(mock_redis)
        self.assertTrue(limiter.is_redis_active)

        # Call 1: Allowed by Redis Lua script
        mock_script.return_value = [1, 10, 9, 1726050060, 0]
        allowed, limit, rem, reset_epoch, retry_after = await limiter.check_rate_limit("test-key", 10)
        self.assertTrue(allowed)
        self.assertEqual(limit, 10)
        self.assertEqual(rem, 9)
        self.assertEqual(reset_epoch, 1726050060)
        self.assertEqual(retry_after, 0)

        # Call 2: Blocked by Redis Lua script (limit reached)
        mock_script.return_value = [0, 10, 0, 1726050060, 42]
        allowed, limit, rem, reset_epoch, retry_after = await limiter.check_rate_limit("test-key", 10)
        self.assertFalse(allowed)
        self.assertEqual(limit, 10)
        self.assertEqual(rem, 0)
        self.assertEqual(reset_epoch, 1726050060)
        self.assertEqual(retry_after, 42)

        await limiter.close_redis()
        self.assertFalse(limiter.is_redis_active)

    async def test_11_sliding_window_redis_failure_fallback_to_memory(self):
        """Verifies that Redis exceptions trigger seamless fallback to in-memory limiting without raising errors."""
        import redis.exceptions

        limiter = SlidingWindowRateLimiter(window_seconds=60.0)
        mock_redis = AsyncMock()
        mock_script = AsyncMock()
        mock_script.side_effect = redis.exceptions.ConnectionError("Redis connection lost")
        mock_redis.register_script = MagicMock(return_value=mock_script)

        await limiter.init_redis(mock_redis)
        self.assertTrue(limiter.is_redis_active)

        # check_rate_limit catches Redis error, logs warning, and falls back to memory
        allowed, limit, rem, reset_epoch, retry_after = await limiter.check_rate_limit("fallback-key", 5)
        self.assertTrue(allowed)
        self.assertEqual(limit, 5)
        self.assertEqual(rem, 4)
        self.assertEqual(retry_after, 0)

        await limiter.close_redis()

    async def test_12_sliding_window_reset_clears_memory_and_redis(self):
        """Verifies reset() purges keys from both in-memory deque and Redis."""
        limiter = SlidingWindowRateLimiter(window_seconds=60.0)

        # Populate in-memory
        await limiter.check_rate_limit("key1", 5)
        self.assertIn("key1", limiter._history)

        mock_redis = AsyncMock()
        mock_redis.register_script = MagicMock(return_value=AsyncMock())
        mock_redis.keys = AsyncMock(return_value=["rate_limit:key1"])
        mock_redis.delete = AsyncMock()

        await limiter.init_redis(mock_redis)

        # Reset single key
        await limiter.reset("key1")
        self.assertNotIn("key1", limiter._history)
        mock_redis.delete.assert_awaited_with("rate_limit:key1")

        # Reset all keys
        mock_redis.delete.reset_mock()
        await limiter.reset()
        mock_redis.delete.assert_awaited_with("rate_limit:key1")

        await limiter.close_redis()

    @patch("api.dependencies.get_db_context")
    async def test_13_verify_api_key_throttles_last_used_at(self, mock_get_db_context):
        """Verifies verify_api_key skips DB update if last_used_at was within 5 minutes."""
        from fastapi import Response

        from api.dependencies import verify_api_key

        key_id = uuid.uuid4()
        now = datetime.now(UTC)

        mock_db = MagicMock()
        mock_db.commit = AsyncMock()
        mock_cursor = AsyncMock()
        mock_db.cursor.return_value.__aenter__.return_value = mock_cursor

        @asynccontextmanager
        async def fake_db_context():
            yield mock_db

        mock_get_db_context.side_effect = fake_db_context

        # Case 1: last_used_at is 10 seconds ago -> Should NOT update DB
        recent_used = now - timedelta(seconds=10)
        mock_cursor.fetchone.return_value = (
            key_id,
            "Key 1",
            "dam_live_1",
            "hash1",
            "PRO",
            120,
            10000,
            True,
            None,
            recent_used,
            now,
            None,
        )

        req1 = MagicMock()
        resp1 = Response()
        res1 = await verify_api_key(request=req1, response=resp1, raw_key="dam_live_12345", credentials=None)
        self.assertEqual(res1.id, key_id)
        # get_db_context should only have been called ONCE (to fetch the key record, not to update last_used_at)
        self.assertEqual(mock_get_db_context.call_count, 1)

        # Case 2: last_used_at is None (first use) -> Should update DB
        mock_get_db_context.reset_mock()
        mock_cursor.fetchone.return_value = (
            key_id,
            "Key 1",
            "dam_live_1",
            "hash1",
            "PRO",
            120,
            10000,
            True,
            None,
            None,
            now,
            None,
        )

        req2 = MagicMock()
        resp2 = Response()
        res2 = await verify_api_key(request=req2, response=resp2, raw_key="dam_live_12345", credentials=None)
        self.assertEqual(res2.id, key_id)
        # get_db_context called twice: 1 for fetch, 1 for update
        self.assertEqual(mock_get_db_context.call_count, 2)


if __name__ == "__main__":
    unittest.main()
