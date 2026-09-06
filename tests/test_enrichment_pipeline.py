"""
Integration Tests for Enrichment Pipeline and Multi-contact API Endpoints.
"""

import unittest
from unittest.mock import AsyncMock, MagicMock

from fastapi.testclient import TestClient

from api.database import get_db
from api.dependencies import get_optional_auth_or_guest, verify_api_key
from api.main import app
from api.schemas.auth import ApiKeyRecord
from models.common import CompanyContactCreate, CompanySocialCreate
from pipelines.enrichment_pipeline import EnrichmentPipeline


class TestEnrichmentPipeline(unittest.TestCase):
    """Test suite for EnrichmentPipeline and multi-contact API responses."""

    def setUp(self):
        self.client = TestClient(app)
        self.pipeline = EnrichmentPipeline()

    def test_01_upsert_contact_and_social_mocked(self):
        """Verifies idempotent SQL execution for contacts and socials."""
        mock_cursor = MagicMock()

        # 1. Upsert Contact
        contact = CompanyContactCreate(
            company_id="11111111-1111-1111-1111-111111111111",
            contact_type="EMAIL",
            value="biuro@novatech.pl",
            label="Główny / Biuro",
            source="WEBSITE_CRAWLER",
            is_verified=True,
            is_primary=True,
            is_custom_domain=True,
            confidence_score=0.95,
        )
        self.pipeline.upsert_contact(mock_cursor, contact)
        self.assertEqual(mock_cursor.execute.call_count, 1)
        executed_sql, params = mock_cursor.execute.call_args[0]
        self.assertIn("ON CONFLICT (company_id, contact_type, value) DO UPDATE", executed_sql)
        self.assertEqual(params["value"], "biuro@novatech.pl")

        # 2. Upsert Social
        social = CompanySocialCreate(
            company_id="11111111-1111-1111-1111-111111111111",
            platform="LINKEDIN",
            profile_url="https://linkedin.com/company/novatech",
            handle="novatech",
        )
        self.pipeline.upsert_social(mock_cursor, social)
        self.assertEqual(mock_cursor.execute.call_count, 2)
        executed_social_sql, social_params = mock_cursor.execute.call_args[0]
        self.assertIn("ON CONFLICT (company_id, platform, profile_url) DO NOTHING", executed_social_sql)
        self.assertEqual(social_params["platform"], "LINKEDIN")

    def test_02_enrich_from_raw_payload(self):
        """Verifies extracting contacts directly from CEIDG / KRS raw payloads."""
        mock_cursor = MagicMock()
        raw_ceidg = {
            "email": "kontakt@jan-bud.pl",
            "telefon": "+48 601 234 567",
            "stronaWww": "www.jan-bud.pl",
        }

        saved = self.pipeline.enrich_from_raw_payload(
            mock_cursor,
            company_id="22222222-2222-2222-2222-222222222222",
            raw_dict=raw_ceidg,
            source="CEIDG",
        )
        self.assertEqual(saved, 3)
        self.assertEqual(mock_cursor.execute.call_count, 3)

    def test_03_get_company_contacts_and_socials_api(self):
        """Verifies /api/v1/companies/{tax_id}/contacts and /socials endpoints."""
        mock_db = MagicMock()
        mock_cursor = AsyncMock()
        mock_db.cursor.return_value.__aenter__.return_value = mock_cursor

        # Mock company row
        mock_cursor.fetchone.side_effect = [
            (
                "33333333-3333-3333-3333-333333333333",
                "PL",
                "5252812345",
                "142857000",
                "0000123456",
                "NOVA TECH SP. Z O.O.",
                "LLC",
                "ACTIVE",
                "2026-01-15",
                "2026-01-15",
                "biuro@novatech.pl",
                "+48225001234",
                "https://novatech.pl",
                "2026-01-15T10:00:00Z",
                "2026-01-15T10:00:00Z",
                {},
            ),
            # addresses
            None,
            # vat
            None,
            # contacts
            None,
            # socials
            None,
            # enrichment
            None,
        ]

        mock_cursor.fetchall.side_effect = [
            # addresses
            [],
            # industries
            [("62.01.Z", "Działalność związana z oprogramowaniem", True)],
            # contacts
            [
                ("EMAIL", "biuro@novatech.pl", "Główny / Biuro", "WEBSITE_CRAWLER", True, True, True, 0.95),
                ("MOBILE", "+48601234567", "Komórkowy / Sprzedaż", "WEBSITE_CRAWLER", True, True, True, 0.90),
            ],
            # socials
            [
                ("LINKEDIN", "https://linkedin.com/company/novatech", "novatech"),
                ("FACEBOOK", "https://facebook.com/novatechpl", "novatechpl"),
            ],
        ]

        import uuid
        from datetime import UTC, datetime

        app.dependency_overrides[get_db] = lambda: mock_db
        test_key = ApiKeyRecord(
            id=uuid.uuid4(),
            user_id=uuid.uuid4(),
            name="Test Key",
            prefix="dam_live_test",
            key_hash="hash",
            tier="PRO",
            rate_limit_per_minute=120,
            is_active=True,
            created_at=datetime.now(UTC),
        )
        app.dependency_overrides[verify_api_key] = lambda: test_key
        app.dependency_overrides[get_optional_auth_or_guest] = lambda: test_key

        # 1. Test GET /companies/5252812345
        resp = self.client.get("/api/v1/companies/5252812345")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["name"], "NOVA TECH SP. Z O.O.")
        self.assertEqual(len(data["contacts"]), 2)
        self.assertEqual(data["contacts"][0]["value"], "biuro@novatech.pl")
        self.assertEqual(len(data["socials"]), 2)
        self.assertEqual(data["socials"][0]["platform"], "LINKEDIN")


if __name__ == "__main__":
    unittest.main()
