"""
Unit tests for data integrity and deduplication logic.
Tests cross-register deduplication, in-flight Day-0 entity resolution,
and comprehensive merging of contacts, socials, and enrichment state.
"""

import unittest
from datetime import date
from unittest.mock import MagicMock, patch

from db.deduplicate import DataIntegrityManager
from models.common import CompanyCreate, ParsedCompanyPayload
from pipelines.ceidg_pipeline import CeidgPipeline
from pipelines.krs_pipeline import KrsPipeline


class TestDataIntegrityManager(unittest.TestCase):
    """Test DataIntegrityManager merge, query, and auto-fix routines."""

    def test_merge_companies_executes_all_8_statements(self):
        manager = DataIntegrityManager("host=dummy")
        mock_cur = MagicMock()

        master_id = "11111111-1111-1111-1111-111111111111"
        duplicate_id = "22222222-2222-2222-2222-222222222222"

        manager.merge_companies(mock_cur, master_id, duplicate_id)

        # 8 statements:
        # 1. merge addresses
        # 2. merge industries
        # 3. merge vat
        # 4. merge contacts
        # 5. merge socials
        # 6. merge enrichment state
        # 7. preserve core fields on master
        # 8. delete duplicate company
        self.assertEqual(mock_cur.execute.call_count, 8)

        # Verify SQL queries executed contain expected table names
        executed_sqls = [call[0][0] for call in mock_cur.execute.call_args_list]
        self.assertTrue(any("addresses" in sql for sql in executed_sqls))
        self.assertTrue(any("company_industries" in sql for sql in executed_sqls))
        self.assertTrue(any("company_vat_enrichment" in sql for sql in executed_sqls))
        self.assertTrue(any("company_contacts" in sql for sql in executed_sqls))
        self.assertTrue(any("company_socials" in sql for sql in executed_sqls))
        self.assertTrue(any("company_enrichment_state" in sql for sql in executed_sqls))
        self.assertTrue(any("UPDATE companies m" in sql for sql in executed_sqls))
        self.assertTrue(any("DELETE FROM companies WHERE id" in sql for sql in executed_sqls))

    def test_merge_companies_handles_empty_strings_with_nullif(self):
        """Verifies that merge queries use NULLIF(TRIM(...), '') to prevent empty master strings from masking duplicate data."""
        manager = DataIntegrityManager("host=dummy")
        mock_cur = MagicMock()

        master_id = "11111111-1111-1111-1111-111111111111"
        duplicate_id = "22222222-2222-2222-2222-222222222222"

        manager.merge_companies(mock_cur, master_id, duplicate_id)

        executed_sqls = [call[0][0] for call in mock_cur.execute.call_args_list]
        address_sql = next(sql for sql in executed_sqls if "addresses" in sql)
        self.assertIn("COALESCE(NULLIF(TRIM(addresses.street), ''), EXCLUDED.street)", address_sql)
        self.assertIn("COALESCE(NULLIF(TRIM(addresses.city), ''), EXCLUDED.city)", address_sql)
        self.assertIn("COALESCE(NULLIF(TRIM(addresses.postal_code), ''), EXCLUDED.postal_code)", address_sql)

        companies_sql = next(sql for sql in executed_sqls if "UPDATE companies m" in sql)
        self.assertIn("COALESCE(NULLIF(TRIM(m.source_id), ''), d.source_id)", companies_sql)
        self.assertIn("COALESCE(NULLIF(TRIM(m.reg_id), ''), d.reg_id)", companies_sql)
        self.assertIn("COALESCE(NULLIF(TRIM(m.court_id), ''), d.court_id)", companies_sql)

    def test_find_temporary_tax_id_duplicates_parsing(self):
        manager = DataIntegrityManager("host=dummy")
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur

        mock_cur.fetchall.return_value = [
            (
                "temp-uuid-1",
                "CEIDG_FB3409C3-3A6E-484B-8CF1-3E02A3D4BAB9",
                "Firma Jan Kowalski",
                "real-uuid-2",
                "9542914770",
                "Firma Jan Kowalski",
            )
        ]

        dups = manager.find_temporary_tax_id_duplicates(mock_conn)
        self.assertEqual(len(dups), 1)
        self.assertEqual(dups[0]["temp_id"], "temp-uuid-1")
        self.assertEqual(dups[0]["temp_tax_id"], "CEIDG_FB3409C3-3A6E-484B-8CF1-3E02A3D4BAB9")
        self.assertEqual(dups[0]["real_id"], "real-uuid-2")
        self.assertEqual(dups[0]["real_tax_id"], "9542914770")

    @patch.object(DataIntegrityManager, "merge_companies")
    @patch.object(DataIntegrityManager, "find_temporary_tax_id_duplicates")
    @patch("psycopg.connect")
    def test_auto_fix_calls_merge_for_each_duplicate(self, mock_connect, mock_find, mock_merge):
        manager = DataIntegrityManager("host=dummy")
        mock_find.return_value = [
            {"temp_id": "temp-1", "real_id": "real-1"},
            {"temp_id": "temp-2", "real_id": "real-2"},
        ]
        mock_conn = MagicMock()
        mock_connect.return_value.__enter__.return_value = mock_conn

        fixed = manager.auto_fix()
        self.assertEqual(fixed, 2)
        self.assertEqual(mock_merge.call_count, 2)
        mock_conn.commit.assert_called_once()


