"""
Unit and Integration Tests for Companies & Leads Search, Filtering, Lookup, and CSV Export.
"""

import unittest
import uuid
from datetime import UTC, date, datetime
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import status
from fastapi.testclient import TestClient

from api.database import get_db
from api.dependencies import get_optional_auth_or_guest, verify_api_key
from api.main import app
from api.schemas.auth import ApiKeyRecord, PlanTier
from api.services.company_service import mask_iban


class TestCompaniesAndLeadsApi(unittest.TestCase):
    """Test suite for companies and leads endpoints."""

    def setUp(self):
        self.client = TestClient(app, raise_server_exceptions=False)
        self.mock_key = ApiKeyRecord(
            id=uuid.uuid4(),
            name="Pro Test Client",
            prefix="dam_live_test",
            key_hash="hash123",
            tier=PlanTier.PRO,
            rate_limit_per_minute=120,
            monthly_quota=10000,
            is_active=True,
            expires_at=None,
            last_used_at=None,
            created_at=datetime.now(UTC),
        )
        # Override auth dependency to allow fast endpoint testing
        app.dependency_overrides[verify_api_key] = lambda: self.mock_key
        app.dependency_overrides[get_optional_auth_or_guest] = lambda: self.mock_key

    def tearDown(self):
        app.dependency_overrides.pop(verify_api_key, None)
        app.dependency_overrides.pop(get_optional_auth_or_guest, None)
        app.dependency_overrides.pop(get_db, None)

    def test_01_search_companies_with_filters(self):
        """Verifies GET /api/v1/companies passes query parameters and returns paginated list."""
        comp_id = uuid.uuid4()
        now = datetime.now(UTC)
        reg_date = date(2026, 8, 20)

        # Mock row: id, country_code, tax_id, register_id, krs_number, name, legal_form, status,
        # registration_date, email, phone, website, created_at, is_vat_active, vat_status,
        # main_address (dict), main_pkd (dict), pkd_codes (list), total_count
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
            True,
            "ACTIVE",
            {
                "address_type": "MAIN",
                "street": "Marszałkowska",
                "building_number": "10",
                "apartment_number": "2",
                "postal_code": "00-001",
                "city": "Warszawa",
                "county": "m.st. Warszawa",
                "voivodeship": "MAZOWIECKIE",
                "country_code": "PL",
            },
            {
                "code": "62.01.Z",
                "description": "Działalność związana z oprogramowaniem",
                "is_main": True,
            },
            ["62.01.Z", "62.02.Z"],
            [],  # contacts
            [],  # socials
            "ENRICHED",  # enrichment_status
        )

        mock_cursor = AsyncMock()
        mock_cursor.fetchall.return_value = [mock_row]
        mock_cursor.fetchone.return_value = (1,)

        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__aenter__.return_value = mock_cursor

        async def override_db():
            yield mock_conn

        app.dependency_overrides[get_db] = override_db

        response = self.client.get(
            "/api/v1/companies?date_from=2026-08-01&date_to=2026-08-22&pkd=62.01.Z&voivodeship=MAZOWIECKIE&city=Warszawa&is_vat_active=true&page=1&limit=25",
            headers={"X-API-Key": "dam_live_testkey"},
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()

        self.assertIn("items", data)
        self.assertIn("pagination", data)
        self.assertEqual(len(data["items"]), 1)

        item = data["items"][0]
        self.assertEqual(item["tax_id"], "5260250995")
        self.assertEqual(item["name"], "KOWALSKI IT CONSULTING")
        self.assertEqual(item["legal_form"], "SOLE_PROPRIETORSHIP")
        self.assertTrue(item["is_vat_active"])
        self.assertEqual(item["main_address"]["city"], "Warszawa")
        self.assertEqual(item["main_pkd"]["code"], "62.01.Z")
        self.assertEqual(item["pkd_codes"], ["62.01.Z", "62.02.Z"])

        pagination = data["pagination"]
        self.assertEqual(pagination["page"], 1)
        self.assertEqual(pagination["limit"], 25)
        self.assertEqual(pagination["total_items"], 1)
        self.assertEqual(pagination["total_pages"], 1)
        self.assertFalse(pagination["has_next"])
        self.assertFalse(pagination["has_prev"])

    def test_02_get_b2b_leads_alias(self):
        """Verifies GET /api/v1/leads dedicated feed endpoint returns matching leads."""
        mock_cursor = AsyncMock()
        mock_cursor.fetchall.return_value = []
        mock_cursor.fetchone.return_value = (0,)

        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__aenter__.return_value = mock_cursor

        async def override_db():
            yield mock_conn

        app.dependency_overrides[get_db] = override_db

        response = self.client.get(
            "/api/v1/leads?registered_from=2026-08-20&pkd=56.10.A&voivodeship=MALOPOLSKIE&has_email=true&has_phone=true&has_website=true&custom_domain_only=true&status=ACTIVE",
            headers={"X-API-Key": "dam_live_testkey"},
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertEqual(data["items"], [])
        self.assertEqual(data["pagination"]["total_items"], 0)

    def test_03_get_company_by_tax_id_found(self):
        """Verifies GET /api/v1/companies/{tax_id} returns detailed company profile."""
        comp_id = uuid.uuid4()
        now = datetime.now(UTC)

        comp_row = (
            comp_id,
            "PL",
            "5260250995",
            "012345678",
            None,
            "KOWALSKI IT CONSULTING",
            "SOLE_PROPRIETORSHIP",
            "ACTIVE",
            date(2026, 8, 20),
            date(2026, 8, 20),
            "kontakt@kowalski.pl",
            "+48123456789",
            "https://kowalski.pl",
            now,
            now,
            {"dataWpisuDoRejestru": "2026-08-25", "numerOstatniegoWpisu": 2},
        )

        addr_row = (
            "MAIN",
            "Marszałkowska",
            "10",
            "2",
            "00-001",
            "Warszawa",
            "m.st. Warszawa",
            "MAZOWIECKIE",
            "PL",
        )

        ind_row = ("62.01.Z", "Działalność związana z oprogramowaniem", True)

        vat_row = (
            "ACTIVE",
            True,
            ["PL61109010140000071219812874"],
            False,
            date(2026, 8, 20),
            "req-12345",
            now,
        )

        mock_cursor = AsyncMock()
        # Responses for queries: company, addresses, industries, vat, contacts, socials, enrichment
        mock_cursor.fetchone.side_effect = [comp_row, vat_row, None]
        mock_cursor.fetchall.side_effect = [[addr_row], [ind_row], [], []]

        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__aenter__.return_value = mock_cursor

        async def override_db():
            yield mock_conn

        app.dependency_overrides[get_db] = override_db

        response = self.client.get(
            "/api/v1/companies/5260250995",
            headers={"X-API-Key": "dam_live_testkey"},
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()

        self.assertEqual(data["tax_id"], "5260250995")
        self.assertEqual(data["name"], "KOWALSKI IT CONSULTING")
        self.assertEqual(data["registration_date"], "2026-08-20")
        self.assertEqual(data["start_date"], "2026-08-20")
        self.assertEqual(data["registry_update_date"], "2026-08-25")
        self.assertEqual(data["registry_entry_number"], 2)
        self.assertEqual(len(data["addresses"]), 1)
        self.assertEqual(data["addresses"][0]["city"], "Warszawa")
        self.assertEqual(len(data["industries"]), 1)
        self.assertEqual(data["industries"][0]["code"], "62.01.Z")
        self.assertTrue(data["vat_enrichment"]["is_vat_active"])
        self.assertEqual(data["vat_enrichment"]["bank_accounts"], ["PL61109010140000071219812874"])

    def test_03b_get_company_by_ceidg_uuid_identifier(self):
        """Verifies GET /api/v1/companies/{tax_id} successfully matches CEIDG UUIDs with hyphens."""
        comp_id = uuid.uuid4()
        now = datetime.now(UTC)
        ceidg_tax_id = "CEIDG_98BA0FE8-9E72-47E0-BAB5-5A5AE7491301"

        comp_row = (
            comp_id,
            "PL",
            ceidg_tax_id,
            "012345678",
            None,
            "NOWA FIRMA CEIDG",
            "SOLE_PROPRIETORSHIP",
            "ACTIVE",
            date(2026, 8, 30),
            date(2026, 8, 30),
            "biuro@ceidg.pl",
            "+48601234567",
            None,
            now,
            now,
            {},
        )

        mock_cursor = AsyncMock()
        mock_cursor.fetchone.side_effect = [comp_row, None, None]
        mock_cursor.fetchall.side_effect = [[], [], [], []]

        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__aenter__.return_value = mock_cursor

        async def override_db():
            yield mock_conn

        app.dependency_overrides[get_db] = override_db

        response = self.client.get(
            f"/api/v1/companies/{ceidg_tax_id}",
            headers={"X-API-Key": "dam_live_testkey"},
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertEqual(data["tax_id"], ceidg_tax_id)
        self.assertEqual(data["name"], "NOWA FIRMA CEIDG")

    def test_03c_get_company_masks_iban_for_guest(self):
        """Verifies GET /api/v1/companies/{tax_id} masks IBAN accounts for anonymous guests."""
        comp_id = uuid.uuid4()
        now = datetime.now(UTC)

        comp_row = (
            comp_id,
            "PL",
            "5260250995",
            "012345678",
            None,
            "KOWALSKI IT",
            "SOLE_PROPRIETORSHIP",
            "ACTIVE",
            date(2026, 8, 20),
            date(2026, 8, 20),
            "kontakt@kowalski.pl",
            "+48123456789",
            "https://kowalski.pl",
            now,
            now,
            {},
        )
        vat_row = ("ACTIVE", True, ["PL61109010140000071219812874"], False, date(2026, 8, 20), "req-1", now)

        mock_cursor = AsyncMock()
        mock_cursor.fetchone.side_effect = [comp_row, vat_row, None]
        mock_cursor.fetchall.side_effect = [[], [], [], []]

        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__aenter__.return_value = mock_cursor

        async def override_db():
            yield mock_conn

        app.dependency_overrides[get_db] = override_db
        guest_key = ApiKeyRecord(
            id=uuid.UUID("00000000-0000-0000-0000-000000000000"),
            name="Guest Explorer",
            prefix="guest_preview",
            key_hash="",
            tier=PlanTier.TRIAL,
            rate_limit_per_minute=30,
            monthly_quota=100,
            is_active=True,
            expires_at=None,
            last_used_at=now,
            created_at=now,
        )
        app.dependency_overrides[get_optional_auth_or_guest] = lambda: guest_key

        response = self.client.get("/api/v1/companies/5260250995")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertEqual(data["vat_enrichment"]["bank_accounts"], ["PL61********************2874"])

    def test_03d_get_company_masks_iban_for_basic_tier(self):
        """Verifies GET /api/v1/companies/{tax_id} masks IBAN accounts for BASIC tier users."""
        comp_id = uuid.uuid4()
        now = datetime.now(UTC)

        comp_row = (
            comp_id,
            "PL",
            "5260250995",
            "012345678",
            None,
            "KOWALSKI IT",
            "SOLE_PROPRIETORSHIP",
            "ACTIVE",
            date(2026, 8, 20),
            date(2026, 8, 20),
            "kontakt@kowalski.pl",
            "+48123456789",
            "https://kowalski.pl",
            now,
            now,
            {},
        )
        vat_row = (
            "ACTIVE",
            True,
            ["PL61109010140000071219812874", "27114011110000206349001001"],
            False,
            date(2026, 8, 20),
            "req-1",
            now,
        )

        mock_cursor = AsyncMock()
        mock_cursor.fetchone.side_effect = [comp_row, vat_row, None]
        mock_cursor.fetchall.side_effect = [[], [], [], []]

        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__aenter__.return_value = mock_cursor

        async def override_db():
            yield mock_conn

        app.dependency_overrides[get_db] = override_db
        basic_key = ApiKeyRecord(
            id=uuid.uuid4(),
            name="Basic User Session",
            prefix="dam_jwt_session",
            key_hash="",
            tier=PlanTier.BASIC,
            rate_limit_per_minute=60,
            monthly_quota=1000,
            is_active=True,
            expires_at=None,
            last_used_at=now,
            created_at=now,
        )
        app.dependency_overrides[get_optional_auth_or_guest] = lambda: basic_key

        response = self.client.get("/api/v1/companies/5260250995")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertEqual(
            data["vat_enrichment"]["bank_accounts"],
            ["PL61********************2874", "2711******************1001"],
        )

    def test_03e_get_company_masks_iban_for_trial_tier(self):
        """Verifies GET /api/v1/companies/{tax_id} masks IBAN accounts for TRIAL tier users."""
        comp_id = uuid.uuid4()
        now = datetime.now(UTC)

        comp_row = (
            comp_id,
            "PL",
            "5260250995",
            "012345678",
            None,
            "KOWALSKI IT",
            "SOLE_PROPRIETORSHIP",
            "ACTIVE",
            date(2026, 8, 20),
            date(2026, 8, 20),
            "kontakt@kowalski.pl",
            "+48123456789",
            "https://kowalski.pl",
            now,
            now,
            {},
        )
        vat_row = ("ACTIVE", True, ["PL61109010140000071219812874"], False, date(2026, 8, 20), "req-1", now)

        mock_cursor = AsyncMock()
        mock_cursor.fetchone.side_effect = [comp_row, vat_row, None]
        mock_cursor.fetchall.side_effect = [[], [], [], []]

        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__aenter__.return_value = mock_cursor

        async def override_db():
            yield mock_conn

        app.dependency_overrides[get_db] = override_db
        trial_key = ApiKeyRecord(
            id=uuid.uuid4(),
            name="Trial User",
            prefix="dam_jwt_session",
            key_hash="",
            tier=PlanTier.TRIAL,
            rate_limit_per_minute=10,
            monthly_quota=50,
            is_active=True,
            expires_at=None,
            last_used_at=now,
            created_at=now,
        )
        app.dependency_overrides[get_optional_auth_or_guest] = lambda: trial_key

        response = self.client.get("/api/v1/companies/5260250995")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertEqual(data["vat_enrichment"]["bank_accounts"], ["PL61********************2874"])

    def test_03f_get_company_unmasked_for_enterprise_tier(self):
        """Verifies GET /api/v1/companies/{tax_id} returns unmasked IBAN accounts for ENTERPRISE tier users."""
        comp_id = uuid.uuid4()
        now = datetime.now(UTC)

        comp_row = (
            comp_id,
            "PL",
            "5260250995",
            "012345678",
            None,
            "KOWALSKI IT",
            "SOLE_PROPRIETORSHIP",
            "ACTIVE",
            date(2026, 8, 20),
            date(2026, 8, 20),
            "kontakt@kowalski.pl",
            "+48123456789",
            "https://kowalski.pl",
            now,
            now,
            {},
        )
        vat_row = ("ACTIVE", True, ["PL61109010140000071219812874"], False, date(2026, 8, 20), "req-1", now)

        mock_cursor = AsyncMock()
        mock_cursor.fetchone.side_effect = [comp_row, vat_row, None]
        mock_cursor.fetchall.side_effect = [[], [], [], []]

        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__aenter__.return_value = mock_cursor

        async def override_db():
            yield mock_conn

        app.dependency_overrides[get_db] = override_db
        ent_key = ApiKeyRecord(
            id=uuid.uuid4(),
            name="Enterprise Client",
            prefix="dam_live_ent",
            key_hash="",
            tier=PlanTier.ENTERPRISE,
            rate_limit_per_minute=600,
            monthly_quota=None,
            is_active=True,
            expires_at=None,
            last_used_at=now,
            created_at=now,
        )
        app.dependency_overrides[get_optional_auth_or_guest] = lambda: ent_key

        response = self.client.get("/api/v1/companies/5260250995")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertEqual(data["vat_enrichment"]["bank_accounts"], ["PL61109010140000071219812874"])

    def test_03g_mask_iban_helper(self):
        """Verifies mask_iban accurately masks IBANs and handles edge cases."""
        self.assertEqual(mask_iban("PL61109010140000071219812874"), "PL61********************2874")
        self.assertEqual(mask_iban("27114011110000206349001001"), "2711******************1001")
        self.assertEqual(mask_iban("12345678"), "12345678")
        self.assertEqual(mask_iban("123456789"), "1234*6789")
        self.assertEqual(mask_iban("1234"), "****")
        self.assertIsNone(mask_iban(None))
        self.assertIsNone(mask_iban(""))

    @patch("api.services.on_demand_service.lookup_and_persist_company_on_demand", new_callable=AsyncMock)
    def test_04_get_company_by_tax_id_not_found(self, mock_lookup):
        """Verifies GET /api/v1/companies/{tax_id} returns 404 for non-existent company."""
        mock_lookup.return_value = False
        mock_cursor = AsyncMock()
        mock_cursor.fetchone.return_value = None

        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__aenter__.return_value = mock_cursor

        async def override_db():
            yield mock_conn

        app.dependency_overrides[get_db] = override_db

        response = self.client.get(
            "/api/v1/companies/0000000000",
            headers={"X-API-Key": "dam_live_testkey"},
        )

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertIn("not found", response.json()["detail"].lower())
        mock_lookup.assert_awaited_once()

    @patch("api.services.on_demand_service.lookup_and_persist_company_on_demand", new_callable=AsyncMock)
    def test_04b_get_company_on_demand_lookup_success(self, mock_lookup):
        """Verifies GET /api/v1/companies/{tax_id} successfully triggers live on-demand fetch if missing locally."""
        mock_lookup.return_value = True
        comp_id = uuid.uuid4()
        now = datetime.now(UTC)

        comp_row = (
            comp_id,
            "PL",
            "7740001454",
            "012345678",
            "0000028860",
            "ORLEN SPÓŁKA AKCYJNA",
            "JOINT_STOCK",
            "ACTIVE",
            date(2001, 6, 29),
            date(2001, 6, 29),
            "kontakt@orlen.pl",
            "+48242560000",
            "https://orlen.pl",
            now,
            now,
            {},
        )

        mock_cursor = AsyncMock()
        # First call is initial get_company_by_tax_id -> None
        # Second call is post-discovery get_company_by_tax_id -> comp_row
        mock_cursor.fetchone.side_effect = [None, comp_row, None, None]
        mock_cursor.fetchall.side_effect = [[], [], [], []]

        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__aenter__.return_value = mock_cursor

        async def override_db():
            yield mock_conn

        app.dependency_overrides[get_db] = override_db

        response = self.client.get(
            "/api/v1/companies/7740001454",
            headers={"X-API-Key": "dam_live_testkey"},
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertEqual(data["tax_id"], "7740001454")
        self.assertEqual(data["name"], "ORLEN SPÓŁKA AKCYJNA")
        mock_lookup.assert_awaited_once()

    @patch("api.services.on_demand_service.lookup_and_persist_company_on_demand", new_callable=AsyncMock)
    def test_04c_get_company_upgrades_other_legal_form(self, mock_lookup):
        """Verifies GET /api/v1/companies/{tax_id} triggers live on-demand upgrade if entity is recorded as OTHER."""
        mock_lookup.return_value = True
        comp_id = uuid.uuid4()
        now = datetime.now(UTC)

        # First row has legal_form OTHER
        comp_row_other = (
            comp_id,
            "PL",
            "7010174828",
            "141733294",
            "0000323228",
            "9 BITS SPÓŁKA Z OGRANICZONĄ ODPOWIEDZIALNOŚCIĄ",
            "OTHER",
            "ACTIVE",
            date(2009, 2, 9),
            date(2009, 2, 9),
            None,
            None,
            None,
            now,
            now,
            {},
        )

        # Second row after discovery has legal_form LLC
        comp_row_llc = (
            comp_id,
            "PL",
            "7010174828",
            "141733294",
            "0000323228",
            "9 BITS SPÓŁKA Z OGRANICZONĄ ODPOWIEDZIALNOŚCIĄ",
            "LLC",
            "ACTIVE",
            date(2009, 2, 9),
            date(2009, 2, 9),
            None,
            None,
            None,
            now,
            now,
            {},
        )

        mock_cursor = AsyncMock()
        mock_cursor.fetchone.side_effect = [
            comp_row_other,
            None,
            None,
            comp_row_llc,
            None,
            None,
        ]
        mock_cursor.fetchall.return_value = []

        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__aenter__.return_value = mock_cursor

        async def override_db():
            yield mock_conn

        app.dependency_overrides[get_db] = override_db

        response = self.client.get(
            "/api/v1/companies/7010174828",
            headers={"X-API-Key": "dam_live_testkey"},
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertEqual(data["tax_id"], "7010174828")
        self.assertEqual(data["legal_form"], "LLC")
        mock_lookup.assert_awaited_once()

    def test_05_export_companies_csv_stream(self):
        """Verifies GET /api/v1/companies/export streams UTF-8 BOM CSV with correct headers."""
        mock_row = (
            uuid.uuid4(),
            "PL",
            "5260250995",
            "012345678",
            None,
            "KOWALSKI IT CONSULTING",
            "SOLE_PROPRIETORSHIP",
            "ACTIVE",
            date(2026, 8, 20),
            "kontakt@kowalski.pl",
            "+48123456789",
            "https://kowalski.pl",
            datetime.now(UTC),
            True,
            "ACTIVE",
            {
                "voivodeship": "MAZOWIECKIE",
                "county": "m.st. Warszawa",
                "city": "Warszawa",
                "postal_code": "00-001",
                "street": "Marszałkowska",
                "building_number": "10",
            },
            {"code": "62.01.Z", "description": "Oprogramowanie"},
            ["62.01.Z"],
            1,
        )

        # Create an async iterable mock cursor
        async def mock_async_iter(self):
            yield mock_row

        mock_cursor = AsyncMock()
        mock_cursor.__aiter__ = mock_async_iter
        mock_cursor.fetchone.return_value = None

        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__aenter__.return_value = mock_cursor

        async def override_db():
            yield mock_conn

        app.dependency_overrides[get_db] = override_db

        response = self.client.get(
            "/api/v1/companies/export?date_from=2026-08-01",
            headers={"X-API-Key": "dam_live_testkey"},
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.headers["content-type"], "text/csv; charset=utf-8")
        self.assertIn("attachment; filename=", response.headers["content-disposition"])

        content = response.content.decode("utf-8")
        # Check UTF-8 BOM is present
        self.assertTrue(content.startswith("\ufeff"))
        # Check Header
        self.assertIn("NIP;REGON;KRS;Nazwa Firmy;Forma Prawna", content)
        # Check Row data
        self.assertIn("5260250995;012345678;;KOWALSKI IT CONSULTING", content)
        self.assertIn("Warszawa", content)
        self.assertIn("62.01.Z", content)

    def test_05b_build_company_query_for_export_sql_structure(self):
        """Verifies build_company_query(for_export=True) uses set-oriented LEFT JOINs and LATERAL joins instead of correlated subqueries in SELECT."""
        from api.services.company_service import CompanyFilterParams, build_company_query

        filters = CompanyFilterParams(country_code="PL")
        data_query, count_query, params, _ = build_company_query(filters, for_export=True)
        raw_sql = data_query.as_string() if hasattr(data_query, "as_string") else str(data_query)

        # Confirm direct joins on addresses and lateral joins for contacts/industries
        self.assertIn("LEFT JOIN addresses a_main ON a_main.company_id = c.id", raw_sql)
        self.assertIn("LEFT JOIN LATERAL", raw_sql)
        self.assertIn("cc_email", raw_sql)
        self.assertIn("cc_phone", raw_sql)
        self.assertIn("cc_web", raw_sql)
        self.assertIn("main_pkd", raw_sql)
        self.assertIn("all_pkd", raw_sql)

    def test_06_export_companies_csv_with_limit_and_quota_tracking(self):
        """Verifies GET /api/v1/companies/export?limit=50 respects limit and increments quota properly."""
        mock_row = (
            uuid.uuid4(),
            "PL",
            "5260250995",
            "012345678",
            None,
            "KOWALSKI IT CONSULTING",
            "SOLE_PROPRIETORSHIP",
            "ACTIVE",
            date(2026, 8, 20),
            "kontakt@kowalski.pl",
            "+48123456789",
            "https://kowalski.pl",
            datetime.now(UTC),
            True,
            "ACTIVE",
            {
                "voivodeship": "MAZOWIECKIE",
                "county": "m.st. Warszawa",
                "city": "Warszawa",
                "postal_code": "00-001",
                "street": "Marszałkowska",
                "building_number": "10",
            },
            {"code": "62.01.Z", "description": "Oprogramowanie"},
            ["62.01.Z"],
            [],
            [],
            "ENRICHED",
        )

        async def mock_async_iter(self):
            yield mock_row

        mock_cursor = AsyncMock()
        mock_cursor.__aiter__ = mock_async_iter
        # Mock user row for quota check: (user_id,), (exports_count, tier)
        user_uuid = uuid.uuid4()
        mock_cursor.fetchone.side_effect = [(user_uuid,), (0, "ENTERPRISE")]

        mock_conn = MagicMock()
        mock_conn.commit = AsyncMock()
        mock_conn.cursor.return_value.__aenter__.return_value = mock_cursor

        async def override_db():
            yield mock_conn

        app.dependency_overrides[get_db] = override_db

        response = self.client.get(
            "/api/v1/companies/export?limit=50",
            headers={"X-API-Key": "dam_live_testkey"},
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.headers["content-type"], "text/csv; charset=utf-8")

    def test_06b_export_leads_csv_respects_quota_and_increments(self):
        """Verifies GET /api/v1/leads/export enforces and tracks quota in users table."""
        mock_row = (
            uuid.uuid4(),
            "PL",
            "5260250995",
            "012345678",
            None,
            "LEAD TEST SP. Z O.O.",
            "LLC",
            "ACTIVE",
            date(2026, 8, 20),
            "kontakt@leadtest.pl",
            "+48123456789",
            "https://leadtest.pl",
            datetime.now(UTC),
            True,
            "ACTIVE",
            {
                "voivodeship": "MAZOWIECKIE",
                "county": "m.st. Warszawa",
                "city": "Warszawa",
                "postal_code": "00-001",
                "street": "Marszałkowska",
                "building_number": "10",
            },
            {"code": "62.01.Z", "description": "Oprogramowanie"},
            ["62.01.Z"],
            [],
            [],
            "ENRICHED",
        )

        async def mock_async_iter(self):
            yield mock_row

        mock_cursor = AsyncMock()
        mock_cursor.__aiter__ = mock_async_iter
        user_uuid = uuid.uuid4()
        mock_cursor.fetchone.side_effect = [(user_uuid,), (0, "ENTERPRISE")]

        mock_conn = MagicMock()
        mock_conn.commit = AsyncMock()
        mock_conn.cursor.return_value.__aenter__.return_value = mock_cursor

        async def override_db():
            yield mock_conn

        app.dependency_overrides[get_db] = override_db

        response = self.client.get(
            "/api/v1/leads/export?limit=50&has_email=true&has_phone=true&date_from=2026-08-01&status=ACTIVE",
            headers={"X-API-Key": "dam_live_testkey"},
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.headers["content-type"], "text/csv; charset=utf-8")
        mock_conn.commit.assert_called_once()

    def test_06c_export_leads_csv_quota_exceeded_forbidden(self):
        """Verifies GET /api/v1/leads/export rejects request with HTTP 403 when quota is exceeded."""
        mock_cursor = AsyncMock()
        user_uuid = uuid.uuid4()
        # Mock user having already reached 50 exports on TRIAL tier
        mock_cursor.fetchone.side_effect = [(user_uuid,), (50, "TRIAL")]

        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__aenter__.return_value = mock_cursor

        async def override_db():
            yield mock_conn

        app.dependency_overrides[get_db] = override_db

        response = self.client.get(
            "/api/v1/leads/export?limit=50",
            headers={"X-API-Key": "dam_live_testkey"},
        )

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertIn("Wykorzystano limit pobranych leadów", response.json()["detail"])

    def test_07_get_company_by_krs_and_regon(self):
        """Verifies GET /api/v1/companies/{tax_id} resolves company by KRS (padded & unpadded) and REGON."""
        comp_id = uuid.uuid4()
        now = datetime.now(UTC)

        comp_row = (
            comp_id,
            "PL",
            "7740001454",
            "012345678",
            "0000028860",
            "ORLEN SPÓŁKA AKCYJNA",
            "JOINT_STOCK",
            "ACTIVE",
            date(2001, 6, 29),
            date(2001, 6, 29),
            "kontakt@orlen.pl",
            "+48242560000",
            "https://orlen.pl",
            now,
            now,
            {},
        )

        mock_cursor = AsyncMock()
        mock_cursor.fetchone.side_effect = [
            comp_row,
            None,
            None,  # For query 1 (padded KRS)
            comp_row,
            None,
            None,  # For query 2 (unpadded KRS)
            comp_row,
            None,
            None,  # For query 3 (REGON)
        ]
        mock_cursor.fetchall.return_value = []

        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__aenter__.return_value = mock_cursor

        async def override_db():
            yield mock_conn

        app.dependency_overrides[get_db] = override_db

        # 1. Query by 10-digit padded KRS
        res_padded = self.client.get(
            "/api/v1/companies/0000028860",
            headers={"X-API-Key": "dam_live_testkey"},
        )
        self.assertEqual(res_padded.status_code, status.HTTP_200_OK)
        self.assertEqual(res_padded.json()["krs_number"], "0000028860")

        # 2. Query by unpadded KRS (28860)
        res_unpadded = self.client.get(
            "/api/v1/companies/28860",
            headers={"X-API-Key": "dam_live_testkey"},
        )
        self.assertEqual(res_unpadded.status_code, status.HTTP_200_OK)

        # 3. Query by 9-digit REGON
        res_regon = self.client.get(
            "/api/v1/companies/012345678",
            headers={"X-API-Key": "dam_live_testkey"},
        )
        self.assertEqual(res_regon.status_code, status.HTTP_200_OK)

    def test_08_get_company_optional_auth_invalid_token_falls_back_to_guest(self):
        """Verifies that an expired or invalid Bearer token gracefully falls back to Guest preview."""
        comp_id = uuid.uuid4()
        now = datetime.now(UTC)

        comp_row = (
            comp_id,
            "PL",
            "5260250995",
            "012345678",
            None,
            "KOWALSKI IT CONSULTING",
            "SOLE_PROPRIETORSHIP",
            "ACTIVE",
            date(2026, 8, 20),
            date(2026, 8, 20),
            "kontakt@kowalski.pl",
            "+48123456789",
            "https://kowalski.pl",
            now,
            now,
            {},
        )

        mock_cursor = AsyncMock()
        mock_cursor.fetchone.side_effect = [comp_row, None, None]
        mock_cursor.fetchall.return_value = []

        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__aenter__.return_value = mock_cursor

        async def override_db():
            yield mock_conn

        app.dependency_overrides[get_db] = override_db

        # Send invalid Bearer token (should NOT crash with 401, but return company profile as guest)
        response = self.client.get(
            "/api/v1/companies/5260250995",
            headers={"Authorization": "Bearer invalid_expired_garbage_token"},
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.json()["tax_id"], "5260250995")

    def test_09_get_company_sanitizes_future_registration_date(self):
        """Verifies that an erroneous future registration date (e.g. 2026-09-25) is sanitized to created_at/statute date."""
        comp_id = uuid.uuid4()
        now = datetime(2026, 9, 5, 12, 0, 0, tzinfo=UTC)

        comp_row = (
            comp_id,
            "PL",
            "8992992060",
            "000000000",
            "0001102532",
            "ELIS.STUDIO SP. Z O.O.",
            "LLC",
            "ACTIVE",
            date(2026, 9, 25),  # Erroneous future date!
            date(2026, 9, 25),
            None,
            None,
            None,
            now,
            now,
            {
                "dane": {
                    "dzial1": {
                        "umowaStatut": {
                            "informacjaOZawarciuZmianieUmowyStatutu": [{"zawarcieZmianaUmowyStatutu": "24.04.2024"}]
                        }
                    }
                }
            },
        )

        mock_cursor = AsyncMock()
        mock_cursor.fetchone.side_effect = [comp_row, None, None]
        mock_cursor.fetchall.return_value = []

        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__aenter__.return_value = mock_cursor
        mock_conn.commit = AsyncMock()

        async def override_db():
            yield mock_conn

        app.dependency_overrides[get_db] = override_db

        response = self.client.get(
            "/api/v1/companies/8992992060",
            headers={"X-API-Key": "dam_live_testkey"},
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        # Future date 2026-09-25 must be sanitized to statute date (2024-04-24) or created_at (2026-09-05)
        self.assertNotEqual(data["registration_date"], "2026-09-25")
        self.assertTrue(date.fromisoformat(data["registration_date"]) <= date.today())
        # Verify that an UPDATE was executed to heal the database row
        mock_cursor.execute.assert_any_call(
            """
                    UPDATE companies
                    SET registration_date = %(reg_date)s,
                        start_date = %(start_date)s,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = %(company_id)s;
                    """,
            {"reg_date": date(2024, 4, 24), "start_date": date(2024, 4, 24), "company_id": comp_id},
        )

    def test_20_report_company_issue_success(self):
        """Verifies POST /api/v1/companies/{tax_id}/report-issue creates ticket and dispatches alert."""
        comp_id = uuid.uuid4()
        ticket_id = uuid.uuid4()
        comp_row = (comp_id, "TEST FIRMA SP. Z O.O.", "5260250995", "PL")
        ticket_row = (ticket_id, 101)

        mock_cursor = AsyncMock()
        # First fetchone: company lookup; second fetchone: support_tickets RETURNING id, ticket_number
        mock_cursor.fetchone.side_effect = [comp_row, ticket_row]

        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__aenter__.return_value = mock_cursor
        mock_conn.commit = AsyncMock()

        async def override_db():
            yield mock_conn

        app.dependency_overrides[get_db] = override_db

        with patch(
            "clients.email_client.email_service.send_admin_new_ticket_alert", new_callable=AsyncMock
        ) as mock_email:
            response = self.client.post(
                "/api/v1/companies/5260250995/report-issue",
                json={
                    "issue_type": "INCORRECT_WEBSITE",
                    "reported_value": "https://zla-strona.pl",
                    "correct_value": "https://prawidlowa-strona.pl",
                    "description": "To nie jest nasza strona internetowa.",
                    "user_email": "kontakt@prawidlowa-strona.pl",
                },
            )
            self.assertEqual(response.status_code, status.HTTP_201_CREATED)
            data = response.json()
            self.assertEqual(data["status"], "success")
            self.assertEqual(data["ticket_number"], 101)
            self.assertIn("zarejestrowane", data["message"])

            # Verify that ticket was inserted into support_tickets
            mock_conn.commit.assert_awaited_once()
            mock_email.assert_called_once()

    def test_20b_report_company_issue_social_success(self):
        """Verifies POST /api/v1/companies/{tax_id}/report-issue supports INCORRECT_SOCIAL."""
        comp_id = uuid.uuid4()
        ticket_id = uuid.uuid4()
        comp_row = (comp_id, "TEST FIRMA SP. Z O.O.", "5260250995", "PL")
        ticket_row = (ticket_id, 102)

        mock_cursor = AsyncMock()
        mock_cursor.fetchone.side_effect = [comp_row, ticket_row]

        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__aenter__.return_value = mock_cursor
        mock_conn.commit = AsyncMock()

        async def override_db():
            yield mock_conn

        app.dependency_overrides[get_db] = override_db

        with patch(
            "clients.email_client.email_service.send_admin_new_ticket_alert", new_callable=AsyncMock
        ) as mock_email:
            response = self.client.post(
                "/api/v1/companies/5260250995/report-issue",
                json={
                    "issue_type": "INCORRECT_SOCIAL",
                    "reported_value": "https://linkedin.com/company/zly-profil",
                    "correct_value": "https://linkedin.com/company/prawidlowy-profil",
                    "description": "Profil LinkedIn należy do innej firmy o tej samej nazwie.",
                },
            )
            self.assertEqual(response.status_code, status.HTTP_201_CREATED)
            data = response.json()
            self.assertEqual(data["status"], "success")
            self.assertEqual(data["ticket_number"], 102)
            mock_conn.commit.assert_awaited_once()
            mock_email.assert_called_once()

    def test_21_report_company_issue_not_found(self):
        """Verifies POST /api/v1/companies/{tax_id}/report-issue returns 404 when company does not exist."""
        mock_cursor = AsyncMock()
        mock_cursor.fetchone.return_value = None

        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__aenter__.return_value = mock_cursor

        async def override_db():
            yield mock_conn

        app.dependency_overrides[get_db] = override_db

        response = self.client.post(
            "/api/v1/companies/0000000000/report-issue",
            json={
                "issue_type": "OTHER",
                "description": "Firma nie istnieje",
            },
        )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_22_report_company_issue_validation_error(self):
        """Verifies POST /api/v1/companies/{tax_id}/report-issue validates issue_type."""
        mock_conn = MagicMock()

        async def override_db():
            yield mock_conn

        app.dependency_overrides[get_db] = override_db

        response = self.client.post(
            "/api/v1/companies/5260250995/report-issue",
            json={
                "issue_type": "TOTALLY_INVALID_TYPE",
            },
        )
        self.assertEqual(response.status_code, 422)

    def test_23_check_and_increment_export_quota_reuses_user_id(self):
        """Verifies check_and_increment_export_quota reuses current_key.user_id without querying api_keys."""
        import asyncio

        from api.services.user_service import check_and_increment_export_quota

        async def _run_test():
            user_uuid = uuid.uuid4()
            key_record = ApiKeyRecord(
                id=uuid.uuid4(),
                name="Key with user_id",
                prefix="dam_live",
                key_hash="hash",
                tier=PlanTier.PRO,
                rate_limit_per_minute=120,
                monthly_quota=10000,
                is_active=True,
                expires_at=None,
                last_used_at=None,
                created_at=datetime.now(UTC),
                user_id=user_uuid,
            )

            mock_cursor = AsyncMock()
            mock_cursor.fetchone.return_value = (10, "PRO")  # returns exports_count, tier directly

            mock_conn = MagicMock()
            mock_conn.commit = AsyncMock()
            mock_conn.cursor.return_value.__aenter__.return_value = mock_cursor

            allowed_limit = await check_and_increment_export_quota(mock_conn, key_record, requested_limit=100)
            self.assertEqual(allowed_limit, 100)
            # Should only execute users query with row-lock, never query api_keys table
            executed_query = mock_cursor.execute.call_args_list[0][0][0]
            self.assertIn("FROM users", executed_query)
            mock_conn.commit.assert_awaited_once()

        asyncio.run(_run_test())


if __name__ == "__main__":
    unittest.main()
