import os
import json
from datetime import date, datetime, timedelta
from typing import Optional
import psycopg
from dotenv import load_dotenv

from ceidg_client import CeidgClient
from models import ParsedCompanyPayload

load_dotenv()

DB_HOST = os.getenv("DB_HOST", "localhost")
DB_PORT = int(os.getenv("DB_PORT", 5432))
DB_NAME = os.getenv("DB_NAME", "damdata")
DB_USER = os.getenv("DB_USER", "postgres")
DB_PASS = os.getenv("DB_PASS", "")

CONN_STR = f"host={DB_HOST} port={DB_PORT} dbname={DB_NAME} user={DB_USER} password={DB_PASS}"


class CeidgPipeline:
    """
    Automated ingestion pipeline:
    - Tracks sync state in sync_logs (Incremental Sync)
    - Fetches newly registered companies from CEIDG API
    - Validates data via Pydantic
    - Performs idempotent atomic relational UPSERT into PostgreSQL
    """

    def __init__(self, conn_str: str = CONN_STR):
        self.conn_str = conn_str
        self.client = CeidgClient()

    def get_last_sync_date(self, conn: psycopg.Connection) -> Optional[date]:
        """Retrieves the latest successfully synced date from sync_logs."""
        query = """
            SELECT date_to 
            FROM sync_logs 
            WHERE source = 'CEIDG' AND status = 'SUCCESS' AND date_to IS NOT NULL
            ORDER BY finished_at DESC 
            LIMIT 1;
        """
        with conn.cursor() as cur:
            cur.execute(query)
            row = cur.fetchone()
            if row and row[0]:
                return row[0]
        return None

    def create_sync_log(self, conn: psycopg.Connection, date_from: Optional[date], date_to: Optional[date]) -> str:
        """Creates a new sync log entry in IN_PROGRESS status."""
        query = """
            INSERT INTO sync_logs (country_code, source, sync_type, status, date_from, date_to, started_at)
            VALUES ('PL', 'CEIDG', 'INCREMENTAL', 'IN_PROGRESS', %s, %s, CURRENT_TIMESTAMP)
            RETURNING id;
        """
        with conn.cursor() as cur:
            cur.execute(query, (date_from, date_to))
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
        error_message: Optional[str] = None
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

    def upsert_company(self, cur: psycopg.Cursor, payload: ParsedCompanyPayload) -> str:
        """
        Idempotently inserts or updates a company, its addresses, and industry codes in a single transaction.
        Returns the company UUID.
        """
        c = payload.company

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
                reg_id = COALESCE(EXCLUDED.reg_id, companies.reg_id),
                vat_id = COALESCE(EXCLUDED.vat_id, companies.vat_id),
                registration_date = COALESCE(EXCLUDED.registration_date, companies.registration_date),
                start_date = COALESCE(EXCLUDED.start_date, companies.start_date),
                raw_data = EXCLUDED.raw_data,
                updated_at = CURRENT_TIMESTAMP
            RETURNING id;
        """

        cur.execute(company_sql, {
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
            "raw_data": json.dumps(c.raw_data)
        })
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
            cur.execute(address_sql, {
                "company_id": company_id,
                "address_type": addr.address_type,
                "street": addr.street,
                "building_no": addr.building_no,
                "apartment_no": addr.apartment_no,
                "postal_code": addr.postal_code,
                "city": addr.city,
                "county": addr.county,
                "voivodeship": addr.voivodeship,
                "country_code": addr.country_code
            })

        # 3. Upsert Industry (PKD/NACE) Codes
        industry_sql = """
            INSERT INTO company_industries (company_id, code, code_type, is_main)
            VALUES (%(company_id)s, %(code)s, %(code_type)s, %(is_main)s)
            ON CONFLICT (company_id, code) DO UPDATE SET
                is_main = EXCLUDED.is_main;
        """
        for ind in payload.industries:
            cur.execute(industry_sql, {
                "company_id": company_id,
                "code": ind.code,
                "code_type": ind.code_type,
                "is_main": ind.is_main
            })

        return str(company_id)

    def run_sync(
        self,
        date_from: Optional[date] = None,
        date_to: Optional[date] = None,
        page_size: int = 25,
        max_pages: Optional[int] = None,
        full_history: bool = False
    ):
        """
        Main execution flow:
        - Calculates date range for incremental sync if not provided.
        - If full_history=True, fetches all companies without date constraints.
        - Streams batches from CEIDG API.
        - Saves to PostgreSQL in transactional batches.
        - Records audit log.
        """
        today = date.today()
        sync_type = "FULL" if full_history else "INCREMENTAL"

        with psycopg.connect(self.conn_str) as conn:
            # Determine sync dates
            if not full_history and not date_from:
                last_date = self.get_last_sync_date(conn)
                if last_date:
                    # Sync from the last date (overlap of 1 day to catch any late registrations)
                    date_from = last_date - timedelta(days=1)
                else:
                    # Default to last 2 days if first time running
                    date_from = today - timedelta(days=2)

            if not full_history and not date_to:
                date_to = today

            date_info = f"{date_from} -> {date_to}" if date_from else "ALL HISTORY (NO DATE LIMIT)"
            print(f"🚀 Starting CEIDG Sync [{sync_type}]: {date_info}")
            log_id = self.create_sync_log(conn, date_from, date_to)

            total_fetched = 0
            total_upserted = 0

            try:
                # Stream paginated batches from API
                for raw_batch in self.client.get_new_companies(
                    date_from=date_from,
                    date_to=date_to,
                    page_size=page_size,
                    max_pages=max_pages
                ):
                    total_fetched += len(raw_batch)

                    with conn.cursor() as cur:
                        for raw_model in raw_batch:
                            # Transform to normalized payload
                            payload = raw_model.to_normalized_payload(raw_model.model_dump())
                            
                            # Perform idempotent database upsert
                            self.upsert_company(cur, payload)
                            total_upserted += 1

                        conn.commit()
                        print(f"💾 Persisted batch to DB. Total upserted: {total_upserted}")

                self.finish_sync_log(conn, log_id, "SUCCESS", total_fetched, total_upserted)
                print(f"\n🎉 Sync completed successfully! Fetched: {total_fetched}, Upserted: {total_upserted}")

            except Exception as e:
                print(f"\n❌ Pipeline failed with error: {e}")
                conn.rollback()
                self.finish_sync_log(conn, log_id, "FAILED", total_fetched, total_upserted, error_message=str(e))
                raise e


if __name__ == "__main__":
    pipeline = CeidgPipeline()
    # Test run: sync today's & yesterday's newly registered companies (max 2 pages for test)
    pipeline.run_sync(
        date_from=date.today() - timedelta(days=2),
        date_to=date.today(),
        page_size=25,
        max_pages=2
    )
