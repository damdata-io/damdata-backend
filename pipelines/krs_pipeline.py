import json
import logging
import os
from datetime import date
from typing import Any

import psycopg
from dotenv import load_dotenv
from psycopg import sql

from api.services.webhook_service import build_company_event_payload, dispatch_company_events_sync
from clients.krs_client import KrsClient
from models.common import ParsedCompanyPayload

logger = logging.getLogger(__name__)

load_dotenv()

DB_HOST = os.getenv("DB_HOST", "localhost")
DB_PORT = int(os.getenv("DB_PORT", 5432))
DB_NAME = os.getenv("DB_NAME", "damdata")
DB_USER = os.getenv("DB_USER", "postgres")
DB_PASS = os.getenv("DB_PASS", "")

CONN_STR = f"host={DB_HOST} port={DB_PORT} dbname={DB_NAME} user={DB_USER} password={DB_PASS}"


class KrsPipeline:
    """
    Automated ingestion pipeline for National Court Register (KRS):
    - Tracks sync state in sync_logs table (source='KRS')
    - Fetches newly registered and updated companies (specifically Sp. z o.o.) from KRS API
    - Validates data with Pydantic
    - Performs idempotent relational atomic UPSERT into PostgreSQL
    """

    def __init__(self, conn_str: str = CONN_STR, client: KrsClient | None = None):
        self.conn_str = conn_str
        self.client = client or KrsClient()
        self._enrichment_pipeline = None

    @property
    def enrichment_pipeline(self):
        """Lazily initializes and reuses a single EnrichmentPipeline instance."""
        if self._enrichment_pipeline is None:
            from pipelines.enrichment_pipeline import EnrichmentPipeline

            self._enrichment_pipeline = EnrichmentPipeline(conn_str=self.conn_str)
        return self._enrichment_pipeline

    def get_last_sync_date(self, conn: psycopg.Connection) -> date | None:
        """Retrieves the latest successfully synced date from sync_logs for KRS."""
        query = """
            SELECT date_to
            FROM sync_logs
            WHERE source = 'KRS' AND status = 'SUCCESS' AND date_to IS NOT NULL
            ORDER BY finished_at DESC
            LIMIT 1;
        """
        with conn.cursor() as cur:
            cur.execute(query)
            row = cur.fetchone()
            if row and row[0]:
                return row[0]
        return None

    def create_sync_log(
        self, conn: psycopg.Connection, date_from: date | None, date_to: date | None, sync_type: str = "INCREMENTAL"
    ) -> str:
        """Creates a new sync log entry in IN_PROGRESS status."""
        query = """
            INSERT INTO sync_logs (country_code, source, sync_type, status, date_from, date_to, started_at)
            VALUES ('PL', 'KRS', %s, 'IN_PROGRESS', %s, %s, CURRENT_TIMESTAMP)
            RETURNING id;
        """
        with conn.cursor() as cur:
            cur.execute(query, (sync_type, date_from, date_to))
            log_id = cur.fetchone()[0]
            conn.commit()
            return str(log_id)

    def finish_sync_log(
        self,
        conn: psycopg.Connection,
        log_id: str,
        status: str,
        records_fetched: int,
        records_upserted: int,
        error_message: str | None = None,
    ):
        """Updates sync log entry upon completion or failure."""
        query = """
            UPDATE sync_logs
            SET status = %s,
                records_fetched = %s,
                records_upserted = %s,
                error_message = %s,
                finished_at = CURRENT_TIMESTAMP
            WHERE id = %s;
        """
        with conn.cursor() as cur:
            cur.execute(query, (status, records_fetched, records_upserted, error_message, log_id))
            conn.commit()

    def record_failed_item(self, conn: psycopg.Connection, krs_number: str, error_message: str):
        """
        Persists or increments failure tracking for an unretrievable KRS number in sync_failed_items.
        Uses exponential backoff for next_retry_at and marks ABANDONED after 5 attempts.
        """
        clean_krs = str(krs_number).strip().zfill(10)
        query = """
            INSERT INTO sync_failed_items (
                country_code, source, item_id, status, attempts, max_attempts,
                error_message, next_retry_at, updated_at
            )
            VALUES (
                'PL', 'KRS', %(item_id)s, 'PENDING', 1, 5,
                %(error_message)s, CURRENT_TIMESTAMP + INTERVAL '1 hour', CURRENT_TIMESTAMP
            )
            ON CONFLICT (country_code, source, item_id) DO UPDATE SET
                status = CASE
                    WHEN sync_failed_items.attempts + 1 >= sync_failed_items.max_attempts THEN 'ABANDONED'
                    ELSE 'PENDING'
                END,
                attempts = sync_failed_items.attempts + 1,
                error_message = EXCLUDED.error_message,
                next_retry_at = CURRENT_TIMESTAMP + (INTERVAL '1 hour' * LEAST(sync_failed_items.attempts + 1, 24)),
                updated_at = CURRENT_TIMESTAMP;
        """
        with conn.cursor() as cur:
            cur.execute(query, {"item_id": clean_krs, "error_message": error_message[:1000]})
            conn.commit()

    def resolve_failed_item(self, conn: psycopg.Connection, krs_number: str):
        """Marks a previously failed KRS item as RESOLVED upon successful ingestion."""
        clean_krs = str(krs_number).strip().zfill(10)
        query = """
            UPDATE sync_failed_items
            SET status = 'RESOLVED',
                resolved_at = CURRENT_TIMESTAMP,
                updated_at = CURRENT_TIMESTAMP
            WHERE country_code = 'PL' AND source = 'KRS' AND item_id = %(item_id)s AND status != 'RESOLVED';
        """
        with conn.cursor() as cur:
            cur.execute(query, {"item_id": clean_krs})
            conn.commit()

    def retry_failed_items(self, conn: psycopg.Connection, limit: int = 50) -> tuple[int, int]:
        """
        Scans sync_failed_items for pending KRS entries whose next_retry_at has elapsed,
        attempts retrieval and upsert, and updates failure/success state.
        Returns (succeeded_count, failed_count).
        """
        query = """
            SELECT item_id
            FROM sync_failed_items
            WHERE country_code = 'PL'
              AND source = 'KRS'
              AND status = 'PENDING'
              AND next_retry_at <= CURRENT_TIMESTAMP
            ORDER BY next_retry_at ASC
            LIMIT %(limit)s;
        """
        with conn.cursor() as cur:
            cur.execute(query, {"limit": limit})
            rows = cur.fetchall()

        if not rows:
            return 0, 0

        pending_krs = [r[0] for r in rows]
        print(f"🔄 [KRS Retry Worker] Retrying {len(pending_krs)} previously failed KRS entries...")

        succeeded = 0
        failed = 0
        batch_events: list[dict[str, Any]] = []

        for krs in pending_krs:
            try:
                odpis = self.client.get_company_by_krs(krs)
                if odpis and odpis.dane and odpis.dane.dzial1 and odpis.dane.dzial1.danePodmiotu:
                    payload = odpis.to_normalized_payload(odpis.model_dump())
                    with conn.cursor() as cur:
                        comp_id = self.upsert_company(cur, payload)
                        conn.commit()
                    self.resolve_failed_item(conn, krs)
                    batch_events.append(build_company_event_payload(comp_id, payload))
                    succeeded += 1
                else:
                    self.record_failed_item(conn, krs, "OdpisAktualny returned empty or invalid structure on retry")
                    failed += 1
            except Exception as e:
                print(f"⚠️ [KRS Retry Worker] Failed retry for KRS {krs}: {e}")
                self.record_failed_item(conn, krs, str(e))
                failed += 1

        if batch_events:
            try:
                dispatch_company_events_sync(self.conn_str, "company.created", batch_events)
            except Exception as wh_err:
                print(f"⚠️ Webhook dispatch failed during KRS retries: {wh_err}")

        print(f"✅ [KRS Retry Worker] Completed retry cycle: {succeeded} resolved, {failed} rescheduled/abandoned.")
        return succeeded, failed

    def upsert_company(self, cur: psycopg.Cursor, payload: ParsedCompanyPayload) -> str:
        """
        Idempotently inserts or updates a company, its addresses, and industry codes in a single transaction.
        Returns the company UUID.
        """
        c = payload.company

        # In-flight Day-0 entity resolution: prevent temporary KRS_<krs_number> duplicates
        if not c.tax_id.startswith("KRS_"):
            or_clauses = []
            lookup_params: dict[str, Any] = {"country_code": c.country_code}
            if c.court_id:
                or_clauses.append(sql.SQL("(court_id = %(court_id)s OR tax_id = 'KRS_' || %(court_id)s)"))
                lookup_params["court_id"] = c.court_id
            if c.source_id and c.source_id != c.court_id:
                or_clauses.append(sql.SQL("(source_id = %(source_id)s OR tax_id = 'KRS_' || %(source_id)s)"))
                lookup_params["source_id"] = c.source_id
            if c.reg_id:
                or_clauses.append(sql.SQL("reg_id = %(reg_id)s"))
                lookup_params["reg_id"] = c.reg_id

            if or_clauses:
                lookup_query = sql.SQL("""
                    SELECT id FROM companies
                    WHERE country_code = %(country_code)s
                      AND starts_with(tax_id, 'KRS_')
                      AND ({or_condition})
                    LIMIT 1;
                """).format(or_condition=sql.SQL(" OR ").join(or_clauses))
                cur.execute(lookup_query, lookup_params)
                temp_row = cur.fetchone()
                if temp_row:
                    temp_id = str(temp_row[0])
                    cur.execute(
                        "SELECT id FROM companies WHERE country_code = %(country_code)s AND tax_id = %(tax_id)s;",
                        {"country_code": c.country_code, "tax_id": c.tax_id},
                    )
                    real_row = cur.fetchone()
                    if real_row:
                        real_id = str(real_row[0])
                        if real_id != temp_id:
                            from db.deduplicate import DataIntegrityManager

                            DataIntegrityManager().merge_companies(cur, master_id=real_id, duplicate_id=temp_id)
                    else:
                        cur.execute(
                            """
                            UPDATE companies
                            SET tax_id = %(tax_id)s, vat_id = %(vat_id)s, updated_at = CURRENT_TIMESTAMP
                            WHERE id = %(temp_id)s;
                            """,
                            {"tax_id": c.tax_id, "vat_id": c.vat_id, "temp_id": temp_id},
                        )
        elif c.court_id or c.source_id or c.reg_id:
            or_clauses = []
            real_params: dict[str, Any] = {"country_code": c.country_code}
            if c.court_id:
                or_clauses.append(sql.SQL("court_id = %(court_id)s"))
                real_params["court_id"] = c.court_id
            if c.source_id and c.source_id != c.court_id:
                or_clauses.append(sql.SQL("source_id = %(source_id)s"))
                real_params["source_id"] = c.source_id
            if c.reg_id:
                or_clauses.append(sql.SQL("reg_id = %(reg_id)s"))
                real_params["reg_id"] = c.reg_id

            if or_clauses:
                real_query = sql.SQL("""
                    SELECT tax_id, vat_id FROM companies
                    WHERE country_code = %(country_code)s
                      AND ({or_condition})
                      AND NOT starts_with(tax_id, 'KRS_')
                    LIMIT 1;
                """).format(or_condition=sql.SQL(" OR ").join(or_clauses))
                cur.execute(real_query, real_params)
                existing_real = cur.fetchone()
                if existing_real:
                    c.tax_id = existing_real[0]
                    c.vat_id = existing_real[1]

        # 1. Upsert Company
        company_sql = """
            INSERT INTO companies (
                country_code, source, source_id, legal_form, tax_id, vat_id, reg_id, court_id,
                name, short_name, status, registration_date, start_date, raw_data, updated_at
            )
            VALUES (
                %(country_code)s, %(source)s, %(source_id)s, %(legal_form)s, %(tax_id)s, %(vat_id)s, %(reg_id)s, %(court_id)s,
                %(name)s, %(short_name)s, %(status)s, %(registration_date)s, %(start_date)s, %(raw_data)s, CURRENT_TIMESTAMP
            )
            ON CONFLICT (country_code, tax_id) DO UPDATE SET
                name = EXCLUDED.name,
                short_name = EXCLUDED.short_name,
                status = EXCLUDED.status,
                legal_form = EXCLUDED.legal_form,
                court_id = COALESCE(EXCLUDED.court_id, companies.court_id),
                reg_id = COALESCE(EXCLUDED.reg_id, companies.reg_id),
                vat_id = COALESCE(EXCLUDED.vat_id, companies.vat_id),
                registration_date = CASE
                    WHEN EXCLUDED.registration_date IS NOT NULL AND EXCLUDED.registration_date <= CURRENT_DATE
                         AND (companies.registration_date IS NULL OR companies.registration_date > CURRENT_DATE)
                         THEN EXCLUDED.registration_date
                    WHEN companies.registration_date IS NOT NULL AND companies.registration_date <= CURRENT_DATE
                         AND EXCLUDED.registration_date IS NOT NULL AND EXCLUDED.registration_date <= CURRENT_DATE
                         THEN LEAST(companies.registration_date, EXCLUDED.registration_date)
                    ELSE COALESCE(EXCLUDED.registration_date, companies.registration_date)
                END,
                start_date = CASE
                    WHEN EXCLUDED.start_date IS NOT NULL AND EXCLUDED.start_date <= CURRENT_DATE
                         AND (companies.start_date IS NULL OR companies.start_date > CURRENT_DATE)
                         THEN EXCLUDED.start_date
                    WHEN companies.start_date IS NOT NULL AND companies.start_date <= CURRENT_DATE
                         AND EXCLUDED.start_date IS NOT NULL AND EXCLUDED.start_date <= CURRENT_DATE
                         THEN LEAST(companies.start_date, EXCLUDED.start_date)
                    ELSE COALESCE(EXCLUDED.start_date, companies.start_date)
                END,
                raw_data = EXCLUDED.raw_data,
                updated_at = CURRENT_TIMESTAMP
            RETURNING id;
        """

        cur.execute(
            company_sql,
            {
                "country_code": c.country_code,
                "source": c.source,
                "source_id": c.source_id,
                "legal_form": c.legal_form,
                "tax_id": c.tax_id,
                "vat_id": c.vat_id,
                "reg_id": c.reg_id,
                "court_id": c.court_id,
                "name": c.name,
                "short_name": c.short_name,
                "status": c.status,
                "registration_date": c.registration_date,
                "start_date": c.start_date,
                "raw_data": json.dumps(c.raw_data),
            },
        )
        company_id = cur.fetchone()[0]

        # 2. Upsert Addresses
        address_sql = """
            INSERT INTO addresses (
                company_id, address_type, street, building_no, apartment_no,
                postal_code, city, county, voivodeship, country_code, updated_at
            )
            VALUES (
                %(company_id)s, %(address_type)s, %(street)s, %(building_no)s, %(apartment_no)s,
                %(postal_code)s, %(city)s, %(county)s, %(voivodeship)s, %(country_code)s, CURRENT_TIMESTAMP
            )
            ON CONFLICT (company_id, address_type) DO UPDATE SET
                street = EXCLUDED.street,
                building_no = EXCLUDED.building_no,
                apartment_no = EXCLUDED.apartment_no,
                postal_code = EXCLUDED.postal_code,
                city = EXCLUDED.city,
                county = EXCLUDED.county,
                voivodeship = EXCLUDED.voivodeship,
                country_code = EXCLUDED.country_code,
                updated_at = CURRENT_TIMESTAMP;
        """
        for addr in payload.addresses:
            cur.execute(
                address_sql,
                {
                    "company_id": company_id,
                    "address_type": addr.address_type,
                    "street": addr.street,
                    "building_no": addr.building_no,
                    "apartment_no": addr.apartment_no,
                    "postal_code": addr.postal_code,
                    "city": addr.city,
                    "county": addr.county,
                    "voivodeship": addr.voivodeship,
                    "country_code": addr.country_code,
                },
            )

        # 3. Upsert Industry (PKD/NACE) Codes
        industry_sql = """
            INSERT INTO company_industries (company_id, code, code_type, is_main)
            VALUES (%(company_id)s, %(code)s, %(code_type)s, %(is_main)s)
            ON CONFLICT (company_id, code) DO UPDATE SET
                is_main = EXCLUDED.is_main;
        """
        for ind in payload.industries:
            cur.execute(
                industry_sql,
                {"company_id": company_id, "code": ind.code, "code_type": ind.code_type, "is_main": ind.is_main},
            )

        # 4. Auto-extract raw register contact info if present
        try:
            self.enrichment_pipeline.enrich_from_raw_payload(cur, str(company_id), c.raw_data, source="KRS")
        except Exception as e:
            logger.warning("Failed to extract KRS contact info for company %s: %s", company_id, e)

        return str(company_id)

    def sync_krs_numbers(self, krs_numbers: list[str], filter_sp_z_oo: bool = False) -> int:
        """
        Directly fetches and persists a specific list of KRS numbers.
        """
        print(f"🚀 Starting direct KRS sync for {len(krs_numbers)} entities...")
        total_upserted = 0
        batch_events: list[dict[str, Any]] = []

        with psycopg.connect(self.conn_str) as conn:
            with conn.cursor() as cur:
                for krs in krs_numbers:
                    clean_krs = str(krs).strip().zfill(10)
                    print(f"🔍 Fetching KRS {clean_krs}...")
                    odpis = self.client.get_odpis_aktualny(clean_krs, register="P")
                    if not odpis:
                        print(f"⚠️ KRS {clean_krs} not found in Rejestr Przedsiębiorców (P).")
                        continue

                    # Filter for Sp. z o.o. if requested
                    if filter_sp_z_oo:
                        dp = odpis.dane.dzial1.danePodmiotu if (odpis.dane and odpis.dane.dzial1) else None
                        forma = (dp.formaPrawna or "").upper() if dp else ""
                        if "OGRANICZONĄ" not in forma and forma != "SPÓŁKA Z OGRANICZONĄ ODPOWIEDZIALNOŚCIĄ":
                            print(f"⏭️ Skipping non-LLC entity ({forma}).")
                            continue

                    payload = odpis.to_normalized_payload(odpis.model_dump())
                    comp_id = self.upsert_company(cur, payload)
                    batch_events.append(build_company_event_payload(comp_id, payload))
                    total_upserted += 1
                    print(f"✅ Upserted: {payload.company.name} (ID: {comp_id})")

            conn.commit()

        if batch_events:
            try:
                dispatch_company_events_sync(self.conn_str, "company.created", batch_events)
            except Exception as wh_err:
                print(f"⚠️ Webhook dispatch failed (non-blocking): {wh_err}")

        print(f"\n🎉 Direct KRS sync completed. Upserted: {total_upserted}")
        return total_upserted

    def run_sync(
        self,
        date_from: date | None = None,
        date_to: date | None = None,
        filter_sp_z_oo: bool = False,
        limit: int | None = None,
        delay_between_requests: float = 0.15,
        retry_failed: bool = True,
    ):
        """
        Main execution flow:
        - Calculates date range for incremental sync if not provided.
        - Retries previously failed KRS items whose backoff has expired.
        - Streams batches of changed companies from KRS Hourly Bulletin and OdpisAktualny endpoints.
        - Persists failures to sync_failed_items with exponential backoff and Sentry warnings.
        - Saves to PostgreSQL in transactional batches.
        - Records audit log in sync_logs.
        """
        today = date.today()

        with psycopg.connect(self.conn_str) as conn:
            if not date_from:
                date_from = today

            if not date_to:
                date_to = today

            sync_type = "INCREMENTAL"
            entity_type_info = "Sp. z o.o. only" if filter_sp_z_oo else "All legal forms"
            print(f"🚀 Starting KRS Sync [{sync_type}]: {date_from} -> {date_to} ({entity_type_info})")

            log_id = self.create_sync_log(conn, date_from, date_to, sync_type=sync_type)

            total_fetched = 0
            total_upserted = 0

            # 1. Retry previously failed KRS items before processing fresh bulletin
            if retry_failed:
                try:
                    retry_succ, _retry_fail = self.retry_failed_items(conn, limit=limit or 50)
                    total_upserted += retry_succ
                except Exception as retry_err:
                    print(f"⚠️ [KRS Retry Worker] Error during retry pass: {retry_err}")

            try:
                for raw_batch in self.client.get_changed_companies(
                    date_from=date_from,
                    date_to=date_to,
                    filter_sp_z_oo=filter_sp_z_oo,
                    batch_size=25,
                    delay_between_requests=delay_between_requests,
                    on_error=lambda krs, err: self.record_failed_item(conn, krs, str(err)),
                ):
                    total_fetched += len(raw_batch)

                    batch_events: list[dict[str, Any]] = []
                    with conn.cursor() as cur:
                        for odpis in raw_batch:
                            payload = odpis.to_normalized_payload(odpis.model_dump())
                            comp_id = self.upsert_company(cur, payload)
                            batch_events.append(build_company_event_payload(comp_id, payload))
                            total_upserted += 1

                            if limit and total_upserted >= limit:
                                break

                        # Resolve any pending failure records for KRS numbers successfully ingested in this batch
                        batch_krs_numbers = [
                            odpis.naglowekA.numerKRS
                            for odpis in raw_batch
                            if odpis.naglowekA and odpis.naglowekA.numerKRS
                        ]
                        if batch_krs_numbers:
                            cur.execute(
                                """
                                UPDATE sync_failed_items
                                SET status = 'RESOLVED', resolved_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP
                                WHERE country_code = 'PL' AND source = 'KRS' AND item_id = ANY(%(krs_list)s) AND status = 'PENDING';
                                """,
                                {"krs_list": batch_krs_numbers},
                            )

                        conn.commit()
                        print(f"💾 Persisted batch to DB. Total upserted: {total_upserted}")

                    if batch_events:
                        try:
                            dispatch_company_events_sync(self.conn_str, "company.created", batch_events)
                        except Exception as wh_err:
                            print(f"⚠️ Webhook dispatch failed (non-blocking): {wh_err}")

                    if limit and total_upserted >= limit:
                        print(f"🏁 Reached record limit ({limit}). Stopping sync.")
                        break

                self.finish_sync_log(conn, log_id, "SUCCESS", total_fetched, total_upserted)
                print(f"\n🎉 KRS Sync completed successfully! Fetched: {total_fetched}, Upserted: {total_upserted}")

            except Exception as e:
                print(f"\n❌ KRS Pipeline failed with error: {e}")
                conn.rollback()
                self.finish_sync_log(conn, log_id, "FAILED", total_fetched, total_upserted, error_message=str(e))
                raise e
