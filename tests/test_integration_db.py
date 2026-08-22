"""
Integration and End-to-End Tests for PostgreSQL Database Layer:
- Verifies schema initialization, extensions (pg_trgm, uuid-ossp).
- Verifies CEIDG and KRS pipeline upsert routines.
- Tests strict idempotency (re-running insertions produces 0 duplicates).
- Tests VAT enrichment persistence.
- Verifies deduplication and index query performance.
"""

import os
import unittest

import psycopg
from dotenv import load_dotenv

from db.deduplicate import DataIntegrityManager
from db.init_db import init_database
from models.ceidg import CeidgRawCompany
from models.common import VatEnrichmentCreate
from models.krs import KrsRawOdpis
from pipelines.ceidg_pipeline import CeidgPipeline
from pipelines.krs_pipeline import KrsPipeline
from pipelines.vat_enricher import VatEnricher
from tests.test_ceidg import SAMPLE_CEIDG_JSON
from tests.test_krs import SAMPLE_SP_Z_OO_JSON

load_dotenv()

DB_HOST = os.getenv("DB_HOST", "localhost")
DB_PORT = int(os.getenv("DB_PORT", "5432"))
DB_NAME = os.getenv("DB_NAME", "damdata")
DB_USER = os.getenv("DB_USER", "postgres")
DB_PASS = os.getenv("DB_PASS", "")

CONN_STR = f"host={DB_HOST} port={DB_PORT} dbname={DB_NAME} user={DB_USER} password={DB_PASS}"


def is_postgres_available() -> bool:
    """Checks if PostgreSQL instance is reachable."""
    try:
        with psycopg.connect(CONN_STR, connect_timeout=2) as conn, conn.cursor() as cur:
            cur.execute("SELECT 1;")
            return True
    except Exception:
        return False


