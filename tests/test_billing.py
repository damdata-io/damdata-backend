"""
Unit and Integration Tests for Stripe Subscriptions, Dynamic Checkouts, Customer Portal, and Webhooks.
"""

import json
import unittest
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

from fastapi import status
from fastapi.testclient import TestClient

from api.database import get_db
from api.dependencies import get_current_user
from api.main import app
from api.schemas.auth import PlanTier, UserProfileResponse


class TestStripeBilling(unittest.TestCase):
    """Test suite for Stripe billing routes and webhooks."""

    def setUp(self):
        self.client = TestClient(app)
        self.user_id = str(uuid4())
        self.mock_user = UserProfileResponse(
            id=self.user_id,
            email="developer@example.com",
            full_name="Jan Tester",
            company_name="Tester Software Sp. z o.o.",
            tier=PlanTier.TRIAL,
            trial_ends_at=datetime.now(UTC),
            exports_count=5,
            created_at=datetime.now(UTC),
        )
        app.dependency_overrides[get_current_user] = lambda: self.mock_user

    def tearDown(self):
        app.dependency_overrides.clear()

    def test_01_create_checkout_session(self):
        """Verifies creating checkout session returns hosted Stripe checkout URL."""
        mock_cursor = AsyncMock()
        mock_cursor.fetchone.return_value = (None,)  # no existing stripe_customer_id
        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__aenter__.return_value = mock_cursor

        async def override_db():
            yield mock_conn

        app.dependency_overrides[get_db] = override_db

        response = self.client.post(
            "/api/v1/billing/checkout",
            json={"plan": "PRO", "interval": "monthly"},
            headers={"Authorization": "Bearer mock_jwt_token"},
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertIn("checkout_url", data)
        self.assertTrue(len(data["checkout_url"]) > 10)

    def test_02_get_billing_status(self):
        """Verifies retrieving current user subscription status and rate limits."""
        mock_cursor = AsyncMock()
        mock_cursor.fetchone.return_value = ("TRIAL", datetime.now(UTC), "cus_123", "sub_123")

        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__aenter__.return_value = mock_cursor

        async def override_db():
            yield mock_conn

        app.dependency_overrides[get_db] = override_db

        response = self.client.get(
            "/api/v1/billing/status",
            headers={"Authorization": "Bearer mock_jwt_token"},
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertEqual(data["tier"], "TRIAL")
        self.assertTrue(data["is_trial_active"])
        self.assertEqual(data["rate_limit_per_minute"], 10)

    def test_03_simulate_upgrade_sandbox(self):
        """Verifies simulate upgrade endpoint updates user tier and API keys."""
        mock_cursor = AsyncMock()
        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__aenter__.return_value = mock_cursor
        mock_conn.commit = AsyncMock()

        async def override_db():
            yield mock_conn

        app.dependency_overrides[get_db] = override_db

        response = self.client.post(
            "/api/v1/billing/simulate-upgrade",
            json={"plan": "PRO"},
            headers={"Authorization": "Bearer mock_jwt_token"},
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertEqual(data["status"], "success")
        self.assertEqual(data["tier"], "PRO")
        mock_conn.commit.assert_called_once()

    def test_04_stripe_webhook_checkout_session_completed(self):
        """Verifies processing checkout.session.completed webhook event."""
        payload_data = {
            "type": "checkout.session.completed",
            "data": {
                "object": {
                    "client_reference_id": self.user_id,
                    "customer": "cus_test_999",
                    "subscription": "sub_test_888",
                    "metadata": {
                        "user_id": self.user_id,
                        "plan": "PRO",
                    },
                },
            },
        }
        payload_bytes = json.dumps(payload_data).encode("utf-8")

        with (
            patch("api.routes.v1.billing.stripe_client.construct_webhook_event", return_value=payload_data),
            patch("api.routes.v1.billing.get_db_context") as mock_db_ctx,
        ):
            mock_cursor = AsyncMock()
            mock_conn = MagicMock()
            mock_conn.cursor.return_value.__aenter__.return_value = mock_cursor
            mock_conn.commit = AsyncMock()
            mock_db_ctx.return_value.__aenter__.return_value = mock_conn

            response = self.client.post(
                "/api/v1/billing/webhook/stripe",
                content=payload_bytes,
                headers={"Content-Type": "application/json", "Stripe-Signature": "t=123,v1=mock_sig"},
            )
            self.assertEqual(response.status_code, status.HTTP_200_OK)
            data = response.json()
            self.assertEqual(data["status"], "success")
            self.assertEqual(data["event"], "checkout.session.completed")

    def test_05_stripe_webhook_subscription_deleted(self):
        """Verifies processing customer.subscription.deleted event downgrades user."""
        payload_data = {
            "type": "customer.subscription.deleted",
            "data": {
                "object": {
                    "id": "sub_test_888",
                    "customer": "cus_test_999",
                },
            },
        }
        payload_bytes = json.dumps(payload_data).encode("utf-8")

        with (
            patch("api.routes.v1.billing.stripe_client.construct_webhook_event", return_value=payload_data),
            patch("api.routes.v1.billing.get_db_context") as mock_db_ctx,
        ):
            mock_cursor = AsyncMock()
            mock_conn = MagicMock()
            mock_conn.cursor.return_value.__aenter__.return_value = mock_cursor
            mock_conn.commit = AsyncMock()
            mock_db_ctx.return_value.__aenter__.return_value = mock_conn

            response = self.client.post(
                "/api/v1/billing/webhook/stripe",
                content=payload_bytes,
                headers={"Content-Type": "application/json", "Stripe-Signature": "t=123,v1=mock_sig"},
            )
            self.assertEqual(response.status_code, status.HTTP_200_OK)
            data = response.json()
            self.assertEqual(data["status"], "success")
            self.assertEqual(data["event"], "customer.subscription.deleted")


if __name__ == "__main__":
    unittest.main()
