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
    build_company_event_payload,
    compute_webhook_signature,
    dispatch_company_event,
    dispatch_company_events_batch,
    dispatch_company_events_sync,
    generate_signature,
    generate_webhook_secret,
    retry_failed_webhooks,
    retry_failed_webhooks_sync,
    send_webhook_http,
)
from models.common import AddressCreate, CompanyCreate, IndustryCodeCreate, ParsedCompanyPayload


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
        mock_cursor = AsyncMock()
        mock_cursor.fetchone.return_value = None
        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__aenter__.return_value = mock_cursor

        async def override_db():
            yield mock_conn

        app.dependency_overrides[get_db] = override_db

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.text = "OK"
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

        # Verify X-DamData-Signature is sent
        sent_headers = mock_post.call_args[1]["headers"]
        self.assertIn("X-DamData-Signature", sent_headers)
        self.assertTrue(sent_headers["X-DamData-Signature"].startswith("t="))
        self.assertIn(",v1=", sent_headers["X-DamData-Signature"])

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

    def test_18_build_company_event_payload_structure(self):
        """Verifies build_company_event_payload converts parsed entity into webhook dictionary."""
        payload = ParsedCompanyPayload(
            company=CompanyCreate(
                tax_id="5260250995",
                name="ACME SP. Z O.O.",
                legal_form="LLC",
                status="ACTIVE",
                country_code="PL",
            ),
            addresses=[
                AddressCreate(
                    address_type="MAIN",
                    street="Złota",
                    building_no="44",
                    city="Warszawa",
                    postal_code="00-120",
                    voivodeship="MAZOWIECKIE",
                )
            ],
            industries=[
                IndustryCodeCreate(code="62.01.Z", is_main=True),
                IndustryCodeCreate(code="62.02.Z", is_main=False),
            ],
        )

        event_payload = build_company_event_payload("comp-uuid-123", payload)
        self.assertEqual(event_payload["id"], "comp-uuid-123")
        self.assertEqual(event_payload["tax_id"], "5260250995")
        self.assertEqual(event_payload["name"], "ACME SP. Z O.O.")
        self.assertEqual(event_payload["main_pkd"], "62.01.Z")
        self.assertEqual(event_payload["pkd_codes"], ["62.01.Z", "62.02.Z"])
        self.assertIsNotNone(event_payload["main_address"])
        self.assertEqual(event_payload["main_address"]["voivodeship"], "MAZOWIECKIE")

    @patch("api.services.webhook_service.send_webhook_http")
    async def test_19_dispatch_company_events_batch(self, mock_send_http):
        """Verifies dispatch_company_events_batch fetches webhooks once and dispatches to matching subscribers."""
        mock_send_http.return_value = (True, 200, "OK", 25.0)

        wh1 = (uuid.uuid4(), "https://wh1.com", "sec1", ["company.created"], ["62.01.Z"], "MAZOWIECKIE")
        wh2 = (uuid.uuid4(), "https://wh2.com", "sec2", ["company.created"], ["70.22.Z"], "MAZOWIECKIE")

        mock_cursor = AsyncMock()
        mock_cursor.fetchall.return_value = [wh1, wh2]

        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__aenter__.return_value = mock_cursor
        mock_conn.commit = AsyncMock()

        batch = [
            {
                "id": "1",
                "tax_id": "111",
                "main_address": {"voivodeship": "MAZOWIECKIE"},
                "pkd_codes": ["62.01.Z"],
            },
            {
                "id": "2",
                "tax_id": "222",
                "main_address": {"voivodeship": "MAZOWIECKIE"},
                "pkd_codes": ["70.22.Z"],
            },
        ]

        count = await dispatch_company_events_batch("company.created", batch, mock_conn)
        self.assertEqual(count, 2)
        self.assertEqual(mock_send_http.call_count, 2)

    @patch("api.services.webhook_service.send_webhook_http")
    async def test_20_retry_failed_webhooks_success(self, mock_send_http):
        """Verifies retry_failed_webhooks delivers candidate and updates status to SUCCESS."""
        mock_send_http.return_value = (True, 200, "Delivered", 35.0)

        del_id = uuid.uuid4()
        wh_id = uuid.uuid4()
        candidate = (
            del_id,
            wh_id,
            "company.created",
            json.dumps({"event": "company.created", "data": {"tax_id": "123"}}),
            1,  # attempts so far
            3,  # max_attempts
            "https://customer.io/webhook",
            "whsec_test",
            True,  # is_active
        )

        mock_cursor = AsyncMock()
        mock_cursor.fetchall.return_value = [candidate]

        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__aenter__.return_value = mock_cursor
        mock_conn.commit = AsyncMock()

        succeeded, failed = await retry_failed_webhooks(mock_conn, batch_size=10)
        self.assertEqual(succeeded, 1)
        self.assertEqual(failed, 0)
        self.assertEqual(mock_send_http.call_count, 1)

        # Ensure UPDATE set status = 'SUCCESS'
        update_call = mock_cursor.execute.call_args_list[-1]
        self.assertIn("status = 'SUCCESS'", update_call[0][0])
        self.assertEqual(update_call[0][1]["attempts"], 2)

    @patch("api.services.webhook_service.send_webhook_http")
    async def test_21_retry_failed_webhooks_intermediate_failure_backoff(self, mock_send_http):
        """Verifies failed retry computes exponential backoff next_retry_at when attempts < max_attempts."""
        mock_send_http.return_value = (False, 502, "Bad Gateway", 40.0)

        del_id = uuid.uuid4()
        wh_id = uuid.uuid4()
        candidate = (
            del_id,
            wh_id,
            "company.created",
            {"event": "company.created", "data": {"tax_id": "123"}},
            1,  # attempt 1 failed previously
            3,  # max 3
            "https://customer.io/webhook",
            "whsec_test",
            True,
        )

        mock_cursor = AsyncMock()
        mock_cursor.fetchall.return_value = [candidate]

        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__aenter__.return_value = mock_cursor
        mock_conn.commit = AsyncMock()

        succeeded, failed = await retry_failed_webhooks(mock_conn, batch_size=10)
        self.assertEqual(succeeded, 0)
        self.assertEqual(failed, 1)

        update_call = mock_cursor.execute.call_args_list[-1]
        self.assertIn("status = 'FAILED'", update_call[0][0])
        self.assertEqual(update_call[0][1]["attempts"], 2)
        # Attempt 2 -> next_retry_at should be set (not None)
        self.assertIsNotNone(update_call[0][1]["next_retry"])

    @patch("api.services.webhook_service.send_webhook_http")
    async def test_22_retry_failed_webhooks_terminal_exhaustion(self, mock_send_http):
        """Verifies failed retry sets next_retry_at = NULL and marks terminal failure when max_attempts reached."""
        mock_send_http.return_value = (False, 500, "Internal Server Error", 50.0)

        del_id = uuid.uuid4()
        wh_id = uuid.uuid4()
        candidate = (
            del_id,
            wh_id,
            "company.created",
            {"event": "company.created", "data": {"tax_id": "123"}},
            2,  # already attempted 2 times
            3,  # max 3 -> this attempt 3 will be terminal
            "https://customer.io/webhook",
            "whsec_test",
            True,
        )

        mock_cursor = AsyncMock()
        mock_cursor.fetchall.return_value = [candidate]

        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__aenter__.return_value = mock_cursor
        mock_conn.commit = AsyncMock()

        succeeded, failed = await retry_failed_webhooks(mock_conn, batch_size=10)
        self.assertEqual(succeeded, 0)
        self.assertEqual(failed, 1)

        update_call = mock_cursor.execute.call_args_list[-1]
        self.assertIn("status = 'FAILED'", update_call[0][0])
        self.assertEqual(update_call[0][1]["attempts"], 3)
        self.assertIsNone(update_call[0][1]["next_retry"])
        self.assertIn("Exhausted 3 attempts", update_call[0][1]["error_msg"])

    async def test_23_retry_failed_webhooks_deactivated_webhook(self):
        """Verifies retry_failed_webhooks cancels retries if parent webhook was deactivated."""
        del_id = uuid.uuid4()
        wh_id = uuid.uuid4()
        candidate = (
            del_id,
            wh_id,
            "company.created",
            {"event": "company.created"},
            1,
            3,
            "https://customer.io/webhook",
            "whsec_test",
            False,  # is_active = FALSE
        )

        mock_cursor = AsyncMock()
        mock_cursor.fetchall.return_value = [candidate]

        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__aenter__.return_value = mock_cursor
        mock_conn.commit = AsyncMock()

        succeeded, failed = await retry_failed_webhooks(mock_conn, batch_size=10)
        self.assertEqual(succeeded, 0)
        self.assertEqual(failed, 1)

        update_call = mock_cursor.execute.call_args_list[-1]
        self.assertIn("Webhook deactivated by owner", update_call[0][0])

    @patch("api.services.webhook_service.dispatch_company_events_batch")
    def test_24_dispatch_company_events_sync_runs_batch(self, mock_batch):
        """Verifies dispatch_company_events_sync runs batch dispatcher and handles errors safely."""
        mock_batch.return_value = 3

        with patch("psycopg.AsyncConnection.connect") as mock_connect:
            mock_conn = MagicMock()
            mock_connect.return_value.__aenter__.return_value = mock_conn

            res = dispatch_company_events_sync("mock_conn_str", "company.created", [{"id": "1"}])
            self.assertEqual(res, 3)

    @patch("api.services.webhook_service.retry_failed_webhooks")
    def test_25_retry_failed_webhooks_sync_runs_retry(self, mock_retry):
        """Verifies retry_failed_webhooks_sync runs retry worker and handles errors safely."""
        mock_retry.return_value = (5, 2)

        with patch("psycopg.AsyncConnection.connect") as mock_connect:
            mock_conn = MagicMock()
            mock_connect.return_value.__aenter__.return_value = mock_conn

            res = retry_failed_webhooks_sync("mock_conn_str", batch_size=20)
            self.assertEqual(res, (5, 2))

    @patch("pipelines.ceidg_pipeline.dispatch_company_events_sync")
    def test_26_ceidg_pipeline_dispatches_webhooks_on_sync(self, mock_dispatch):
        """Verifies CeidgPipeline.run_sync triggers dispatch_company_events_sync for ingested batches."""
        from clients.ceidg_client import CeidgClient
        from models.ceidg import CeidgRawCompany
        from pipelines.ceidg_pipeline import CeidgPipeline
        from tests.test_ceidg import SAMPLE_CEIDG_JSON

        mock_client = MagicMock(spec=CeidgClient)
        mock_raw = CeidgRawCompany(**SAMPLE_CEIDG_JSON)
        mock_client.get_new_companies.return_value = [[mock_raw]]

        pipe = CeidgPipeline(conn_str="host=mock", client=mock_client)
        pipe.create_sync_log = MagicMock(return_value=uuid.uuid4())
        pipe.finish_sync_log = MagicMock()
        pipe.upsert_company = MagicMock(return_value="comp-123")

        with patch("psycopg.connect") as mock_connect:
            mock_conn = MagicMock()
            mock_connect.return_value.__enter__.return_value = mock_conn
            pipe.run_sync()

        mock_dispatch.assert_called_once()
        self.assertEqual(mock_dispatch.call_args[0][1], "company.created")
        self.assertEqual(len(mock_dispatch.call_args[0][2]), 1)
        self.assertEqual(mock_dispatch.call_args[0][2][0]["id"], "comp-123")

    @patch("pipelines.krs_pipeline.dispatch_company_events_sync")
    def test_27_krs_pipeline_dispatches_webhooks_on_sync(self, mock_dispatch):
        """Verifies KrsPipeline.run_sync triggers dispatch_company_events_sync for ingested batches."""
        from clients.krs_client import KrsClient
        from models.krs import KrsRawOdpis
        from pipelines.krs_pipeline import KrsPipeline
        from tests.test_krs import SAMPLE_SP_Z_OO_JSON

        mock_client = MagicMock(spec=KrsClient)
        mock_odpis = KrsRawOdpis(**SAMPLE_SP_Z_OO_JSON)
        mock_client.get_changed_companies.return_value = [[mock_odpis]]

        pipe = KrsPipeline(conn_str="host=mock")
        pipe.client = mock_client
        pipe.create_sync_log = MagicMock(return_value=uuid.uuid4())
        pipe.finish_sync_log = MagicMock()
        pipe.upsert_company = MagicMock(return_value="comp-krs-123")

        with patch("psycopg.connect") as mock_connect:
            mock_conn = MagicMock()
            mock_connect.return_value.__enter__.return_value = mock_conn
            pipe.run_sync()

        mock_dispatch.assert_called_once()
        self.assertEqual(mock_dispatch.call_args[0][1], "company.created")
        self.assertEqual(len(mock_dispatch.call_args[0][2]), 1)
        self.assertEqual(mock_dispatch.call_args[0][2][0]["id"], "comp-krs-123")

    def test_28_generate_signature_utility(self):
        """Verifies generate_signature helper with str, bytes, and dict payloads."""
        secret = "whsec_testsecret123"
        ts = 1700000000

        # String payload
        payload_str = '{"event":"test.ping"}'
        sig_str = generate_signature(payload_str, secret, timestamp=ts)
        self.assertTrue(sig_str.startswith(f"t={ts},v1="))

        # Bytes payload
        sig_bytes = generate_signature(payload_str.encode("utf-8"), secret, timestamp=ts)
        self.assertEqual(sig_str, sig_bytes)

        # Dict payload
        payload_dict = {"event": "test.ping"}
        sig_dict = generate_signature(payload_dict, secret, timestamp=ts)
        self.assertTrue(sig_dict.startswith(f"t={ts},v1="))

    @patch("httpx.AsyncClient.post")
    def test_29_direct_webhook_test_with_explicit_and_db_secret(self, mock_post):
        """Verifies POST /api/v1/user/webhook/test uses explicit secret or DB secret for HMAC signature."""
        mock_user = UserProfileResponse(
            id=str(uuid.uuid4()),
            email="developer@example.com",
            full_name="HMAC Developer",
            company_name="HMAC Devs",
            tier="ENTERPRISE",
            rate_limit_per_minute=600,
            monthly_quota=None,
            is_active=True,
            is_email_verified=True,
            is_phone_verified=True,
            created_at=datetime.now(UTC),
            last_sign_in_at=datetime.now(UTC),
            active_keys_count=1,
            active_webhooks_count=1,
            exports_count=0,
        )
        app.dependency_overrides[get_current_user] = lambda: mock_user

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.text = "OK"
        mock_post.return_value = mock_resp

        # 1. Test with explicit secret
        explicit_secret = "whsec_explicit_custom_secret_999"
        res1 = self.client.post(
            "/api/v1/user/webhook/test",
            json={
                "webhook_url": "https://api.hubspot.com/webhook",
                "secret": explicit_secret,
            },
            headers={"Authorization": "Bearer mock_token"},
        )
        self.assertEqual(res1.status_code, status.HTTP_200_OK)
        sent_headers1 = mock_post.call_args[1]["headers"]
        self.assertIn("X-DamData-Signature", sent_headers1)
        sig1 = sent_headers1["X-DamData-Signature"]
        self.assertTrue(sig1.startswith("t="))
        self.assertIn(",v1=", sig1)
        # Parse timestamp and verify HMAC
        ts_part1, _ = sig1.split(",")
        ts1 = int(ts_part1.split("=")[1])
        raw_body1 = mock_post.call_args[1]["content"]
        sent_body1 = raw_body1.decode("utf-8") if isinstance(raw_body1, bytes) else str(raw_body1)
        expected_sig1, _ = compute_webhook_signature(sent_body1, explicit_secret, timestamp=ts1)
        self.assertEqual(sig1, expected_sig1)

        # 2. Test without secret - DB resolves registered secret
        db_secret = "whsec_registered_db_secret_888"
        mock_cursor = AsyncMock()
        mock_cursor.fetchone.return_value = (db_secret,)
        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__aenter__.return_value = mock_cursor

        async def override_db():
            yield mock_conn

        app.dependency_overrides[get_db] = override_db

        res2 = self.client.post(
            "/api/v1/user/webhook/test",
            json={"webhook_url": "https://api.hubspot.com/webhook"},
            headers={"Authorization": "Bearer mock_token"},
        )
        self.assertEqual(res2.status_code, status.HTTP_200_OK)
        sent_headers2 = mock_post.call_args[1]["headers"]
        sig2 = sent_headers2["X-DamData-Signature"]
        ts_part2, _ = sig2.split(",")
        ts2 = int(ts_part2.split("=")[1])
        raw_body2 = mock_post.call_args[1]["content"]
        sent_body2 = raw_body2.decode("utf-8") if isinstance(raw_body2, bytes) else str(raw_body2)
        expected_sig2, _ = compute_webhook_signature(sent_body2, db_secret, timestamp=ts2)
        self.assertEqual(sig2, expected_sig2)

    @patch("pipelines.ceidg_pipeline.dispatch_company_events_sync")
    def test_33_ceidg_pipeline_resilient_to_webhook_error(self, mock_dispatch):
        """Verifies CeidgPipeline does NOT fail when dispatch_company_events_sync raises an error."""
        from clients.ceidg_client import CeidgClient
        from models.ceidg import CeidgRawCompany
        from pipelines.ceidg_pipeline import CeidgPipeline
        from tests.test_ceidg import SAMPLE_CEIDG_JSON

        mock_dispatch.side_effect = RuntimeError("Network timeout connecting to webhook receiver")

        mock_client = MagicMock(spec=CeidgClient)
        mock_raw = CeidgRawCompany(**SAMPLE_CEIDG_JSON)
        mock_client.get_new_companies.return_value = [[mock_raw]]

        pipe = CeidgPipeline(conn_str="host=mock", client=mock_client)
        pipe.create_sync_log = MagicMock(return_value=uuid.uuid4())
        pipe.finish_sync_log = MagicMock()
        pipe.upsert_company = MagicMock(return_value="comp-123")

        with patch("psycopg.connect") as mock_connect:
            mock_conn = MagicMock()
            mock_connect.return_value.__enter__.return_value = mock_conn
            # Must complete without raising exception
            pipe.run_sync()

        mock_dispatch.assert_called_once()
        pipe.finish_sync_log.assert_called_once()
        # Verify sync status is SUCCESS despite webhook failure
        self.assertEqual(pipe.finish_sync_log.call_args[0][2], "SUCCESS")

    @patch("pipelines.krs_pipeline.dispatch_company_events_sync")
    def test_34_krs_pipeline_resilient_to_webhook_error(self, mock_dispatch):
        """Verifies KrsPipeline does NOT fail when dispatch_company_events_sync raises an error."""
        from clients.krs_client import KrsClient
        from models.krs import KrsRawOdpis
        from pipelines.krs_pipeline import KrsPipeline
        from tests.test_krs import SAMPLE_SP_Z_OO_JSON

        mock_dispatch.side_effect = RuntimeError("Webhook endpoint unreachable")

        mock_client = MagicMock(spec=KrsClient)
        mock_odpis = KrsRawOdpis(**SAMPLE_SP_Z_OO_JSON)
        mock_client.get_changed_companies.return_value = [[mock_odpis]]

        pipe = KrsPipeline(conn_str="host=mock")
        pipe.client = mock_client
        pipe.create_sync_log = MagicMock(return_value=uuid.uuid4())
        pipe.finish_sync_log = MagicMock()
        pipe.upsert_company = MagicMock(return_value="comp-krs-123")

        with patch("psycopg.connect") as mock_connect:
            mock_conn = MagicMock()
            mock_connect.return_value.__enter__.return_value = mock_conn
            # Must complete without raising exception
            pipe.run_sync()

        mock_dispatch.assert_called_once()
        pipe.finish_sync_log.assert_called_once()
        # Verify sync status is SUCCESS despite webhook failure
        self.assertEqual(pipe.finish_sync_log.call_args[0][2], "SUCCESS")

    def test_35_create_user_api_key_checks_active_keys_only(self):
        """Verifies creating an API key counts only active keys (is_active = TRUE)."""
        user_id = uuid.uuid4()
        user_profile = UserProfileResponse(
            id=str(user_id),
            email="developer@example.com",
            full_name="Jan Kowalski",
            company_name="Kowalski Tech",
            tier="TRIAL",
            exports_count=0,
            monthly_quota=50,
            has_api_access=True,
            trial_ends_at=None,
            marketing_opt_in=True,
            preferred_language="pl",
            created_at=datetime.now(UTC),
        )
        app.dependency_overrides[get_current_user] = lambda: user_profile

        mock_db = MagicMock()
        mock_db.commit = AsyncMock()
        mock_cursor = AsyncMock()
        mock_db.cursor.return_value.__aenter__.return_value = mock_cursor
        app.dependency_overrides[get_db] = lambda: mock_db

        # 1. When user already has 1 active key (TRIAL allows 1 active key)
        mock_cursor.fetchone.return_value = (1,)
        res = self.client.post("/api/v1/user/keys", json={"name": "Second Key"})
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("maximum allowed active API keys", res.json()["detail"])

        # Check the SQL query executed contains is_active = TRUE
        count_query = mock_cursor.execute.call_args_list[0][0][0]
        self.assertIn("is_active = TRUE", count_query)

        # 2. When active key count is 0 (e.g. previous key was revoked)
        new_key_id = uuid.uuid4()
        now = datetime.now(UTC)
        mock_cursor.fetchone.side_effect = [
            (0,),  # count = 0
            (new_key_id, "New Key", "dam_live_test", "TRIAL", 10, 50, True, now),
        ]
        res_ok = self.client.post("/api/v1/user/keys", json={"name": "New Key"})
        self.assertEqual(res_ok.status_code, status.HTTP_201_CREATED)
        self.assertEqual(res_ok.json()["name"], "New Key")

    def test_36_dashboard_stats_counts_direct_webhooks(self):
        """Verifies GET /api/v1/user/stats counts webhooks belonging directly to user."""
        user_uuid = uuid.uuid4()
        user_profile = UserProfileResponse(
            id=str(user_uuid),
            email="direct_hook_user@example.com",
            full_name="Hook User",
            tier="PRO",
            created_at=datetime.now(UTC),
        )
        app.dependency_overrides[get_current_user] = lambda: user_profile

        mock_db = MagicMock()
        mock_cursor = AsyncMock()
        mock_db.cursor.return_value.__aenter__.return_value = mock_cursor
        app.dependency_overrides[get_db] = lambda: mock_db

        # 1. total companies: 50000
        # 2. today companies: 15
        # 3. api usage logs: 42
        # 4. active webhooks: 3
        # 5. user exports row: (10, "PRO")
        mock_cursor.fetchone.side_effect = [
            (50000,),
            (15,),
            (42,),
            (3,),
            (10, "PRO"),
        ]

        res = self.client.get("/api/v1/user/stats")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        data = res.json()
        self.assertEqual(data["active_companies_total"], 50000)
        self.assertEqual(data["new_companies_today"], 15)
        self.assertEqual(data["api_requests_this_month"], 42)
        self.assertEqual(data["active_webhooks_count"], 3)
        self.assertEqual(data["exports_used"], 10)

        # Check the SQL query for webhooks counts direct user_id
        webhook_query = mock_cursor.execute.call_args_list[3][0][0]
        self.assertIn("w.user_id = %(user_id)s", webhook_query)
        self.assertIn("w.is_active = TRUE", webhook_query)


if __name__ == "__main__":
    unittest.main()
