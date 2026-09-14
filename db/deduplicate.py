"""
Deduplication and Data Integrity Module for DamData.
Scans, audits, and safely merges duplicate company records across multiple government registers.
"""

import argparse
import os
from typing import Any

import psycopg
from dotenv import load_dotenv

load_dotenv()

DB_HOST = os.getenv("DB_HOST", "localhost")
DB_PORT = int(os.getenv("DB_PORT", 5432))
DB_NAME = os.getenv("DB_NAME", "damdata")
DB_USER = os.getenv("DB_USER", "postgres")
DB_PASS = os.getenv("DB_PASS", "")

CONN_STR = f"host={DB_HOST} port={DB_PORT} dbname={DB_NAME} user={DB_USER} password={DB_PASS}"


class DataIntegrityManager:
    """
    Manages deduplication, index validation, and cross-register entity resolution.
    """

    def __init__(self, conn_str: str = CONN_STR):
        self.conn_str = conn_str

    def find_duplicate_court_ids(self, conn: psycopg.Connection) -> list[tuple[str, int, list[str]]]:
        """
        Finds records with the same KRS/court_id but different tax_ids.
        Returns list of (court_id, count, [company_ids]).
        """
        query = """
            SELECT court_id, COUNT(*), array_agg(id::text)
            FROM companies
            WHERE court_id IS NOT NULL AND court_id != ''
            GROUP BY country_code, court_id
            HAVING COUNT(*) > 1;
        """
        with conn.cursor() as cur:
            cur.execute(query)
            return cur.fetchall()

    def find_duplicate_reg_ids(self, conn: psycopg.Connection) -> list[tuple[str, int, list[str]]]:
        """
        Finds records with the same REGON/reg_id but different tax_ids.
        Returns list of (reg_id, count, [company_ids]).
        """
        query = """
            SELECT reg_id, COUNT(*), array_agg(id::text)
            FROM companies
            WHERE reg_id IS NOT NULL AND reg_id != ''
            GROUP BY country_code, reg_id
            HAVING COUNT(*) > 1;
        """
        with conn.cursor() as cur:
            cur.execute(query)
            return cur.fetchall()

    def find_temporary_tax_id_duplicates(self, conn: psycopg.Connection) -> list[dict[str, Any]]:
        """
        Finds records with fallback temporary IDs (e.g. 'CEIDG_%' or 'KRS_%') that share
        the same source_id, REGON, court_id, or shared contact details with an existing real record.
        """
        query = """
            SELECT DISTINCT temp_id, temp_tax_id, temp_name, real_id, real_tax_id, real_name
            FROM (
                -- 1. Source ID match
                SELECT c1.id AS temp_id, c1.tax_id AS temp_tax_id, c1.name AS temp_name,
                       c2.id AS real_id, c2.tax_id AS real_tax_id, c2.name AS real_name
                FROM companies c1
                JOIN companies c2 ON c1.source_id = c2.source_id AND c1.country_code = c2.country_code AND c1.id != c2.id
                WHERE (starts_with(c1.tax_id, 'CEIDG_') OR starts_with(c1.tax_id, 'KRS_'))
                  AND NOT starts_with(c2.tax_id, 'CEIDG_') AND NOT starts_with(c2.tax_id, 'KRS_')
                  AND c1.source_id IS NOT NULL AND c1.source_id != ''

                UNION ALL

                -- 2. REGON match
                SELECT c1.id AS temp_id, c1.tax_id AS temp_tax_id, c1.name AS temp_name,
                       c2.id AS real_id, c2.tax_id AS real_tax_id, c2.name AS real_name
                FROM companies c1
                JOIN companies c2 ON c1.reg_id = c2.reg_id AND c1.country_code = c2.country_code AND c1.id != c2.id
                WHERE (starts_with(c1.tax_id, 'CEIDG_') OR starts_with(c1.tax_id, 'KRS_'))
                  AND NOT starts_with(c2.tax_id, 'CEIDG_') AND NOT starts_with(c2.tax_id, 'KRS_')
                  AND c1.reg_id IS NOT NULL AND c1.reg_id != ''

                UNION ALL

                -- 3. Court ID match
                SELECT c1.id AS temp_id, c1.tax_id AS temp_tax_id, c1.name AS temp_name,
                       c2.id AS real_id, c2.tax_id AS real_tax_id, c2.name AS real_name
                FROM companies c1
                JOIN companies c2 ON c1.court_id = c2.court_id AND c1.country_code = c2.country_code AND c1.id != c2.id
                WHERE (starts_with(c1.tax_id, 'CEIDG_') OR starts_with(c1.tax_id, 'KRS_'))
                  AND NOT starts_with(c2.tax_id, 'CEIDG_') AND NOT starts_with(c2.tax_id, 'KRS_')
                  AND c1.court_id IS NOT NULL AND c1.court_id != ''

                UNION ALL

                -- 4. Shared contact match
                SELECT c1.id AS temp_id, c1.tax_id AS temp_tax_id, c1.name AS temp_name,
                       c2.id AS real_id, c2.tax_id AS real_tax_id, c2.name AS real_name
                FROM companies c1
                JOIN company_contacts cc1 ON cc1.company_id = c1.id
                JOIN company_contacts cc2 ON cc1.value = cc2.value AND cc1.contact_type = cc2.contact_type
                JOIN companies c2 ON cc2.company_id = c2.id AND c1.id != c2.id AND c1.country_code = c2.country_code
                WHERE (starts_with(c1.tax_id, 'CEIDG_') OR starts_with(c1.tax_id, 'KRS_'))
                  AND NOT starts_with(c2.tax_id, 'CEIDG_') AND NOT starts_with(c2.tax_id, 'KRS_')
                  AND cc1.contact_type IN ('PHONE', 'MOBILE', 'EMAIL')
            ) matches;
        """
        with conn.cursor() as cur:
            cur.execute(query)
            rows = cur.fetchall()
            return [
                {
                    "temp_id": str(row[0]),
                    "temp_tax_id": row[1],
                    "temp_name": row[2],
                    "real_id": str(row[3]),
                    "real_tax_id": row[4],
                    "real_name": row[5],
                }
                for row in rows
            ]

    def merge_companies(self, cur: psycopg.Cursor, master_id: str, duplicate_id: str):
        """
        Safely merges duplicate_id into master_id:
        - Re-associates addresses without conflict.
        - Re-associates industries without conflict.
        - Re-associates VAT enrichment.
        - Re-associates contacts without conflict (merging verification & confidence).
        - Re-associates socials without conflict.
        - Re-associates enrichment state.
        - Preserves missing core fields (source_id, reg_id, court_id) on master.
        - Deletes duplicate_id record.
        """
        # 1. Merge Addresses
        cur.execute(
            """
            INSERT INTO addresses (company_id, address_type, street, building_no, apartment_no, postal_code, city, county, voivodeship, country_code)
            SELECT %s, address_type, street, building_no, apartment_no, postal_code, city, county, voivodeship, country_code
            FROM addresses
            WHERE company_id = %s
            ON CONFLICT (company_id, address_type) DO UPDATE SET
                street = COALESCE(NULLIF(TRIM(addresses.street), ''), EXCLUDED.street),
                building_no = COALESCE(NULLIF(TRIM(addresses.building_no), ''), EXCLUDED.building_no),
                apartment_no = COALESCE(NULLIF(TRIM(addresses.apartment_no), ''), EXCLUDED.apartment_no),
                postal_code = COALESCE(NULLIF(TRIM(addresses.postal_code), ''), EXCLUDED.postal_code),
                city = COALESCE(NULLIF(TRIM(addresses.city), ''), EXCLUDED.city),
                county = COALESCE(NULLIF(TRIM(addresses.county), ''), EXCLUDED.county),
                voivodeship = COALESCE(NULLIF(TRIM(addresses.voivodeship), ''), EXCLUDED.voivodeship);
        """,
            (master_id, duplicate_id),
        )

        # 2. Merge Industries
        cur.execute(
            """
            INSERT INTO company_industries (company_id, code, code_type, is_main)
            SELECT %s, code, code_type, is_main
            FROM company_industries
            WHERE company_id = %s
            ON CONFLICT (company_id, code) DO UPDATE SET
                is_main = company_industries.is_main OR EXCLUDED.is_main;
        """,
            (master_id, duplicate_id),
        )

        # 3. Merge VAT enrichment
        cur.execute(
            """
            UPDATE company_vat_enrichment
            SET company_id = %s
            WHERE company_id = %s
              AND NOT EXISTS (SELECT 1 FROM company_vat_enrichment WHERE company_id = %s);
        """,
            (master_id, duplicate_id, master_id),
        )

        # 4. Merge Company Contacts
        cur.execute(
            """
            INSERT INTO company_contacts (
                company_id, contact_type, value, label, source,
                is_verified, is_primary, is_custom_domain, confidence_score
            )
            SELECT
                %s, contact_type, value, label, source,
                is_verified, is_primary, is_custom_domain, confidence_score
            FROM company_contacts
            WHERE company_id = %s
            ON CONFLICT (company_id, contact_type, value) DO UPDATE SET
                is_verified = company_contacts.is_verified OR EXCLUDED.is_verified,
                confidence_score = GREATEST(company_contacts.confidence_score, EXCLUDED.confidence_score);
        """,
            (master_id, duplicate_id),
        )

        # 5. Merge Company Socials
        cur.execute(
            """
            INSERT INTO company_socials (company_id, platform, profile_url, handle)
            SELECT %s, platform, profile_url, handle
            FROM company_socials
            WHERE company_id = %s
            ON CONFLICT (company_id, platform, profile_url) DO NOTHING;
        """,
            (master_id, duplicate_id),
        )

        # 6. Merge Enrichment State
        cur.execute(
            """
            UPDATE company_enrichment_state
            SET company_id = %s
            WHERE company_id = %s
              AND NOT EXISTS (SELECT 1 FROM company_enrichment_state WHERE company_id = %s);
        """,
            (master_id, duplicate_id, master_id),
        )

        # 7. Preserve missing core identifiers on master if duplicate had them
        cur.execute(
            """
            UPDATE companies m
            SET source_id = COALESCE(NULLIF(TRIM(m.source_id), ''), d.source_id),
                reg_id = COALESCE(NULLIF(TRIM(m.reg_id), ''), d.reg_id),
                court_id = COALESCE(NULLIF(TRIM(m.court_id), ''), d.court_id)
            FROM companies d
            WHERE m.id = %s AND d.id = %s;
        """,
            (master_id, duplicate_id),
        )

        # 8. Delete the duplicate company (cascades any remaining orphan records)
        cur.execute("DELETE FROM companies WHERE id = %s;", (duplicate_id,))

    def scan_and_report(self) -> dict[str, Any]:
        """Scans database for duplicate clusters and reports findings."""
        with psycopg.connect(self.conn_str) as conn:
            dup_krs = self.find_duplicate_court_ids(conn)
            dup_regon = self.find_duplicate_reg_ids(conn)
            dup_temp = self.find_temporary_tax_id_duplicates(conn)

            print("🔍 === DAMDATA DEDUPLICATION AUDIT REPORT ===")
            print(f"📌 Duplicate KRS numbers: {len(dup_krs)}")
            for krs, count, ids in dup_krs:
                print(f"   -> KRS {krs}: {count} records {ids}")

            print(f"📌 Duplicate REGON numbers: {len(dup_regon)}")
            for reg, count, ids in dup_regon:
                print(f"   -> REGON {reg}: {count} records {ids}")

            print(f"📌 Temporary fallback IDs matching real records: {len(dup_temp)}")
            for item in dup_temp:
                print(
                    f"   -> Temp [{item['temp_tax_id']}] {item['temp_name']} -> Real [{item['real_tax_id']}] {item['real_name']}"
                )

            total_issues = len(dup_krs) + len(dup_regon) + len(dup_temp)
            if total_issues == 0:
                print("\n✅ Database is 100% clean and deduplicated. No duplicate clusters found!")
            else:
                print(f"\n⚠️ Total duplicate clusters detected: {total_issues}")

            return {
                "duplicate_krs": dup_krs,
                "duplicate_regon": dup_regon,
                "duplicate_temp": dup_temp,
                "total_issues": total_issues,
            }

    def repair_registration_dates(self, conn, commit: bool = True) -> int:
        """Repairs historical registration dates by checking true creation dates in raw_data."""
        query = """
        WITH candidates AS (
            SELECT
                id,
                registration_date,
                COALESCE(
                    -- CEIDG
                    NULLIF(raw_data->>'dataZalozenia', '')::date,
                    NULLIF(raw_data->>'dataRozpoczecia', '')::date,
                    -- KRS
                    CASE
                        WHEN raw_data->'naglowekA'->>'dataRejestracjiWKRS' ~ '^[0-9]{2}\\.[0-9]{2}\\.[0-9]{4}$'
                        THEN to_date(raw_data->'naglowekA'->>'dataRejestracjiWKRS', 'DD.MM.YYYY')
                        WHEN raw_data->'naglowekA'->>'dataRejestracjiWKRS' ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'
                        THEN (raw_data->'naglowekA'->>'dataRejestracjiWKRS')::date
                        ELSE NULL
                    END
                ) AS true_date
            FROM companies
            WHERE raw_data IS NOT NULL
        )
        UPDATE companies c
        SET registration_date = cand.true_date,
            updated_at = CURRENT_TIMESTAMP
        FROM candidates cand
        WHERE c.id = cand.id
          AND cand.true_date IS NOT NULL
          AND (c.registration_date IS NULL OR cand.true_date < c.registration_date);
        """
        with conn.cursor() as cur:
            cur.execute(query)
            repaired = cur.rowcount if isinstance(cur.rowcount, int) else 0
            if commit:
                conn.commit()
            if repaired > 0:
                print(f"🔧 Repaired {repaired} company records with restored historical registration dates.")
            return repaired

    def auto_fix(self) -> int:
        """Resolves temporary ID duplicates and repairs corrupted historical dates."""
        with psycopg.connect(self.conn_str) as conn:
            repaired_dates = self.repair_registration_dates(conn, commit=False)
            repaired_int = repaired_dates if isinstance(repaired_dates, int) else 0

            dup_temp = self.find_temporary_tax_id_duplicates(conn)
            if not dup_temp:
                if repaired_int > 0:
                    conn.commit()
                else:
                    print("✅ No temporary duplicates or date repairs needed.")
                return repaired_int

            fixed_count = 0
            with conn.cursor() as cur:
                for item in dup_temp:
                    print(f"🔧 Merging temporary record {item['temp_id']} into real record {item['real_id']}...")
                    self.merge_companies(cur, master_id=item["real_id"], duplicate_id=item["temp_id"])
                    fixed_count += 1
            conn.commit()

            print(f"🎉 Successfully merged and deduplicated {fixed_count} records.")
            return fixed_count + repaired_dates


def main():
    parser = argparse.ArgumentParser(description="DamData Deduplication and Data Integrity Tool")
    parser.add_argument("--scan", action="store_true", help="Scan database for duplicates and print audit report.")
    parser.add_argument(
        "--fix", action="store_true", help="Automatically merge temporary fallback duplicates into real records."
    )

    args = parser.parse_args()
    manager = DataIntegrityManager()

    if args.fix:
        manager.auto_fix()
    else:
        manager.scan_and_report()


if __name__ == "__main__":
    main()
