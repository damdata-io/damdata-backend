"""
Unit & Integration Tests for Incremental Feed (CDC) and Webhooks Dispatcher.
"""

import json
import socket
import unittest
import uuid
from datetime import UTC, date, datetime
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import status
from fastapi.testclient import TestClient

from api.database import get_db
from api.dependencies import get_current_user, verify_api_key
from api.main import app
from api.schemas.auth import ApiKeyRecord, PlanTier, UserProfileResponse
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

        self.real_getaddrinfo = socket.getaddrinfo

        def safe_mock_getaddrinfo(host, port, *args, **kwargs):
            if host in ("api.hubspot.com", "client.com", "api.crm.com", "crm1.com", "crm2.com"):
                return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]
            return self.real_getaddrinfo(host, port, *args, **kwargs)

        self.dns_patcher = patch("socket.getaddrinfo", side_effect=safe_mock_getaddrinfo)
        self.dns_patcher.start()

        # Mock DB dependency
        mock_cursor = AsyncMock()
        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__aenter__.return_value = mock_cursor
        mock_conn.commit = AsyncMock()

        async def default_override_db():
            yield mock_conn

        app.dependency_overrides[get_db] = default_override_db

    def tearDown(self):
        self.dns_patcher.stop()
        app.dependency_overrides.pop(verify_api_key, None)
        app.dependency_overrides.pop(get_current_user, None)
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

    def test_08_ssrf_protection_blocks_localhost_and_private_ips(self):
        """Verifies registering a webhook pointing to localhost or RFC1918 private IPs is rejected with 400."""
        malicious_urls = [
            "http://127.0.0.1:8000/webhook",
            "http://localhost:5432/webhook",
            "http://10.0.0.1/hook",
            "http://172.16.0.1/hook",
            "http://192.168.1.1/hook",
            "http://[::1]:8080/hook",
            "http://0.0.0.0:8000/hook",
            "http://2130706433:8000/hook",
            "http://0x7f000001:8000/hook",
            "http://company.internal/hook",
            "http://router.local/hook",
        ]

        for bad_url in malicious_urls:
            res = self.client.post(
                "/api/v1/webhooks",
                json={
                    "name": "Malicious Webhook",
                    "url": bad_url,
                    "events": ["company.created"],
                },
                headers={"X-API-Key": "dam_live_testkey"},
            )
            self.assertEqual(
                res.status_code,
                status.HTTP_400_BAD_REQUEST,
                f"Expected 400 for {bad_url}, got {res.status_code}: {res.text}",
            )
            self.assertIn("SSRF Protection", res.json()["detail"])

    def test_09_ssrf_protection_blocks_cloud_metadata_ip(self):
        """Verifies registering a webhook pointing to cloud instance metadata endpoint (169.254.169.254) is rejected with 400."""
        res = self.client.post(
            "/api/v1/webhooks",
            json={
                "name": "Cloud Metadata Exfiltration Attack",
                "url": "http://169.254.169.254/latest/meta-data/",
                "events": ["company.created"],
            },
            headers={"X-API-Key": "dam_live_testkey"},
        )
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("SSRF Protection", res.json()["detail"])

    def test_10_ssrf_protection_blocks_dns_rebinding_to_local_ip(self):
        """Verifies domain names resolving to loopback/private IPs via DNS are rejected with 400."""
        # Custom DNS mock returning loopback IP for a custom domain
        with patch(
            "socket.getaddrinfo",
            return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 80))],
        ):
            res = self.client.post(
                "/api/v1/webhooks",
                json={
                    "name": "DNS Rebinding Attack",
                    "url": "http://evil-rebind.domain.com/webhook",
                    "events": ["company.created"],
                },
                headers={"X-API-Key": "dam_live_testkey"},
            )
            self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)
            self.assertIn("SSRF Protection", res.json()["detail"])

    @patch("httpx.AsyncClient.post")
    def test_11_user_direct_webhook_test_endpoint_blocks_ssrf(self, mock_post):
        """Verifies POST /api/v1/user/webhook/test validates URL and prevents SSRF."""
        mock_user = UserProfileResponse(
            id=str(uuid.uuid4()),
            email="enterprise@example.com",
            full_name="Enterprise User",
            company_name="Enterprise Co",
            tier="ENTERPRISE",
            rate_limit_per_minute=600,
            monthly_quota=None,
            is_active=True,
            is_email_verified=True,
            is_phone_verified=True,
            created_at=datetime.now(UTC),
            last_sign_in_at=datetime.now(UTC),
            active_keys_count=1,
            active_webhooks_count=0,
            exports_count=0,
        )
        app.dependency_overrides[get_current_user] = lambda: mock_user

        # 1. Blocked: 127.0.0.1
        res1 = self.client.post(
            "/api/v1/user/webhook/test",
            json={"webhook_url": "http://127.0.0.1:8000/callback"},
            headers={"Authorization": "Bearer mock_token"},
        )
        self.assertEqual(res1.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("SSRF Protection", res1.json()["detail"])

        # 2. Blocked: 169.254.169.254
        res2 = self.client.post(
            "/api/v1/user/webhook/test",
            json={"webhook_url": "http://169.254.169.254/latest/meta-data"},
            headers={"Authorization": "Bearer mock_token"},
        )
        self.assertEqual(res2.status_code, status.HTTP_400_BAD_REQUEST)

        # 3. Allowed: Public endpoint
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_post.return_value = mock_resp

        res3 = self.client.post(
            "/api/v1/user/webhook/test",
            json={"webhook_url": "https://api.hubspot.com/webhook"},
            headers={"Authorization": "Bearer mock_token"},
        )
        self.assertEqual(res3.status_code, status.HTTP_200_OK)
        data = res3.json()
        self.assertTrue(data["success"])
        self.assertEqual(data["status_code"], 200)

    async def test_12_send_webhook_http_blocks_ssrf_safely(self):
        """Verifies send_webhook_http safely aborts when target URL points to loopback or private IP."""
        success, status_code, error_snippet, latency = await send_webhook_http(
            url="http://127.0.0.1:5432/hook",
            secret="whsec_test123",
            event_type="company.created",
            payload={"tax_id": "5260250995"},
        )
        self.assertFalse(success)
        self.assertIsNone(status_code)
        self.assertIn("Blocked by SSRF protection", error_snippet)
        self.assertEqual(latency, 0.0)

    def test_13_register_webhook_via_jwt_session_resolves_existing_api_key(self):
        """Verifies POST /api/v1/webhooks resolves existing api_key_id for JWT sessions, avoiding FK violation."""
        user_id = uuid.uuid4()
        existing_key_id = uuid.uuid4()
        now = datetime.now(UTC)

        jwt_key = ApiKeyRecord(
            id=user_id,
            name="Web Session (test@example.com)",
            prefix="dam_jwt_session",
            key_hash="",
            tier=PlanTier.PRO,
            rate_limit_per_minute=120,
            monthly_quota=10000,
            is_active=True,
            expires_at=None,
            last_used_at=now,
            created_at=now,
            user_id=user_id,
        )
        app.dependency_overrides[verify_api_key] = lambda: jwt_key

        mock_cursor = AsyncMock()
        # 1st fetchone: SELECT id FROM api_keys WHERE user_id = ... -> existing_key_id
        # 2nd fetchone: INSERT INTO webhooks ... RETURNING created_at, updated_at -> (now, now)
        mock_cursor.fetchone.side_effect = [(existing_key_id,), (now, now)]
        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__aenter__.return_value = mock_cursor
        mock_conn.commit = AsyncMock()

        async def override_db():
            yield mock_conn

        app.dependency_overrides[get_db] = override_db

        payload = {
            "name": "Production CRM",
            "url": "https://api.hubspot.com/webhook",
            "events": ["company.created"],
        }
        res = self.client.post("/api/v1/webhooks", json=payload, headers={"Authorization": "Bearer mock_jwt"})
        self.assertEqual(res.status_code, status.HTTP_201_CREATED)
        data = res.json()
        self.assertEqual(data["api_key_id"], str(existing_key_id))
        self.assertEqual(data["user_id"], str(user_id))

    def test_14_register_webhook_via_jwt_session_auto_generates_api_key_if_missing(self):
        """Verifies POST /api/v1/webhooks auto-generates a primary API key if the JWT user has none."""
        user_id = uuid.uuid4()
        new_key_id = uuid.uuid4()
        now = datetime.now(UTC)

        jwt_key = ApiKeyRecord(
            id=user_id,
            name="Web Session (newuser@example.com)",
            prefix="dam_jwt_session",
            key_hash="",
            tier=PlanTier.ENTERPRISE,
            rate_limit_per_minute=600,
            monthly_quota=None,
            is_active=True,
            expires_at=None,
            last_used_at=now,
            created_at=now,
            user_id=user_id,
        )
        app.dependency_overrides[verify_api_key] = lambda: jwt_key

        mock_cursor = AsyncMock()
        # 1st fetchone: SELECT id FROM api_keys -> None (no active key)
        # 2nd fetchone: INSERT INTO api_keys ... RETURNING id -> new_key_id
        # 3rd fetchone: INSERT INTO webhooks ... RETURNING created_at, updated_at -> (now, now)
        mock_cursor.fetchone.side_effect = [None, (new_key_id,), (now, now)]
        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__aenter__.return_value = mock_cursor
        mock_conn.commit = AsyncMock()

        async def override_db():
            yield mock_conn

        app.dependency_overrides[get_db] = override_db

        payload = {
            "name": "Auto Key Webhook",
            "url": "https://api.hubspot.com/webhook",
            "events": ["company.created"],
        }
        res = self.client.post("/api/v1/webhooks", json=payload, headers={"Authorization": "Bearer mock_jwt"})
        self.assertEqual(res.status_code, status.HTTP_201_CREATED)
        data = res.json()
        self.assertEqual(data["api_key_id"], str(new_key_id))
        self.assertEqual(data["user_id"], str(user_id))

    def test_15_register_webhook_forbidden_for_trial_and_basic_tiers(self):
        """Verifies POST /api/v1/webhooks rejects TRIAL and BASIC tier users with HTTP 403."""
        trial_key = ApiKeyRecord(
            id=uuid.uuid4(),
            name="Trial Session",
            prefix="dam_jwt_session",
            key_hash="",
            tier=PlanTier.TRIAL,
            rate_limit_per_minute=10,
            monthly_quota=50,
            is_active=True,
            expires_at=None,
            last_used_at=None,
            created_at=datetime.now(UTC),
            user_id=uuid.uuid4(),
        )
        app.dependency_overrides[verify_api_key] = lambda: trial_key

        payload = {
            "name": "Trial Hook",
            "url": "https://api.hubspot.com/webhook",
            "events": ["company.created"],
        }
        res = self.client.post("/api/v1/webhooks", json=payload)
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)
        self.assertIn("requires a PRO or ENTERPRISE plan", res.json()["detail"])

        # Also test BASIC
        basic_key = ApiKeyRecord(
            id=uuid.uuid4(),
            name="Basic Session",
            prefix="dam_jwt_session",
            key_hash="",
            tier=PlanTier.BASIC,
            rate_limit_per_minute=0,
            monthly_quota=1000,
            is_active=True,
            expires_at=None,
            last_used_at=None,
            created_at=datetime.now(UTC),
            user_id=uuid.uuid4(),
        )
        app.dependency_overrides[verify_api_key] = lambda: basic_key
        res2 = self.client.post("/api/v1/webhooks", json=payload)
        self.assertEqual(res2.status_code, status.HTTP_403_FORBIDDEN)

    def test_16_list_and_delete_webhooks_via_jwt_session(self):
        """Verifies GET and DELETE /api/v1/webhooks operate across user's keys when using JWT session."""
        user_id = uuid.uuid4()
        api_key_id = uuid.uuid4()
        webhook_id = uuid.uuid4()
        now = datetime.now(UTC)

        jwt_key = ApiKeyRecord(
            id=user_id,
            name="Web Session",
            prefix="dam_jwt_session",
            key_hash="",
            tier=PlanTier.PRO,
            rate_limit_per_minute=120,
            monthly_quota=10000,
            is_active=True,
            expires_at=None,
            last_used_at=now,
            created_at=now,
            user_id=user_id,
        )
        app.dependency_overrides[verify_api_key] = lambda: jwt_key

        mock_cursor = AsyncMock()
        mock_cursor.fetchall.return_value = [
            (
                webhook_id,
                "CRM Webhook",
                "https://api.hubspot.com/webhook",
                "whsec_test",
                ["company.created"],
                None,
                None,
                True,
                now,
                now,
                api_key_id,
                user_id,
            )
        ]
        mock_cursor.fetchone.return_value = (webhook_id,)
        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__aenter__.return_value = mock_cursor
        mock_conn.commit = AsyncMock()

        async def override_db():
            yield mock_conn

        app.dependency_overrides[get_db] = override_db

        # 1. List
        list_res = self.client.get("/api/v1/webhooks", headers={"Authorization": "Bearer mock_jwt"})
        self.assertEqual(list_res.status_code, status.HTTP_200_OK)
        items = list_res.json()
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["id"], str(webhook_id))

        # 2. Delete
        del_res = self.client.delete(f"/api/v1/webhooks/{webhook_id}", headers={"Authorization": "Bearer mock_jwt"})
        self.assertEqual(del_res.status_code, status.HTTP_204_NO_CONTENT)

    def test_17_user_webhooks_endpoints_auto_create_api_key_and_manage(self):
        """Verifies /api/v1/user/webhooks endpoints successfully auto-create key and manage webhooks."""
        user_id = uuid.uuid4()
        api_key_id = uuid.uuid4()
        webhook_id = uuid.uuid4()
        now = datetime.now(UTC)

        user_profile = UserProfileResponse(
            id=str(user_id),
            email="owner@example.com",
            full_name="Jan Kowalski",
            company_name="Kowalski Tech",
            tier="PRO",
            exports_count=10,
            monthly_quota=10000,
            has_api_access=True,
            trial_ends_at=None,
            marketing_opt_in=True,
            preferred_language="pl",
            created_at=now,
        )
        app.dependency_overrides[get_current_user] = lambda: user_profile

        mock_cursor = AsyncMock()
        # Create webhook: get_or_create_user_api_key returns api_key_id, INSERT webhooks returns (now, now)
        mock_cursor.fetchone.side_effect = [(api_key_id,), (now, now), (webhook_id,)]
        mock_cursor.fetchall.return_value = [
            (
                webhook_id,
                "Dashboard Hook",
                "https://api.hubspot.com/webhook",
                "whsec_test",
                ["company.created"],
                None,
                None,
                True,
                now,
                now,
                api_key_id,
                user_id,
            )
        ]
        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__aenter__.return_value = mock_cursor
        mock_conn.commit = AsyncMock()

        async def override_db():
            yield mock_conn

        app.dependency_overrides[get_db] = override_db

        # 1. Create
        payload = {
            "name": "Dashboard Hook",
            "url": "https://api.hubspot.com/webhook",
            "events": ["company.created"],
        }
        create_res = self.client.post("/api/v1/user/webhooks", json=payload, headers={"Authorization": "Bearer mock"})
        self.assertEqual(create_res.status_code, status.HTTP_201_CREATED)
        self.assertEqual(create_res.json()["name"], "Dashboard Hook")

        # 2. List
        list_res = self.client.get("/api/v1/user/webhooks", headers={"Authorization": "Bearer mock"})
        self.assertEqual(list_res.status_code, status.HTTP_200_OK)
        self.assertEqual(len(list_res.json()), 1)

        # 3. Delete
        del_res = self.client.delete(f"/api/v1/user/webhooks/{webhook_id}", headers={"Authorization": "Bearer mock"})
        self.assertEqual(del_res.status_code, status.HTTP_204_NO_CONTENT)


if __name__ == "__main__":
    unittest.main()