class TestInflightDeduplicationPipelines(unittest.TestCase):
    """Test in-flight deduplication in CeidgPipeline and KrsPipeline."""

    def setUp(self):
        self.ceidg_pipeline = CeidgPipeline("host=dummy")
        self.krs_pipeline = KrsPipeline("host=dummy")

    def test_ceidg_inflight_inplace_migration(self):
        """When real NIP arrives and a temp record exists without a real record, it updates in-place."""
        mock_cur = MagicMock()
        mock_cur.fetchone.side_effect = [("temp-uuid-1",), None, ("temp-uuid-1",)]

        payload = ParsedCompanyPayload(
            company=CompanyCreate(
                country_code="PL",
                source="CEIDG",
                source_id="FB3409C3-3A6E-484B-8CF1-3E02A3D4BAB9",
                legal_form="SOLE_PROPRIETORSHIP",
                tax_id="9542914770",
                vat_id="PL9542914770",
                name="Jan Kowalski",
                status="ACTIVE",
                registration_date=date(2026, 1, 1),
                raw_data={},
            ),
            addresses=[],
            industries=[],
        )

        res_id = self.ceidg_pipeline.upsert_company(mock_cur, payload)
        self.assertEqual(res_id, "temp-uuid-1")

        executed_sqls = [str(call[0][0]) for call in mock_cur.execute.call_args_list]
        self.assertTrue(any("UPDATE companies" in sql and "SET tax_id = %(tax_id)s" in sql for sql in executed_sqls))

    @patch("db.deduplicate.DataIntegrityManager.merge_companies")
    def test_ceidg_inflight_merge_when_both_exist(self, mock_merge):
        """When both real and temp records already exist, it triggers merge_companies."""
        mock_cur = MagicMock()
        mock_cur.fetchone.side_effect = [("temp-uuid-1",), ("real-uuid-2",), ("real-uuid-2",)]

        payload = ParsedCompanyPayload(
            company=CompanyCreate(
                country_code="PL",
                source="CEIDG",
                source_id="FB3409C3-3A6E-484B-8CF1-3E02A3D4BAB9",
                legal_form="SOLE_PROPRIETORSHIP",
                tax_id="9542914770",
                vat_id="PL9542914770",
                name="Jan Kowalski",
                status="ACTIVE",
                registration_date=date(2026, 1, 1),
                raw_data={},
            ),
            addresses=[],
            industries=[],
        )

        res_id = self.ceidg_pipeline.upsert_company(mock_cur, payload)
        self.assertEqual(res_id, "real-uuid-2")
        mock_merge.assert_called_once_with(mock_cur, master_id="real-uuid-2", duplicate_id="temp-uuid-1")

    def test_ceidg_inflight_temporary_id_adopts_existing_real(self):
        """When an incoming payload has a temporary ID but the real NIP record already exists, it adopts real NIP."""
        mock_cur = MagicMock()
        mock_cur.fetchone.side_effect = [("9542914770", "PL9542914770"), ("real-uuid-2",)]

        payload = ParsedCompanyPayload(
            company=CompanyCreate(
                country_code="PL",
                source="CEIDG",
                source_id="FB3409C3-3A6E-484B-8CF1-3E02A3D4BAB9",
                legal_form="SOLE_PROPRIETORSHIP",
                tax_id="CEIDG_FB3409C3-3A6E-484B-8CF1-3E02A3D4BAB9",
                name="Jan Kowalski",
                status="ACTIVE",
                registration_date=date(2026, 1, 1),
                raw_data={},
            ),
            addresses=[],
            industries=[],
        )

        self.ceidg_pipeline.upsert_company(mock_cur, payload)
        self.assertEqual(payload.company.tax_id, "9542914770")
        self.assertEqual(payload.company.vat_id, "PL9542914770")

    def test_krs_inflight_inplace_migration(self):
        """When real NIP arrives in KRS pipeline and temp record exists, it updates in-place."""
        mock_cur = MagicMock()
        mock_cur.fetchone.side_effect = [("temp-krs-uuid",), None, ("temp-krs-uuid",)]

        payload = ParsedCompanyPayload(
            company=CompanyCreate(
                country_code="PL",
                source="KRS",
                source_id="0000123456",
                court_id="0000123456",
                legal_form="LLC",
                tax_id="5252525252",
                vat_id="PL5252525252",
                name="ACME SP Z O O",
                status="ACTIVE",
                registration_date=date(2026, 1, 1),
                raw_data={},
            ),
            addresses=[],
            industries=[],
        )

        res_id = self.krs_pipeline.upsert_company(mock_cur, payload)
        self.assertEqual(res_id, "temp-krs-uuid")

        executed_sqls = [str(call[0][0]) for call in mock_cur.execute.call_args_list]
        self.assertTrue(any("UPDATE companies" in sql and "SET tax_id = %(tax_id)s" in sql for sql in executed_sqls))


if __name__ == "__main__":
    unittest.main()
