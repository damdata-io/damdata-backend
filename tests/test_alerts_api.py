"""
Unit and API Integration Tests for Saved Searches & Daily Lead Alerts.
"""

import json
import unittest
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

from fastapi import status
from fastapi.testclient import TestClient

from api.database import get_db
from api.dependencies import get_current_user
from api.main import app
from api.schemas.auth import PlanTier, UserProfileResponse
from clients.email_client import EmailClient


class TestAlertsApi(unittest.IsolatedAsyncioTestCase):
    """Test suite for /api/v1/alerts endpoints."""

    def setUp(self):
        self.client = TestClient(app)
        self.user_id = uuid4()
        self.mock_user = UserProfileResponse(
            id=str(self.user_id),
            email="test.sales@example.com",
            full_name="Jan Handlowiec",
            company_name="Acme Corp",
            tier=PlanTier.BASIC,
            trial_ends_at=None,
            exports_count=10,
            exports_limit=1000,
            api_quota_limit=0,
            api_requests_this_month=0,
            active_webhooks_count=0,
            created_at="2026-08-01T12:00:00Z",
        )

    def tearDown(self):
        app.dependency_overrides.clear()

    def test_01_create_and_list_lead_alerts(self):
        """Verifies creating an alert and listing alerts with tier quota."""
        app.dependency_overrides[get_current_user] = lambda: self.mock_user

        mock_cursor = AsyncMock()
        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__aenter__.return_value = mock_cursor
        mock_conn.commit = AsyncMock()

        async def override_db():
            yield mock_conn

        app.dependency_overrides[get_db] = override_db

        alert_id = uuid4()
        # Mock active count = 1
        mock_cursor.fetchone.side_effect = [
            (1,),  # Active count query
            (
                alert_id,
                self.user_id,
                "Nowe Software House Mazowsze",
                json.dumps({"voivodeship": "MAZOWIECKIE", "pkd": ["62.01.Z"], "has_email": True}),
                "DAILY",
                True,
                None,
                0,
                "2026-09-01T12:00:00Z",
                "2026-09-01T12:00:00Z",
            ),  # RETURNING row
        ]

        payload = {
            "name": "Nowe Software House Mazowsze",
            "filters": {
                "voivodeship": "MAZOWIECKIE",
                "pkd": ["62.01.Z"],
                "has_email": True,
                "has_phone": False,
            },
            "frequency": "DAILY",
        }
        res = self.client.post("/api/v1/alerts", json=payload)
        self.assertEqual(res.status_code, status.HTTP_201_CREATED)
        data = res.json()
        self.assertEqual(data["name"], "Nowe Software House Mazowsze")
        self.assertEqual(data["filters"]["voivodeship"], "MAZOWIECKIE")
        self.assertEqual(data["frequency"], "DAILY")
        self.assertTrue(data["is_active"])

        # Mock list query
        mock_cursor.fetchall.return_value = [
            (
                alert_id,
                self.user_id,
                "Nowe Software House Mazowsze",
                json.dumps({"voivodeship": "MAZOWIECKIE", "pkd": ["62.01.Z"]}),
                "DAILY",
                True,
                None,
                0,
                "2026-09-01T12:00:00Z",
                "2026-09-01T12:00:00Z",
            )
        ]

        list_res = self.client.get("/api/v1/alerts")
        self.assertEqual(list_res.status_code, status.HTTP_200_OK)
        list_data = list_res.json()
        self.assertEqual(len(list_data["items"]), 1)
        self.assertEqual(list_data["active_count"], 1)
        self.assertEqual(list_data["limit"], 3)  # Basic tier limit = 3
        self.assertEqual(list_data["tier"], "BASIC")

    def test_02_tier_quota_limit_enforcement(self):
        """Verifies that exceeding tier limits rejects alert creation with HTTP 403."""
        trial_user = UserProfileResponse(
            id=str(self.user_id),
            email="trial@example.com",
            full_name="Trial User",
            company_name=None,
            tier=PlanTier.TRIAL,
            trial_ends_at="2026-09-07T12:00:00Z",
            exports_count=0,
            exports_limit=50,
            api_quota_limit=10,
            api_requests_this_month=0,
            active_webhooks_count=0,
            created_at="2026-09-01T12:00:00Z",
        )
        app.dependency_overrides[get_current_user] = lambda: trial_user

        mock_cursor = AsyncMock()
        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__aenter__.return_value = mock_cursor
        mock_conn.commit = AsyncMock()

        async def override_db():
            yield mock_conn

        app.dependency_overrides[get_db] = override_db

        # Mock user already has 1 active alert (Trial limit = 1)
        mock_cursor.fetchone.return_value = (1,)

        payload = {
            "name": "Second Alert",
            "filters": {"voivodeship": "ŚLĄSKIE"},
            "frequency": "DAILY",
        }
        res = self.client.post("/api/v1/alerts", json=payload)
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)
        self.assertIn("limit aktywnych alertów", res.json()["detail"])

    def test_03_patch_toggle_and_update_alert(self):
        """Verifies patching an existing alert."""
        app.dependency_overrides[get_current_user] = lambda: self.mock_user

        mock_cursor = AsyncMock()
        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__aenter__.return_value = mock_cursor
        mock_conn.commit = AsyncMock()

        async def override_db():
            yield mock_conn

        app.dependency_overrides[get_db] = override_db

        alert_id = uuid4()
        mock_cursor.fetchone.side_effect = [
            (alert_id, True),  # SELECT id, is_active
            (
                alert_id,
                self.user_id,
                "Zaktualizowana nazwa",
                json.dumps({"city": "Kraków"}),
                "WEEKLY",
                False,
                None,
                0,
                "2026-09-01T12:00:00Z",
                "2026-09-01T12:00:00Z",
            ),
        ]

        res = self.client.patch(
            f"/api/v1/alerts/{alert_id}",
            json={"name": "Zaktualizowana nazwa", "is_active": False, "frequency": "WEEKLY"},
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        data = res.json()
        self.assertEqual(data["name"], "Zaktualizowana nazwa")
        self.assertFalse(data["is_active"])
        self.assertEqual(data["frequency"], "WEEKLY")

    def test_04_delete_alert(self):
        """Verifies deleting an alert."""
        app.dependency_overrides[get_current_user] = lambda: self.mock_user

        mock_cursor = AsyncMock()
        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__aenter__.return_value = mock_cursor
        mock_conn.commit = AsyncMock()

        async def override_db():
            yield mock_conn

        app.dependency_overrides[get_db] = override_db

        alert_id = uuid4()
        mock_cursor.fetchone.return_value = (alert_id,)

        res = self.client.delete(f"/api/v1/alerts/{alert_id}")
        self.assertEqual(res.status_code, status.HTTP_204_NO_CONTENT)

    def test_05_test_alert_email_dispatch(self):
        """Verifies immediate test dispatch of lead alert."""
        app.dependency_overrides[get_current_user] = lambda: self.mock_user

        mock_cursor = AsyncMock()
        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__aenter__.return_value = mock_cursor
        mock_conn.commit = AsyncMock()

        async def override_db():
            yield mock_conn

        app.dependency_overrides[get_db] = override_db

        alert_id = uuid4()
        mock_cursor.fetchone.side_effect = [
            (
                "Gastro Trójmiasto",
                json.dumps({"voivodeship": "POMORSKIE", "pkd": ["56.10.A"]}),
                "test@sales.pl",
                "Jan Handlowiec",
                "pl",
            ),
            (0,),  # count
        ]
        mock_cursor.fetchall.return_value = []

        with patch.object(EmailClient, "send_daily_lead_alert_email", new_callable=AsyncMock) as mock_send:
            mock_send.return_value = {"id": "resend_12345", "status": "delivered"}
            res = self.client.post(f"/api/v1/alerts/{alert_id}/test")
            self.assertEqual(res.status_code, status.HTTP_200_OK)
            data = res.json()
            self.assertEqual(data["status"], "sent")
            self.assertEqual(data["email"], "test@sales.pl")
            self.assertTrue(mock_send.called)

    async def test_06_send_daily_lead_alert_email_template(self):
        """Verifies that send_daily_lead_alert_email renders accurate branding, cards, and CTA."""
        client = EmailClient()

        sample_leads = [
            {
                "name": "KODEX AI SP. Z O.O.",
                "tax_id": "5252899123",
                "city": "Warszawa",
                "pkd_code": "62.01.Z",
                "pkd_desc": "Oprogramowanie",
                "has_email": True,
                "has_phone": True,
                "has_website": True,
                "has_custom_domain": True,
            },
            {
                "name": "JAN KOWALSKI USŁUGI BUDOWLANE",
                "tax_id": "1234567890",
                "city": "Kraków",
                "pkd_code": "41.20.Z",
                "pkd_desc": "Roboty budowlane",
                "has_email": False,
                "has_phone": False,
                "has_website": False,
                "has_custom_domain": False,
            },
        ]

        with patch.object(client, "send_email", new_callable=AsyncMock) as mock_send:
            mock_send.return_value = {"id": "msg_abc"}

            # Test Polish template
            await client.send_daily_lead_alert_email(
                email="buyer@acme.com",
                user_name="Piotr",
                alert_name="Nowe IT Warszawa",
                matching_count=18,
                leads=sample_leads,
                alert_id="alert_uuid_123",
                lang="pl",
            )
            self.assertTrue(mock_send.called)
            call_kwargs = mock_send.call_args[1]
            self.assertEqual(call_kwargs["to"], "buyer@acme.com")
            self.assertIn("Poranny Alert", call_kwargs["subject"])
            self.assertIn("KODEX AI", call_kwargs["html_content"])
            self.assertIn("5252899123", call_kwargs["html_content"])
            self.assertIn("✉ Email", call_kwargs["html_content"])
            self.assertIn("📞 Tel", call_kwargs["html_content"])
            self.assertIn("🌐 WWW", call_kwargs["html_content"])
            self.assertIn("@domena", call_kwargs["html_content"])
            self.assertIn("Tylko adres", call_kwargs["html_content"])

            # Test English template
            await client.send_daily_lead_alert_email(
                email="buyer@acme.com",
                user_name="Peter",
                alert_name="Tech Startups",
                matching_count=5,
                leads=sample_leads,
                alert_id="alert_uuid_123",
                lang="en",
            )
            call_kwargs_en = mock_send.call_args[1]
            self.assertIn("Daily Lead Alert", call_kwargs_en["subject"])
            self.assertIn("Address only", call_kwargs_en["html_content"])
            self.assertIn("Hello Peter!", call_kwargs_en["html_content"])

    async def test_07_send_weekly_lead_alert_email_template(self):
        """Verifies that send_daily_lead_alert_email renders accurate weekly branding when frequency='WEEKLY'."""
        client = EmailClient()
        sample_leads = [{"name": "TEST SP Z OO", "tax_id": "1234567890"}]

        with patch.object(client, "send_email", new_callable=AsyncMock) as mock_send:
            mock_send.return_value = {"id": "msg_weekly"}

            await client.send_daily_lead_alert_email(
                email="weekly@example.com",
                user_name="Marek",
                alert_name="Software Houses",
                matching_count=42,
                leads=sample_leads,
                lang="pl",
                frequency="WEEKLY",
            )
            call_kwargs_pl = mock_send.call_args[1]
            self.assertIn("Tygodniowy Alert", call_kwargs_pl["subject"])
            self.assertIn("Tygodniowy Alert Leadów", call_kwargs_pl["html_content"])

            await client.send_daily_lead_alert_email(
                email="weekly@example.com",
                user_name="Mark",
                alert_name="Software Houses",
                matching_count=42,
                leads=sample_leads,
                lang="en",
                frequency="WEEKLY",
            )
            call_kwargs_en = mock_send.call_args[1]
            self.assertIn("Weekly Lead Alert", call_kwargs_en["subject"])
            self.assertIn("Weekly Leads Alert", call_kwargs_en["html_content"])