class TestPostgresIntegration(unittest.TestCase):
    """End-to-end integration tests executing against a real PostgreSQL instance."""

    @classmethod
    def setUpClass(cls):
        if not is_postgres_available():
            raise unittest.SkipTest(
                f"PostgreSQL at {DB_HOST}:{DB_PORT} is not reachable. Skipping DB integration tests."
            )
        # Ensure schema, extensions, and tables are initialized
        init_database(drop_existing=False, conn_str=CONN_STR)

    def test_01_schema_extensions_and_indexes(self):
        """Verifies required extensions and composite indexes exist."""
        with psycopg.connect(CONN_STR) as conn, conn.cursor() as cur:
            # Check extensions
            cur.execute("SELECT extname FROM pg_extension WHERE extname IN ('uuid-ossp', 'pg_trgm');")
            extensions = {row[0] for row in cur.fetchall()}
            self.assertIn("uuid-ossp", extensions)
            self.assertIn("pg_trgm", extensions)

            # Check composite lead search index
            cur.execute("SELECT indexname FROM pg_indexes WHERE tablename = 'companies';")
            indexes = {row[0] for row in cur.fetchall()}
            self.assertIn("idx_companies_leads_search", indexes)
            self.assertIn("idx_companies_name_trgm", indexes)

    def test_02_ceidg_pipeline_upsert_and_idempotency(self):
        """Verifies CEIDG entity upsert and tests strict idempotency."""
        pipeline = CeidgPipeline(conn_str=CONN_STR)
        raw = CeidgRawCompany(**SAMPLE_CEIDG_JSON)
        payload = raw.to_normalized_payload(SAMPLE_CEIDG_JSON)

        with psycopg.connect(CONN_STR) as conn, conn.cursor() as cur:
            # 1. First Insertion
            comp_id_1 = pipeline.upsert_company(cur, payload)
            conn.commit()
            self.assertIsNotNone(comp_id_1)

            # Count rows
            cur.execute("SELECT COUNT(*) FROM companies WHERE tax_id = %s;", (payload.company.tax_id,))
            self.assertEqual(cur.fetchone()[0], 1)

            cur.execute("SELECT COUNT(*) FROM addresses WHERE company_id = %s;", (comp_id_1,))
            addr_count_1 = cur.fetchone()[0]
            self.assertGreaterEqual(addr_count_1, 1)

            cur.execute("SELECT COUNT(*) FROM company_industries WHERE company_id = %s;", (comp_id_1,))
            ind_count_1 = cur.fetchone()[0]
            self.assertGreaterEqual(ind_count_1, 1)

            # 2. Re-run identical Insertion (Idempotency Test)
            comp_id_2 = pipeline.upsert_company(cur, payload)
            conn.commit()
            self.assertEqual(comp_id_1, comp_id_2)

            # Row counts must remain strictly identical (0 duplicate rows created)
            cur.execute("SELECT COUNT(*) FROM companies WHERE tax_id = %s;", (payload.company.tax_id,))
            self.assertEqual(cur.fetchone()[0], 1)

            cur.execute("SELECT COUNT(*) FROM addresses WHERE company_id = %s;", (comp_id_1,))
            self.assertEqual(cur.fetchone()[0], addr_count_1)

            cur.execute("SELECT COUNT(*) FROM company_industries WHERE company_id = %s;", (comp_id_1,))
            self.assertEqual(cur.fetchone()[0], ind_count_1)

    def test_03_krs_pipeline_upsert_and_idempotency(self):
        """Verifies KRS entity upsert and tests strict idempotency."""
        pipeline = KrsPipeline(conn_str=CONN_STR)
        raw = KrsRawOdpis(**SAMPLE_SP_Z_OO_JSON)
        payload = raw.to_normalized_payload(SAMPLE_SP_Z_OO_JSON)

        with psycopg.connect(CONN_STR) as conn, conn.cursor() as cur:
            # 1. First Insertion
            comp_id_1 = pipeline.upsert_company(cur, payload)
            conn.commit()
            self.assertIsNotNone(comp_id_1)

            # 2. Re-run identical Insertion (Idempotency Test)
            comp_id_2 = pipeline.upsert_company(cur, payload)
            conn.commit()
            self.assertEqual(comp_id_1, comp_id_2)

            cur.execute("SELECT COUNT(*) FROM companies WHERE court_id = %s;", (payload.company.court_id,))
            self.assertEqual(cur.fetchone()[0], 1)

    def test_04_vat_enrichment_upsert(self):
        """Verifies VAT whitelist enrichment persistence and idempotency."""
        enricher = VatEnricher(conn_str=CONN_STR)
        krs_raw = KrsRawOdpis(**SAMPLE_SP_Z_OO_JSON)
        krs_payload = krs_raw.to_normalized_payload(SAMPLE_SP_Z_OO_JSON)

        with psycopg.connect(CONN_STR) as conn, conn.cursor() as cur:
            # Get company ID
            cur.execute("SELECT id FROM companies WHERE tax_id = %s;", (krs_payload.company.tax_id,))
            row = cur.fetchone()
            self.assertIsNotNone(row)
            comp_id = str(row[0])

            # 1. Upsert VAT Record
            vat_record = VatEnrichmentCreate(
                company_id=comp_id,
                nip="7393215125",
                vat_status="ACTIVE",
                is_vat_active=True,
                bank_accounts=["27114011110000206349001001"],
                has_virtual_accounts=False,
                request_id="REQ-E2E-1",
                raw_data={"status": "Czynny"},
            )
            enricher.upsert_vat_enrichment(cur, vat_record)
            conn.commit()

            # Verify saved
            cur.execute(
                "SELECT vat_status, is_vat_active FROM company_vat_enrichment WHERE company_id = %s;", (comp_id,)
            )
            saved = cur.fetchone()
            self.assertEqual(saved[0], "ACTIVE")
            self.assertTrue(saved[1])

            # 2. Re-run with updated status (Idempotent update test)
            vat_record.vat_status = "EXEMPT"
            vat_record.is_vat_active = False
            enricher.upsert_vat_enrichment(cur, vat_record)
            conn.commit()

            cur.execute(
                "SELECT vat_status, is_vat_active FROM company_vat_enrichment WHERE company_id = %s;", (comp_id,)
            )
            updated = cur.fetchone()
            self.assertEqual(updated[0], "EXEMPT")
            self.assertFalse(updated[1])

    def test_05_deduplication_audit_clean_state(self):
        """Verifies that DataIntegrityManager reports 0 duplicate clusters on clean data."""
        manager = DataIntegrityManager(conn_str=CONN_STR)
        report = manager.scan_and_report()
        self.assertEqual(report["total_issues"], 0)

    @classmethod
    def tearDownClass(cls):
        if is_postgres_available():
            with psycopg.connect(CONN_STR) as conn, conn.cursor() as cur:
                cur.execute("DELETE FROM companies WHERE tax_id IN ('1234567890', '7393215125');")
                conn.commit()


if __name__ == "__main__":
    unittest.main()
