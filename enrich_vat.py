"""
VAT Enricher Module: Verifies taxpayer VAT status using the official Ministry of Finance (MF) White List API.
Saves results and verified bank accounts into the company_vat_enrichment table.
"""
import os
import time
import json
import argparse
from datetime import date, datetime
from typing import List, Dict, Optional, Tuple
import httpx
import psycopg
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_exception_type
from dotenv import load_dotenv

from models import MfVatSubjectRaw, VatEnrichmentCreate

load_dotenv()

DB_HOST = os.getenv("DB_HOST", "localhost")
DB_PORT = int(os.getenv("DB_PORT", 5432))
DB_NAME = os.getenv("DB_NAME", "damdata")
DB_USER = os.getenv("DB_USER", "postgres")
DB_PASS = os.getenv("DB_PASS", "")

CONN_STR = f"host={DB_HOST} port={DB_PORT} dbname={DB_NAME} user={DB_USER} password={DB_PASS}"
MF_API_URL = "https://wl-api.mf.gov.pl/api/search"


class MfRateLimitException(Exception):
    """Raised when MF API returns 429 Too Many Requests."""
    pass


class VatWhitelistClient:
    """
    Client for the Polish Ministry of Finance (MF) VAT White List API.
    Supports single and batch (up to 30 NIPs) queries with automatic retries and rate limit handling.
    """

    def __init__(self, timeout: float = 30.0):
        self.timeout = timeout
        self.headers = {
            "Accept": "application/json",
            "User-Agent": "DamData-VatEnricher/1.0"
        }

    @retry(
        retry=retry_if_exception_type((MfRateLimitException, httpx.NetworkError, httpx.TimeoutException)),
        wait=wait_exponential(multiplier=2, min=2, max=60),
        stop=stop_after_attempt(5),
        reraise=True
    )
    def check_nips_batch(self, nips: List[str], check_date: Optional[date] = None) -> Tuple[Dict[str, MfVatSubjectRaw], Optional[str]]:
        """
        Queries up to 30 NIPs simultaneously using the batch endpoint.
        Returns a mapping of NIP -> MfVatSubjectRaw and the MF requestId.
        """
        if not nips:
            return {}, None

        # Clean NIPs (digits only, max 30)
        clean_nips = [nip.replace("-", "").strip() for nip in nips[:30] if nip]
        nips_param = ",".join(clean_nips)
        d_str = (check_date or date.today()).strftime("%Y-%m-%d")

        url = f"{MF_API_URL}/nips/{nips_param}"
        params = {"date": d_str}

        with httpx.Client(timeout=self.timeout) as client:
            response = client.get(url, headers=self.headers, params=params)

            if response.status_code == 429:
                print("⏳ [MF API] Rate limit reached (429). Backing off with Tenacity...")
                raise MfRateLimitException("MF White List Rate Limit exceeded.")

            if response.status_code != 200:
                print(f"⚠️ [MF API Error {response.status_code}]: {response.text}")
                response.raise_for_status()

            data = response.json()
            result = data.get("result", {})
            request_id = result.get("requestId")
            subjects = result.get("subjects", [])

            nip_map: Dict[str, MfVatSubjectRaw] = {}
            for item in subjects:
                subj = MfVatSubjectRaw(**item)
                if subj.nip:
                    nip_map[subj.nip] = subj

            return nip_map, request_id

    def check_single_nip(self, nip: str, check_date: Optional[date] = None) -> Tuple[Optional[MfVatSubjectRaw], Optional[str]]:
        """Fallback single NIP query."""
        clean_nip = nip.replace("-", "").strip()
        d_str = (check_date or date.today()).strftime("%Y-%m-%d")
        url = f"{MF_API_URL}/nip/{clean_nip}"
        params = {"date": d_str}

        with httpx.Client(timeout=self.timeout) as client:
            response = client.get(url, headers=self.headers, params=params)
            if response.status_code == 429:
                raise MfRateLimitException("MF White List Rate Limit exceeded.")
            if response.status_code != 200:
                return None, None

            data = response.json()
            result = data.get("result", {})
            request_id = result.get("requestId")
            subject_data = result.get("subject")
            if subject_data:
                return MfVatSubjectRaw(**subject_data), request_id
            return None, request_id


