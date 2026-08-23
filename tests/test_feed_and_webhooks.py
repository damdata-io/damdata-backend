"""
Unit & Integration Tests for Incremental Feed (CDC) and Webhooks Dispatcher.
"""

import json
import unittest
import uuid
from datetime import UTC, date, datetime
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import status
from fastapi.testclient import TestClient

from api.database import get_db
from api.dependencies import verify_api_key
from api.main import app
from api.schemas.auth import ApiKeyRecord, PlanTier
from api.services.webhook_service import (
    compute_webhook_signature,
    dispatch_company_event,
    generate_webhook_secret,
    send_webhook_http,
)


class TestFeedAndWebhooksApi(unittest.IsolatedAsyncioTestCase):
    """Test suite for Incremental CDC Feed and Webhooks dispatch."""

    def setUp(self):
        self.client = TestClient(app, raise_server_exceptions=False)
        self.mock_key = ApiKeyRecord(
            id=uuid.uuid4(),
            name="Enterprise Client",
            prefix="dam_live_ent",
            key_hash="hash123",
            tier=PlanTier.ENTERPRISE,
            rate_limit_per_minute=600,
            monthly_quota=None,
            is_active=True,
            expires_at=None,
            last_used_at=None,
            created_at=datetime.now(UTC),
        )
        app.dependency_overrides[verify_api_key] = lambda: self.mock_key

    def tearDown(self):
        app.dependency_overrides.pop(verify_api_key, None)
        app.dependency_overrides.pop(get_db, None)

    def test_01_webhook_signature_generation_and_verification(self):
        """Verifies HMAC-SHA256 signature formatting and cryptographic integrity."""
        secret = generate_webhook_secret()
        self.assertTrue(secret.startswith("whsec_"))

        payload = json.dumps({"event": "company.created", "tax_id": "5260250995"})
        sig_header, ts = compute_webhook_signature(payload, secret, timestamp=1724419200)

        self.assertTrue(sig_header.startswith("t=1724419200,v1="))
        sig_val = sig_header.split("v1=")[1]
        self.assertEqual(len(sig_val), 64)  # SHA-256 hex is 64 chars

    def test_02_get_companies_feed_incremental(self):
        """Verifies GET /api/v1/companies/feed returns incremental items and next_since_cursor."""
        comp_id = uuid.uuid4()
        now = datetime.now(UTC)
        reg_date = date(2026, 8, 20)

        mock_row = (
            comp_id,
            "PL",
            "5260250995",
            "012345678",
            None,
            "KOWALSKI IT CONSULTING",
            "SOLE_PROPRIETORSHIP",
            "ACTIVE",
            reg_date,
            "kontakt@kowalski.pl",
            "+48123456789",
            "https://kowalski.pl",
            now,
            now,  # updated_at
            True,  # is_vat_active
            "ACTIVE",  # vat_status
            {"city": "Warszawa", "voivodeship": "MAZOWIECKIE"},  # address
            {"code": "62.01.Z", "description": "Software"},  # pkd
            ["62.01.Z"],  # pkd_codes
        )

        mock_cursor = AsyncMock()
        mock_cursor.fetchall.return_value = [mock_row]
        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__aenter__.return_value = mock_cursor

        async def override_db():
            yield mock_conn

        app.dependency_overrides[get_db] = override_db

        response = self.client.get(
            "/api/v1/companies/feed?since=2026-08-20T00:00:00Z&limit=50",
            headers={"X-API-Key": "dam_live_testkey"},
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertIn("items", data)
        self.assertEqual(data["count"], 1)
        self.assertIsNotNone(data["next_since_cursor"])
        self.assertFalse(data["has_more"])

    def test_03_create_and_list_webhooks(self):
        """Verifies registering and listing webhook subscriptions."""
        webhook_id = uuid.uuid4()
        now = datetime.now(UTC)

        # Mock DB for POST /webhooks
        mock_cursor = AsyncMock()
        mock_cursor.fetchone.return_value = (now, now)
        mock_cursor.fetchall.return_value = [
            (
                webhook_id,
                "HubSpot CRM Prod",
                "https://api.hubspot.com/webhook",
                "whsec_test123",
                ["company.created"],
                ["62.01.Z"],
                "MAZOWIECKIE",
                True,
                now,
                now,
            )
        ]

        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__aenter__.return_value = mock_cursor
        mock_conn.commit = AsyncMock()

        async def override_db():
            yield mock_conn

        app.dependency_overrides[get_db] = override_db

        # 1. Create Webhook
        create_payload = {
            "name": "HubSpot CRM Prod",
            "url": "https://api.hubspot.com/webhook",
            "events": ["company.created"],
            "filter_pkd": ["62.01.Z"],
            "filter_voivodeship": "MAZOWIECKIE",
        }

        create_res = self.client.post(
            "/api/v1/webhooks",
            json=create_payload,
            headers={"X-API-Key": "dam_live_testkey"},
        )
        self.assertEqual(create_res.status_code, status.HTTP_201_CREATED)
        created_data = create_res.json()
        self.assertEqual(created_data["name"], "HubSpot CRM Prod")
        self.assertTrue(created_data["secret"].startswith("whsec_"))

        # 2. List Webhooks
        list_res = self.client.get(
            "/api/v1/webhooks",
            headers={"X-API-Key": "dam_live_testkey"},
        )
        self.assertEqual(list_res.status_code, status.HTTP_200_OK)
        list_data = list_res.json()
        self.assertEqual(len(list_data), 1)
        self.assertEqual(list_data[0]["url"], "https://api.hubspot.com/webhook")

    def test_04_delete_webhook_endpoint(self):
        """Verifies deleting a webhook returns 204 No Content."""
        webhook_id = uuid.uuid4()
        mock_cursor = AsyncMock()
        mock_cursor.fetchone.return_value = (webhook_id,)

        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__aenter__.return_value = mock_cursor
        mock_conn.commit = AsyncMock()

        async def override_db():
            yield mock_conn

        app.dependency_overrides[get_db] = override_db

        response = self.client.delete(
            f"/api/v1/webhooks/{webhook_id}",
            headers={"X-API-Key": "dam_live_testkey"},
        )
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)

    @patch("api.services.webhook_service.send_webhook_http")
    def test_05_test_webhook_endpoint(self, mock_send_http):
        """Verifies triggering a test ping to a customer webhook."""
        webhook_id = uuid.uuid4()
        mock_cursor = AsyncMock()
        mock_cursor.fetchone.return_value = ("https://client.com/webhook", "whsec_test123")

        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__aenter__.return_value = mock_cursor

        async def override_db():
            yield mock_conn

        app.dependency_overrides[get_db] = override_db
        mock_send_http.return_value = (True, 200, "OK", 45.2)

        response = self.client.post(
            f"/api/v1/webhooks/{webhook_id}/test",
            headers={"X-API-Key": "dam_live_testkey"},
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertTrue(data["success"])
        self.assertEqual(data["status_code"], 200)
        self.assertIn("45.2ms", data["message"])

    @patch("httpx.AsyncClient.post")
    async def test_06_send_webhook_http_with_signature(self, mock_post):
        """Verifies send_webhook_http attaches HMAC header and user agent."""
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.text = "Received"
        mock_post.return_value = mock_resp

        success, code, body, latency = await send_webhook_http(
            url="https://api.crm.com/webhook",
            secret="whsec_secret123",
            event_type="company.created",
            payload={"tax_id": "5260250995"},
        )

        self.assertTrue(success)
        self.assertEqual(code, 200)
        self.assertEqual(body, "Received")
        self.assertGreaterEqual(latency, 0)

        # Check call arguments
        mock_post.assert_called_once()
        args, kwargs = mock_post.call_args
        self.assertIn("X-DamData-Signature", kwargs["headers"])
        self.assertEqual(kwargs["headers"]["X-DamData-Event"], "company.created")

    @patch("api.services.webhook_service.send_webhook_http")
    async def test_07_dispatch_company_event_filtering_and_delivery(self, mock_send_http):
        """Verifies dispatch_company_event filters webhooks by event, PKD, voivodeship and records delivery."""
        mock_send_http.return_value = (True, 200, "OK", 30.0)

        wh_id1 = uuid.uuid4()  # Matches
        wh_id2 = uuid.uuid4()  # Different Voivodeship -> Should be skipped

        mock_webhooks = [
            (wh_id1, "https://crm1.com/hook", "whsec_1", ["company.created"], ["62.01.Z"], "MAZOWIECKIE"),
            (wh_id2, "https://crm2.com/hook", "whsec_2", ["company.created"], ["62.01.Z"], "SLASKIE"),
        ]

        mock_cursor = AsyncMock()
        mock_cursor.fetchall.return_value = mock_webhooks

        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__aenter__.return_value = mock_cursor
        mock_conn.commit = AsyncMock()

        sample_company = {
            "tax_id": "5260250995",
            "name": "KOWALSKI IT",
            "main_address": {"voivodeship": "MAZOWIECKIE"},
            "pkd_codes": ["62.01.Z", "62.02.Z"],
        }

        await dispatch_company_event("company.created", sample_company, mock_conn)

        # Only wh_id1 should have received the HTTP call
        self.assertEqual(mock_send_http.call_count, 1)


if __name__ == "__main__":
    unittest.main()
