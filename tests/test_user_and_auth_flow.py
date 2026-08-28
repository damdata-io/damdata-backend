"""
Unit & Integration Tests for User Authentication Flow, Dual-Token Rotation, and Customer Dashboard.
"""

import secrets
import unittest
from datetime import UTC, datetime

from fastapi import status
from fastapi.testclient import TestClient

from api.main import app
from tests.test_integration_db import is_postgres_available


class TestUserAuthAndDashboardFlow(unittest.TestCase):
    """Test suite verifying customer onboarding, JWT rotation, and user-scoped resource management."""

    @classmethod
    def setUpClass(cls):
        if not is_postgres_available():
            raise unittest.SkipTest("PostgreSQL at 127.0.0.1:5432 is not reachable. Skipping auth integration tests.")

    def setUp(self):
        self.test_client_ctx = TestClient(app, raise_server_exceptions=True)
        self.client = self.test_client_ctx.__enter__()
        self.test_email = f"leadgen_{int(datetime.now(UTC).timestamp())}_{secrets.token_hex(4)}@example.com"
        self.test_password = "SecureB2BPassword123!"
        self.test_name = "Jan Kowalski"
        self.test_company = "Kowalski POS Solutions Sp. z o.o."

    def tearDown(self):
        self.test_client_ctx.__exit__(None, None, None)

    def test_01_register_user_creates_trial_and_api_key(self):
        """Verifies registering a user creates trial account, API key, and returns tokens."""
        resp = self.client.post(
            "/api/v1/auth/register",
            json={
                "email": self.test_email,
                "password": self.test_password,
                "full_name": self.test_name,
                "company_name": self.test_company,
            },
        )
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        data = resp.json()

        self.assertIn("access_token", data)
        self.assertIn("refresh_token", data)
        self.assertTrue(data["refresh_token"].startswith("dam_refresh_"))
        self.assertIsNotNone(data["initial_api_key"])
        self.assertTrue(data["initial_api_key"].startswith("dam_live_"))

        user = data["user"]
        self.assertEqual(user["email"], self.test_email)
        self.assertEqual(user["full_name"], self.test_name)
        self.assertEqual(user["tier"], "TRIAL")

    def test_02_register_duplicate_email_returns_409(self):
        """Verifies duplicate registration with same email returns 409 Conflict."""
        # 1st registration
        resp1 = self.client.post(
            "/api/v1/auth/register",
            json={
                "email": self.test_email,
                "password": self.test_password,
                "full_name": self.test_name,
            },
        )
        self.assertEqual(resp1.status_code, status.HTTP_201_CREATED)

        # 2nd attempt with same email
        resp2 = self.client.post(
            "/api/v1/auth/register",
            json={
                "email": self.test_email,
                "password": "AnotherPassword456!",
                "full_name": "Another Name",
            },
        )
        self.assertEqual(resp2.status_code, status.HTTP_409_CONFLICT)

    def test_03_login_success_and_invalid_password(self):
        """Verifies user login with valid and invalid credentials."""
        # Register user
        reg_resp = self.client.post(
            "/api/v1/auth/register",
            json={
                "email": self.test_email,
                "password": self.test_password,
                "full_name": self.test_name,
            },
        )
        self.assertEqual(reg_resp.status_code, status.HTTP_201_CREATED)

        # Login with wrong password -> 401
        bad_login = self.client.post(
            "/api/v1/auth/login",
            json={"email": self.test_email, "password": "WrongPassword!"},
        )
        self.assertEqual(bad_login.status_code, status.HTTP_401_UNAUTHORIZED)

        # Login with valid password -> 200
        good_login = self.client.post(
            "/api/v1/auth/login",
            json={"email": self.test_email, "password": self.test_password},
        )
        self.assertEqual(good_login.status_code, status.HTTP_200_OK)
        login_data = good_login.json()
        self.assertIn("access_token", login_data)
        self.assertIn("refresh_token", login_data)

    def test_04_refresh_token_rotation(self):
        """Verifies silent token refresh rotates refresh_token and issues fresh access_token."""
        reg_resp = self.client.post(
            "/api/v1/auth/register",
            json={
                "email": self.test_email,
                "password": self.test_password,
                "full_name": self.test_name,
            },
        )
        initial_refresh = reg_resp.json()["refresh_token"]

        # Call /auth/refresh
        ref_resp = self.client.post(
            "/api/v1/auth/refresh",
            json={"refresh_token": initial_refresh},
        )
        self.assertEqual(ref_resp.status_code, status.HTTP_200_OK)
        ref_data = ref_resp.json()
        new_refresh = ref_data["refresh_token"]

        self.assertNotEqual(initial_refresh, new_refresh)

        # Old refresh token should now be invalidated
        old_attempt = self.client.post(
            "/api/v1/auth/refresh",
            json={"refresh_token": initial_refresh},
        )
        self.assertEqual(old_attempt.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_05_authenticated_me_and_dashboard_stats(self):
        """Verifies accessing /auth/user-profile and /user/stats using Bearer JWT token."""
        reg_resp = self.client.post(
            "/api/v1/auth/register",
            json={
                "email": self.test_email,
                "password": self.test_password,
                "full_name": self.test_name,
            },
        )
        access_token = reg_resp.json()["access_token"]
        auth_header = {"Authorization": f"Bearer {access_token}"}

        # Check /auth/user-profile
        me_resp = self.client.get("/api/v1/auth/user-profile", headers=auth_header)
        self.assertEqual(me_resp.status_code, status.HTTP_200_OK)
        me_data = me_resp.json()
        self.assertEqual(me_data["email"], self.test_email)

        # Check /user/stats
        stats_resp = self.client.get("/api/v1/user/stats", headers=auth_header)
        self.assertEqual(stats_resp.status_code, status.HTTP_200_OK)
        stats_data = stats_resp.json()
        self.assertIn("active_companies_total", stats_data)
        self.assertIn("exports_used", stats_data)

    def test_06_user_keys_management(self):
        """Verifies listing and creating user API keys."""
        reg_resp = self.client.post(
            "/api/v1/auth/register",
            json={
                "email": self.test_email,
                "password": self.test_password,
                "full_name": self.test_name,
            },
        )
        access_token = reg_resp.json()["access_token"]
        auth_header = {"Authorization": f"Bearer {access_token}"}

        # List keys
        keys_resp = self.client.get("/api/v1/user/keys", headers=auth_header)
        self.assertEqual(keys_resp.status_code, status.HTTP_200_OK)
        keys_list = keys_resp.json()
        self.assertEqual(len(keys_list), 1)  # Default primary key
        self.assertEqual(keys_list[0]["name"], "Default Primary Key")
