"""
Integration Tests for Enrichment Pipeline and Multi-contact API Endpoints.
"""

import unittest
from unittest.mock import AsyncMock, MagicMock, patch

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
        self.assertIn(
            "confidence_score = GREATEST(company_contacts.confidence_score, EXCLUDED.confidence_score)", executed_sql
        )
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

    async def test_01b_upsert_contact_async_mocked(self):
        """Verifies async idempotent SQL execution with GREATEST confidence_score."""
        mock_cursor = AsyncMock()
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
        await self.pipeline.upsert_contact_async(mock_cursor, contact)
        self.assertEqual(mock_cursor.execute.call_count, 1)
        executed_sql = mock_cursor.execute.call_args[0][0]
        self.assertIn(
            "confidence_score = GREATEST(company_contacts.confidence_score, EXCLUDED.confidence_score)", executed_sql
        )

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

    def test_04_get_companies_to_enrich_sync(self):
        """Verifies sync get_companies_to_enrich query and row structure."""
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        mock_cur.fetchall.return_value = [
            (
                "11111111-1111-1111-1111-111111111111",
                "TEST SP. Z O.O.",
                "5252812345",
                "PL",
                "Warszawa",
                "https://test.pl",
            )
        ]

        items = self.pipeline.get_companies_to_enrich(mock_conn, limit=10)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["name"], "TEST SP. Z O.O.")
        self.assertEqual(items[0]["city"], "Warszawa")
        self.assertEqual(items[0]["website_hint"], "https://test.pl")
        self.assertEqual(items[0]["tax_id"], "5252812345")

    def test_05_get_companies_to_enrich_async(self):
        """Verifies async get_companies_to_enrich_async row parsing."""
        import asyncio

        async def _test():
            mock_conn = MagicMock()
            mock_cur = AsyncMock()
            mock_conn.cursor.return_value.__aenter__.return_value = mock_cur
            mock_cur.fetchall.return_value = [
                (
                    "22222222-2222-2222-2222-222222222222",
                    "ASYNC SP. Z O.O.",
                    "1234567890",
                    "PL",
                    "Kraków",
                    None,
                )
            ]
            items = await self.pipeline.get_companies_to_enrich_async(mock_conn, limit=5)
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0]["name"], "ASYNC SP. Z O.O.")
            self.assertEqual(items[0]["city"], "Kraków")
            self.assertIsNone(items[0]["website_hint"])

        asyncio.run(_test())

    @patch("psycopg.AsyncConnection.connect")
    def test_06_run_batch_enrichment_mocked(self, mock_connect):
        """Verifies run_batch_enrichment orchestrates concurrent enrichment."""
        import asyncio

        mock_main_conn = AsyncMock()
        mock_comp_conn = AsyncMock()
        mock_connect.return_value.__aenter__.side_effect = [
            mock_main_conn,
            mock_comp_conn,
            mock_comp_conn,
        ]

        fake_companies = [
            {
                "company_id": "c-1",
                "name": "Firma 1",
                "tax_id": "1111111111",
                "country_code": "PL",
                "city": "Poznań",
                "website_hint": None,
            },
            {
                "company_id": "c-2",
                "name": "Firma 2",
                "tax_id": "2222222222",
                "country_code": "PL",
                "city": "Wrocław",
                "website_hint": "https://firma2.pl",
            },
        ]

        with patch.object(self.pipeline, "get_companies_to_enrich_async", new_callable=AsyncMock) as mock_get:
            mock_get.return_value = fake_companies
            with patch.object(self.pipeline, "enrich_company_online", new_callable=AsyncMock) as mock_enrich:
                mock_enrich.side_effect = [
                    {
                        "status": "ENRICHED",
                        "website": "https://firma1.pl",
                        "emails": [{"value": "a@f1.pl"}],
                        "phones": [{"value": "+48600100200"}],
                    },
                    {
                        "status": "NOT_FOUND",
                        "website": None,
                        "emails": [],
                        "phones": [],
                    },
                ]

                stats = asyncio.run(self.pipeline.run_batch_enrichment(limit=2, concurrency=2))

                self.assertEqual(stats["processed"], 2)
                self.assertEqual(stats["enriched"], 1)
                self.assertEqual(stats["not_found"], 1)
                self.assertEqual(stats["websites_found"], 1)
                self.assertEqual(stats["emails_found"], 1)
                self.assertEqual(stats["phones_found"], 1)
                self.assertEqual(mock_enrich.call_count, 2)

    @patch.object(EnrichmentPipeline, "run_batch_enrichment", new_callable=AsyncMock)
    def test_07_run_sync_batch(self, mock_run_batch):
        """Verifies run_sync_batch runs asyncio event loop wrapper."""
        mock_run_batch.return_value = {"processed": 5, "enriched": 3}
        stats = self.pipeline.run_sync_batch(limit=5, concurrency=2)
        self.assertEqual(stats["processed"], 5)
        self.assertEqual(stats["enriched"], 3)
        mock_run_batch.assert_called_once_with(limit=5, concurrency=2, days_max=14)


if __name__ == "__main__":
    unittest.main()
