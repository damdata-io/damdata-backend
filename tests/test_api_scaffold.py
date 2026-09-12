"""
Unit and Integration Tests for FastAPI Application Scaffold, Healthcheck & v1 Router.
"""

import unittest
from datetime import datetime
from unittest.mock import patch

from fastapi.testclient import TestClient

from api.config import Settings, get_settings
from api.main import app


class TestApiScaffold(unittest.TestCase):
    """Test suite for FastAPI scaffold, settings, healthcheck, and routing."""

    def setUp(self):
        self.client = TestClient(app, raise_server_exceptions=False)

    def test_01_root_redirects_to_docs(self):
        """Verifies root path / redirects to Swagger documentation /docs."""
        response = self.client.get("/", follow_redirects=False)
        self.assertEqual(response.status_code, 307)
        self.assertEqual(response.headers["location"], "/docs")

    def test_02_openapi_json_available(self):
        """Verifies OpenAPI schema is accessible and contains application metadata."""
        response = self.client.get("/openapi.json")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIn("openapi", data)
        self.assertEqual(data["info"]["title"], "DamData CEE Company Intelligence API")
        self.assertEqual(data["info"]["version"], "1.0.0")

    def test_03_api_v1_root_endpoint(self):
        """Verifies /api/v1/ base router index returns correct metadata."""
        response = self.client.get("/api/v1/")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIn("message", data)
        self.assertEqual(data["version"], "1.0.0")
        self.assertIn("endpoints", data)
        self.assertEqual(data["endpoints"]["health"], "/healthz")
        self.assertEqual(data["endpoints"]["auth"], "/api/v1/auth")
        self.assertEqual(data["endpoints"]["billing"], "/api/v1/billing")
        self.assertEqual(data["endpoints"]["alerts"], "/api/v1/alerts")
        self.assertEqual(data["endpoints"]["support"], "/api/v1/support")
        self.assertEqual(data["endpoints"]["newsletter"], "/api/v1/newsletter")

    @patch("api.routes.health.check_db_health")
    def test_04_healthz_healthy_db(self, mock_check_db):
        """Verifies /healthz returns 200 and healthy status when DB responds."""
        mock_check_db.return_value = (True, 3.45, None)

        response = self.client.get("/healthz")
        self.assertEqual(response.status_code, 200)
        data = response.json()

        self.assertEqual(data["status"], "healthy")
        self.assertEqual(data["app"], "DamData CEE Company Intelligence API")
        self.assertEqual(data["database"]["status"], "connected")
        self.assertEqual(data["database"]["latency_ms"], 3.45)
        self.assertIsNone(data["database"]["error"])
        # Validate timestamp parseable
        self.assertIsInstance(datetime.fromisoformat(data["timestamp"].replace("Z", "+00:00")), datetime)

    @patch("api.routes.health.check_db_health")
    def test_05_healthz_degraded_db(self, mock_check_db):
        """Verifies /healthz returns 503 and degraded status when DB is down."""
        mock_check_db.return_value = (False, 10.0, "Connection refused")

        response = self.client.get("/healthz")
        self.assertEqual(response.status_code, 503)
        data = response.json()

        self.assertEqual(data["status"], "degraded")
        self.assertEqual(data["database"]["status"], "disconnected")
        self.assertEqual(data["database"]["error"], "Connection refused")

    def test_06_pydantic_settings_defaults(self):
        """Verifies pydantic-settings reads default values and constructs connection string."""
        settings = Settings()
        self.assertEqual(settings.PROJECT_NAME, "DamData CEE Company Intelligence API")
        self.assertEqual(settings.API_V1_STR, "/api/v1")
        self.assertIn("host=", settings.database_conn_str)
        self.assertIn("dbname=", settings.database_conn_str)

        cached_settings = get_settings()
        self.assertIs(settings.PROJECT_NAME, cached_settings.PROJECT_NAME)

    def test_07_security_headers_and_hsts(self):
        """Verifies that API responses include HSTS, X-Content-Type-Options, and frame protection."""
        response = self.client.get("/api/v1/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Strict-Transport-Security", response.headers)
        self.assertIn("max-age=31536000", response.headers["Strict-Transport-Security"])
        self.assertEqual(response.headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(response.headers.get("X-Frame-Options"), "DENY")
        self.assertEqual(response.headers.get("Referrer-Policy"), "strict-origin-when-cross-origin")

    def test_08_security_txt_endpoint(self):
        """Verifies that /.well-known/security.txt and /security.txt return RFC 9116 text."""
        res1 = self.client.get("/.well-known/security.txt")
        self.assertEqual(res1.status_code, 200)
        self.assertIn("Contact: mailto:security@damdata.io", res1.text)
        self.assertIn("text/plain", res1.headers["content-type"])

        res2 = self.client.get("/security.txt")
        self.assertEqual(res2.status_code, 200)
        self.assertIn("Expires:", res2.text)

    def test_09_internal_and_admin_openapi_and_docs_basic_auth(self):
        """Verifies internal/admin OpenAPI schema and Swagger UI endpoints are protected by HTTP Basic Auth."""
        settings = get_settings()
        admin_auth = (settings.DOCS_ADMIN_USER, settings.DOCS_ADMIN_PASSWORD)

        # 1. Access without auth returns 401 Unauthorized with WWW-Authenticate header
        res_unauth = self.client.get("/internal/openapi.json")
        self.assertEqual(res_unauth.status_code, 401)
        self.assertIn("WWW-Authenticate", res_unauth.headers)
        self.assertIn("Basic", res_unauth.headers["WWW-Authenticate"])

        res_docs_unauth = self.client.get("/admin/docs")
        self.assertEqual(res_docs_unauth.status_code, 401)

        # 2. Access with invalid auth returns 401 Unauthorized
        res_bad_auth = self.client.get("/internal/openapi.json", auth=("wrong_user", "wrong_pass"))
        self.assertEqual(res_bad_auth.status_code, 401)

        # 3. Internal OpenAPI schema contains all internal endpoints with valid Basic Auth
        res_internal = self.client.get("/internal/openapi.json", auth=admin_auth)
        self.assertEqual(res_internal.status_code, 200)
        internal_data = res_internal.json()
        self.assertIn("openapi", internal_data)
        self.assertIn("/api/v1/auth/login", internal_data["paths"])
        self.assertIn("/api/v1/billing/checkout", internal_data["paths"])
        self.assertIn("/api/v1/user/reset-exports", internal_data["paths"])
        self.assertIn("/api/v1/companies", internal_data["paths"])
        self.assertGreater(len(internal_data["paths"]), 30)

        # 4. Admin alias returns identical schema with valid Basic Auth
        res_admin = self.client.get("/admin/openapi.json", auth=admin_auth)
        self.assertEqual(res_admin.status_code, 200)
        self.assertEqual(len(res_admin.json()["paths"]), len(internal_data["paths"]))

        # 5. Public schema does NOT expose internal SaaS auth/admin endpoints (and does not require Basic Auth)
        res_pub = self.client.get("/openapi.json")
        self.assertEqual(res_pub.status_code, 200)
        pub_data = res_pub.json()
        self.assertNotIn("/api/v1/auth/login", pub_data["paths"])
        self.assertNotIn("/api/v1/billing/checkout", pub_data["paths"])
        self.assertNotIn("/api/v1/user/reset-exports", pub_data["paths"])
        self.assertIn("/api/v1/companies", pub_data["paths"])
        self.assertIn("/api/v1/leads", pub_data["paths"])

        # 6. Interactive HTML documentation pages respond 200 OK with valid Basic Auth
        res_internal_docs = self.client.get("/internal/docs", auth=admin_auth)
        self.assertEqual(res_internal_docs.status_code, 200)
        self.assertIn("swagger-ui", res_internal_docs.text)

        res_admin_docs = self.client.get("/admin/docs", auth=admin_auth)
        self.assertEqual(res_admin_docs.status_code, 200)
        self.assertIn("swagger-ui", res_admin_docs.text)

        res_internal_redoc = self.client.get("/internal/redoc", auth=admin_auth)
        self.assertEqual(res_internal_redoc.status_code, 200)
        self.assertIn("redoc", res_internal_redoc.text)

    def test_12_cors_allowed_origin(self):
        """Verifies trusted origin receives valid CORS headers with credentials enabled."""
        headers = {
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "GET",
        }
        response = self.client.options("/api/v1/", headers=headers)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers.get("access-control-allow-origin"), "http://localhost:3000")
        self.assertEqual(response.headers.get("access-control-allow-credentials"), "true")

    def test_13_cors_untrusted_origin_rejected(self):
        """Verifies untrusted origin does NOT receive access-control-allow-origin header."""
        headers = {
            "Origin": "https://malicious-attacker.com",
            "Access-Control-Request-Method": "GET",
        }
        response = self.client.options("/api/v1/", headers=headers)
        self.assertNotIn("access-control-allow-origin", response.headers)

    def test_14_cors_wildcard_not_present_in_settings(self):
        """Verifies wildcard * is never allowed in CORS_ORIGINS settings."""
        settings = get_settings()
        self.assertNotIn("*", settings.CORS_ORIGINS)

    def test_15_environment_settings_and_helpers(self):
        """Verifies ENVIRONMENT validation, helper flags (is_production, is_development) and dev-api CORS."""
        dev_settings = Settings(ENVIRONMENT="development")
        self.assertTrue(dev_settings.is_development)
        self.assertFalse(dev_settings.is_production)
        self.assertFalse(dev_settings.is_staging)

        prod_settings = Settings(ENVIRONMENT="production")
        self.assertTrue(prod_settings.is_production)
        self.assertFalse(prod_settings.is_development)

        staging_settings = Settings(ENVIRONMENT="staging")
        self.assertTrue(staging_settings.is_staging)
        self.assertFalse(staging_settings.is_production)

        # Invalid environment raises ValueError
        with self.assertRaises(ValueError):
            Settings(ENVIRONMENT="invalid_env")

        # CORS origins include dev.damdata.io and workers.dev
        self.assertIn("https://dev.damdata.io", dev_settings.CORS_ORIGINS)
        self.assertIn("https://damdata-web.koloseki2002.workers.dev", dev_settings.CORS_ORIGINS)


if __name__ == "__main__":
    unittest.main()
