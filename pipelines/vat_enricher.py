import json
import os
import time

import psycopg
from dotenv import load_dotenv

from clients.monitoring import capture_sync_item_warning
from clients.vat_client import VatWhitelistClient
from models.common import VatEnrichmentCreate

load_dotenv()

DB_HOST = os.getenv("DB_HOST", "localhost")
DB_PORT = int(os.getenv("DB_PORT", 5432))
DB_NAME = os.getenv("DB_NAME", "damdata")
DB_USER = os.getenv("DB_USER", "postgres")
DB_PASS = os.getenv("DB_PASS", "")

CONN_STR = f"host={DB_HOST} port={DB_PORT} dbname={DB_NAME} user={DB_USER} password={DB_PASS}"


class VatEnricher:
    """
    Orchestrates finding unverified companies in PostgreSQL,
    querying the MF White List, and persisting enriched VAT data.
    """

    def __init__(self, conn_str: str = CONN_STR):
        self.conn_str = conn_str
        self.client = VatWhitelistClient()

    def get_companies_to_verify(
        self, conn: psycopg.Connection, limit: int | None = None, days_stale: int = 30
    ) -> list[tuple[str, str]]:
        """
        Finds companies needing VAT verification:
        - Must have a valid 10-digit NIP
        - Not verified yet OR verified more than `days_stale` days ago
        Returns list of (company_id, nip).
        """
        query = """
            SELECT c.id, c.tax_id
            FROM companies c
            LEFT JOIN company_vat_enrichment v ON c.id = v.company_id
            WHERE c.country_code = 'PL'
              AND c.tax_id ~ '^[0-9]{10}$'
              AND (v.id IS NULL OR v.checked_at < NOW() - make_interval(days => %(days_stale)s))
            ORDER BY c.registration_date DESC NULLS LAST
        """
        params = {"days_stale": int(days_stale)}
        if limit:
            query += " LIMIT %(limit)s"
            params["limit"] = int(limit)

        with conn.cursor() as cur:
            cur.execute(query, params)
            return [(str(row[0]), str(row[1])) for row in cur.fetchall()]

    def upsert_vat_enrichment(self, cur: psycopg.Cursor, enrichment: VatEnrichmentCreate):
        """Idempotently saves or updates the VAT enrichment record."""
        sql = """
            INSERT INTO company_vat_enrichment (
                company_id, nip, vat_status, is_vat_active, bank_accounts, has_virtual_accounts,
                registration_legal_date, removal_date, restoration_date, request_id, raw_data,
                checked_at, updated_at
            )
            VALUES (
                %(company_id)s, %(nip)s, %(vat_status)s, %(is_vat_active)s, %(bank_accounts)s, %(has_virtual_accounts)s,
                %(registration_legal_date)s, %(removal_date)s, %(restoration_date)s, %(request_id)s, %(raw_data)s,
                CURRENT_TIMESTAMP, CURRENT_TIMESTAMP
            )
            ON CONFLICT (company_id) DO UPDATE SET
                vat_status = EXCLUDED.vat_status,
                is_vat_active = EXCLUDED.is_vat_active,
                bank_accounts = EXCLUDED.bank_accounts,
                has_virtual_accounts = EXCLUDED.has_virtual_accounts,
                registration_legal_date = EXCLUDED.registration_legal_date,
                removal_date = EXCLUDED.removal_date,
                restoration_date = EXCLUDED.restoration_date,
                request_id = EXCLUDED.request_id,
                raw_data = EXCLUDED.raw_data,
                checked_at = CURRENT_TIMESTAMP,
                updated_at = CURRENT_TIMESTAMP;
        """
        cur.execute(
            sql,
            {
                "company_id": enrichment.company_id,
                "nip": enrichment.nip,
                "vat_status": enrichment.vat_status,
                "is_vat_active": enrichment.is_vat_active,
                "bank_accounts": enrichment.bank_accounts,
                "has_virtual_accounts": enrichment.has_virtual_accounts,
                "registration_legal_date": enrichment.registration_legal_date,
                "removal_date": enrichment.removal_date,
                "restoration_date": enrichment.restoration_date,
                "request_id": enrichment.request_id,
                "raw_data": json.dumps(enrichment.raw_data),
            },
        )

    def run_enrichment(
        self, limit: int | None = None, batch_size: int = 30, days_stale: int = 30, delay_between_batches: float = 0.5
    ):
        """Main execution flow for VAT enrichment."""
        batch_size = min(batch_size, 30)

        with psycopg.connect(self.conn_str) as conn:
            companies = self.get_companies_to_verify(conn, limit=limit, days_stale=days_stale)
            total_count = len(companies)

            if not companies:
                print("✅ All companies are up-to-date with VAT status. Nothing to enrich.")
                return

            print(f"🚀 Starting VAT Enrichment for {total_count} entities (Batch size: {batch_size})...")

            enriched_count = 0
            active_vat_count = 0

            for i in range(0, total_count, batch_size):
                chunk = companies[i : i + batch_size]
                company_map = {nip: comp_id for comp_id, nip in chunk}
                nips_to_query = list(company_map.keys())

                print(f"📡 Querying MF White List [{i + 1}-{min(i + batch_size, total_count)}/{total_count}] NIPs...")

                try:
                    results_map, request_id = self.client.check_nips_batch(nips_to_query)
                except Exception as e:
                    print(f"❌ Failed to fetch batch from MF API: {e}")
                    continue

                with conn.cursor() as cur:
                    for comp_id, nip in chunk:
                        try:
                            with conn.transaction():
                                mf_subject = results_map.get(nip)
                                if mf_subject:
                                    norm_vat = mf_subject.to_normalized_vat(company_id=comp_id, request_id=request_id)
                                else:
                                    norm_vat = VatEnrichmentCreate(
                                        company_id=comp_id,
                                        nip=nip,
                                        vat_status="NOT_REGISTERED",
                                        is_vat_active=False,
                                        request_id=request_id,
                                        raw_data={"status": "NOT_FOUND_IN_WHITE_LIST"},
                                    )

                                self.upsert_vat_enrichment(cur, norm_vat)
                                enriched_count += 1
                                if norm_vat.is_vat_active:
                                    active_vat_count += 1
                        except Exception as rec_err:
                            print(f"⚠️ VAT enrichment error for NIP {nip}: {rec_err}")
                            capture_sync_item_warning(source="MF_VAT", item_id=nip, error=rec_err)
                            continue

                    conn.commit()

                print(f"💾 Persisted batch. Verified: {enriched_count}/{total_count} (Active VAT: {active_vat_count})")

                if delay_between_batches > 0:
                    time.sleep(delay_between_batches)

            print(
                f"\n🎉 VAT Enrichment finished! Total verified: {enriched_count}, Active VAT payers: {active_vat_count}"
            )
