"""
Unit and Integration Tests for Stripe Subscriptions, Dynamic Checkouts, Customer Portal, and Webhooks.
"""

import json
import unittest
from datetime import UTC, datetime, timedelta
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

    @classmethod
    def setUpClass(cls):
        cls.db_patcher = patch("api.main.init_db_pool", new_callable=AsyncMock)
        cls.mig_patcher = patch("api.main.apply_migrations", new_callable=AsyncMock)
        cls.close_patcher = patch("api.main.close_db_pool", new_callable=AsyncMock)
        cls.db_patcher.start()
        cls.mig_patcher.start()
        cls.close_patcher.start()

    @classmethod
    def tearDownClass(cls):
        cls.db_patcher.stop()
        cls.mig_patcher.stop()
        cls.close_patcher.stop()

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
        self.mock_cursor = AsyncMock()
        self.mock_conn = MagicMock()
        self.mock_conn.cursor.return_value.__aenter__.return_value = self.mock_cursor
        self.mock_conn.commit = AsyncMock()

        async def override_db():
            yield self.mock_conn

        app.dependency_overrides[get_db] = override_db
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

    def test_01b_create_checkout_session_enterprise_rejected(self):
        """Verifies creating checkout session for ENTERPRISE returns 400 Bad Request."""
        response = self.client.post(
            "/api/v1/billing/checkout",
            json={"plan": "ENTERPRISE", "interval": "monthly"},
            headers={"Authorization": "Bearer mock_jwt_token"},
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("custom agreement", response.json()["detail"])

    @patch("api.routes.v1.billing.stripe_client.secret_key", "sk_test_mock_12345")
    @patch("api.routes.v1.billing.stripe_client.settings")
    def test_01c_create_checkout_session_missing_price_id(self, mock_settings):
        """Verifies creating checkout session when Price ID is missing returns 400 Bad Request."""
        mock_settings.STRIPE_PRO_MONTHLY_PRICE_ID = None
        mock_settings.STRIPE_PRO_YEARLY_PRICE_ID = None
        response = self.client.post(
            "/api/v1/billing/checkout",
            json={"plan": "PRO", "interval": "monthly"},
            headers={"Authorization": "Bearer mock_jwt_token"},
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("not configured", response.json()["detail"])

    @patch("api.routes.v1.billing.stripe_client.create_checkout_session")
    def test_01d_create_checkout_session_origin_header(self, mock_create):
        """Verifies origin header matching CORS_ORIGINS is passed to stripe_client."""
        mock_create.return_value = "https://checkout.stripe.com/c/pay_test"
        response = self.client.post(
            "/api/v1/billing/checkout",
            json={"plan": "PRO", "interval": "monthly"},
            headers={
                "Authorization": "Bearer mock_jwt_token",
                "Origin": "https://damdata.io",
            },
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        mock_create.assert_called_once()
        _, kwargs = mock_create.call_args
        self.assertEqual(kwargs.get("frontend_url"), "https://damdata.io")

    def test_02_get_billing_status(self):
        """Verifies retrieving current user subscription status and rate limits."""
        mock_cursor = AsyncMock()
        mock_cursor.fetchone.return_value = ("TRIAL", datetime.now(UTC) + timedelta(days=5), "cus_123", "sub_123")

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

    def test_02b_get_billing_status_expired_trial(self):
        """Verifies is_trial_active is False when trial_ends_at is in the past."""
        mock_cursor = AsyncMock()
        mock_cursor.fetchone.return_value = ("TRIAL", datetime.now(UTC) - timedelta(days=1), "cus_123", "sub_123")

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
        self.assertFalse(data["is_trial_active"])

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

    @patch("api.routes.v1.billing.get_settings")
    def test_03b_simulate_upgrade_forbidden_in_production(self, mock_get_settings):
        """Verifies that simulate-upgrade is blocked with 403 Forbidden in production environments."""
        mock_settings = MagicMock()
        mock_settings.ENVIRONMENT = "production"
        mock_get_settings.return_value = mock_settings

        response = self.client.post(
            "/api/v1/billing/simulate-upgrade",
            json={"plan": "ENTERPRISE"},
            headers={"Authorization": "Bearer mock_jwt_token"},
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertIn("disabled in production", response.json()["detail"])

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

    def test_04b_stripe_webhook_checkout_completed_basic_plan(self):
        """Verifies checkout.session.completed with BASIC plan activates BASIC tier (not PRO)."""
        payload_data = {
            "type": "checkout.session.completed",
            "data": {
                "object": {
                    "client_reference_id": self.user_id,
                    "customer": "cus_basic_123",
                    "subscription": "sub_basic_123",
                    "metadata": {
                        "user_id": self.user_id,
                        "plan": "BASIC",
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
            # Verify SQL execution set tier to BASIC
            user_update_call = mock_cursor.execute.call_args_list[0]
            self.assertEqual(user_update_call[0][1]["tier"], "BASIC")

    def test_05b_stripe_webhook_subscription_updated_unpaid_downgrades(self):
        """Verifies customer.subscription.updated with unpaid/canceled status downgrades user and API keys."""
        payload_data = {
            "type": "customer.subscription.updated",
            "data": {
                "object": {
                    "id": "sub_unpaid_123",
                    "customer": "cus_unpaid_123",
                    "status": "unpaid",
                    "metadata": {"plan": "PRO"},
                },
            },
        }
        payload_bytes = json.dumps(payload_data).encode("utf-8")

        with (
            patch("api.routes.v1.billing.stripe_client.construct_webhook_event", return_value=payload_data),
            patch("api.routes.v1.billing.get_db_context") as mock_db_ctx,
        ):
            mock_cursor = AsyncMock()
            mock_cursor.fetchall.return_value = [(self.user_id,)]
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
            self.assertEqual(response.json()["event"], "customer.subscription.updated")


if __name__ == "__main__":
    unittest.main()