class VatEnricher:
    """
    Orchestrates finding unverified companies in PostgreSQL,
    querying the MF White List, and persisting enriched VAT data.
    """

    def __init__(self, conn_str: str = CONN_STR):
        self.conn_str = conn_str
        self.client = VatWhitelistClient()

    def get_companies_to_verify(
        self,
        conn: psycopg.Connection,
        limit: Optional[int] = None,
        days_stale: int = 30
    ) -> List[Tuple[str, str]]:
        """
        Finds companies needing VAT verification:
        - Must have a valid 10-digit NIP
        - Not verified yet OR verified more than `days_stale` days ago
        Returns list of (company_id, nip).
        """
        query = f"""
            SELECT c.id, c.tax_id
            FROM companies c
            LEFT JOIN company_vat_enrichment v ON c.id = v.company_id
            WHERE c.country_code = 'PL'
              AND c.tax_id ~ '^[0-9]{{10}}$'
              AND (v.id IS NULL OR v.checked_at < NOW() - INTERVAL '{days_stale} days')
            ORDER BY c.registration_date DESC NULLS LAST
        """
        if limit:
            query += f" LIMIT {limit}"

        with conn.cursor() as cur:
            cur.execute(query)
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
        cur.execute(sql, {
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
            "raw_data": json.dumps(enrichment.raw_data)
        })

    def run_enrichment(
        self,
        limit: Optional[int] = None,
        batch_size: int = 30,
        days_stale: int = 30,
        delay_between_batches: float = 0.5
    ):
        """Main execution flow for VAT enrichment."""
        # Batch size for MF API cannot exceed 30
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

            # Process in chunks of batch_size
            for i in range(0, total_count, batch_size):
                chunk = companies[i : i + batch_size]
                company_map = {nip: comp_id for comp_id, nip in chunk}
                nips_to_query = list(company_map.keys())

                print(f"📡 Querying MF White List [{i+1}-{min(i+batch_size, total_count)}/{total_count}] NIPs...")

                try:
                    results_map, request_id = self.client.check_nips_batch(nips_to_query)
                except Exception as e:
                    print(f"❌ Failed to fetch batch from MF API: {e}")
                    continue

                with conn.cursor() as cur:
                    for comp_id, nip in chunk:
                        mf_subject = results_map.get(nip)
                        if mf_subject:
                            norm_vat = mf_subject.to_normalized_vat(company_id=comp_id, request_id=request_id)
                        else:
                            # Not found on whitelist -> mark as NOT_REGISTERED
                            norm_vat = VatEnrichmentCreate(
                                company_id=comp_id,
                                nip=nip,
                                vat_status="NOT_REGISTERED",
                                is_vat_active=False,
                                request_id=request_id,
                                raw_data={"status": "NOT_FOUND_IN_WHITE_LIST"}
                            )

                        self.upsert_vat_enrichment(cur, norm_vat)
                        enriched_count += 1
                        if norm_vat.is_vat_active:
                            active_vat_count += 1

                    conn.commit()

                print(f"💾 Persisted batch. Verified: {enriched_count}/{total_count} (Active VAT: {active_vat_count})")

                if delay_between_batches > 0:
                    time.sleep(delay_between_batches)

            print(f"\n🎉 VAT Enrichment finished! Total verified: {enriched_count}, Active VAT payers: {active_vat_count}")


def main():
    parser = argparse.ArgumentParser(description="DamData VAT Whitelist Enricher")
    parser.add_argument("--limit", type=int, default=None, help="Maximum number of entities to verify.")
    parser.add_argument("--batch-size", type=int, default=30, help="Batch size per MF API call (max 30).")
    parser.add_argument("--days-stale", type=int, default=30, help="Re-verify entities older than N days.")
    parser.add_argument("--nip", type=str, default=None, help="Directly verify a single NIP and display result.")

    args = parser.parse_args()

    if args.nip:
        client = VatWhitelistClient()
        print(f"🔍 Checking NIP {args.nip} on MF White List...")
        subject, req_id = client.check_single_nip(args.nip)
        if subject:
            print(f"✅ Found: {subject.name}")
            print(f"   Status VAT: {subject.statusVat}")
            print(f"   Bank accounts: {subject.accountNumbers}")
            print(f"   Request ID: {req_id}")
        else:
            print(f"❌ NIP {args.nip} not registered as active VAT payer.")
        return

    enricher = VatEnricher()
    enricher.run_enrichment(
        limit=args.limit,
        batch_size=args.batch_size,
        days_stale=args.days_stale
    )


if __name__ == "__main__":
    main()
