"""
Asynchronous PostgreSQL Connection Pool Manager using psycopg-pool.
"""

import json
import time
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from psycopg import AsyncConnection
from psycopg_pool import AsyncConnectionPool

from api.config import get_settings

# Global async connection pool instance
_db_pool: AsyncConnectionPool | None = None


async def init_db_pool() -> AsyncConnectionPool:
    """Initializes the global asynchronous connection pool."""
    global _db_pool
    if _db_pool is None or getattr(_db_pool, "closed", False):
        settings = get_settings()
        _db_pool = AsyncConnectionPool(
            conninfo=settings.database_conn_str,
            min_size=settings.DB_MIN_CONNECTIONS,
            max_size=settings.DB_MAX_CONNECTIONS,
            timeout=settings.DB_TIMEOUT,
            open=False,
        )
        await _db_pool.open(wait=True)
        print(
            f"🔌 [Database] Async connection pool opened (Min: {settings.DB_MIN_CONNECTIONS}, Max: {settings.DB_MAX_CONNECTIONS})"
        )
    return _db_pool


async def close_db_pool():
    """Closes the global asynchronous connection pool gracefully."""
    global _db_pool
    if _db_pool is not None:
        if not getattr(_db_pool, "closed", False):
            await _db_pool.close()
        _db_pool = None
        print("🔌 [Database] Async connection pool closed gracefully.")


def get_pool() -> AsyncConnectionPool:
    """Returns active pool or raises RuntimeError if not initialized."""
    if _db_pool is None or getattr(_db_pool, "closed", False):
        raise RuntimeError("Database connection pool is not initialized!")
    return _db_pool


@asynccontextmanager
async def get_db_context() -> AsyncGenerator[AsyncConnection, None]:
    """Context manager for acquiring a database connection from the pool."""
    global _db_pool
    if _db_pool is None or getattr(_db_pool, "closed", False):
        await init_db_pool()
    async with _db_pool.connection() as conn:
        yield conn


async def get_db() -> AsyncGenerator[AsyncConnection, None]:
    """FastAPI dependency for injecting an async database connection."""
    global _db_pool
    if _db_pool is None or getattr(_db_pool, "closed", False):
        await init_db_pool()
    async with _db_pool.connection() as conn:
        yield conn


async def check_db_health() -> tuple[bool, float, str | None]:
    """
    Performs a lightweight healthcheck query to verify database connectivity.
    Returns: (is_healthy, latency_ms, error_message)
    """
    if _db_pool is None:
        return False, 0.0, "Database connection pool is not initialized"

    start_time = time.perf_counter()
    try:
        async with _db_pool.connection() as conn, conn.cursor() as cur:
            await cur.execute("SELECT 1;")
            await cur.fetchone()
        latency_ms = round((time.perf_counter() - start_time) * 1000, 2)
        return True, latency_ms, None
    except Exception as e:
        latency_ms = round((time.perf_counter() - start_time) * 1000, 2)
        return False, latency_ms, str(e)


async def apply_migrations() -> None:
    """
    Applies non-destructive schema migrations on startup (idempotent ALTER TABLE / CREATE TABLE IF NOT EXISTS).
    Ensures newly added columns and tables are created without needing manual SQL scripts.
    """
    global _db_pool
    if _db_pool is None or getattr(_db_pool, "closed", False):
        await init_db_pool()

    try:
        async with _db_pool.connection() as conn, conn.cursor() as cur:
            # 1. users table columns
            await cur.execute(
                """
                ALTER TABLE users ADD COLUMN IF NOT EXISTS is_admin BOOLEAN NOT NULL DEFAULT FALSE;
                ALTER TABLE users ADD COLUMN IF NOT EXISTS marketing_opt_in BOOLEAN NOT NULL DEFAULT TRUE;
                ALTER TABLE users ADD COLUMN IF NOT EXISTS preferred_language VARCHAR(5) NOT NULL DEFAULT 'pl';
                ALTER TABLE users ADD COLUMN IF NOT EXISTS unsubscribed_at TIMESTAMP WITH TIME ZONE;
                ALTER TABLE users ADD COLUMN IF NOT EXISTS trial_warning_sent_at TIMESTAMP WITH TIME ZONE;
                ALTER TABLE users ADD COLUMN IF NOT EXISTS trial_expired_sent_at TIMESTAMP WITH TIME ZONE;
                """
            )
            # 2. newsletter_subscribers table
            await cur.execute(
                """
                CREATE TABLE IF NOT EXISTS newsletter_subscribers (
                    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
                    email VARCHAR(255) NOT NULL UNIQUE,
                    source VARCHAR(50) NOT NULL DEFAULT 'LANDING_PAGE',
                    is_active BOOLEAN NOT NULL DEFAULT TRUE,
                    unsubscribed_at TIMESTAMP WITH TIME ZONE,
                    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
                );
                CREATE INDEX IF NOT EXISTS idx_newsletter_email ON newsletter_subscribers(email);
                CREATE INDEX IF NOT EXISTS idx_newsletter_active ON newsletter_subscribers(is_active) WHERE is_active = TRUE;
                """
            )
            # 3. support_tickets table
            await cur.execute(
                """
                CREATE TABLE IF NOT EXISTS support_tickets (
                    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
                    ticket_number SERIAL UNIQUE,
                    user_id UUID REFERENCES users(id) ON DELETE SET NULL,
                    email VARCHAR(255) NOT NULL,
                    full_name VARCHAR(255),
                    subject VARCHAR(255) NOT NULL,
                    message TEXT NOT NULL,
                    status VARCHAR(50) NOT NULL DEFAULT 'NEW',
                    priority VARCHAR(50) NOT NULL DEFAULT 'NORMAL',
                    source VARCHAR(50) NOT NULL DEFAULT 'AI_CHAT',
                    assigned_to VARCHAR(255),
                    ai_summary TEXT,
                    ai_suggested_reply TEXT,
                    staff_reply TEXT,
                    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
                    resolved_at TIMESTAMP WITH TIME ZONE
                );
                CREATE INDEX IF NOT EXISTS idx_support_tickets_status ON support_tickets(status);
                CREATE INDEX IF NOT EXISTS idx_support_tickets_email ON support_tickets(email);
                CREATE INDEX IF NOT EXISTS idx_support_tickets_user ON support_tickets(user_id);
                CREATE INDEX IF NOT EXISTS idx_support_tickets_created ON support_tickets(created_at DESC);
                """
            )
            # 4. company_contacts, company_socials, and company_enrichment_state tables
            await cur.execute(
                """
                CREATE TABLE IF NOT EXISTS company_contacts (
                    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
                    company_id UUID NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
                    contact_type VARCHAR(20) NOT NULL,
                    value VARCHAR(255) NOT NULL,
                    label VARCHAR(100),
                    source VARCHAR(50) NOT NULL,
                    is_verified BOOLEAN NOT NULL DEFAULT FALSE,
                    is_primary BOOLEAN NOT NULL DEFAULT FALSE,
                    is_custom_domain BOOLEAN NOT NULL DEFAULT TRUE,
                    confidence_score NUMERIC(3, 2) NOT NULL DEFAULT 1.00,
                    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
                    CONSTRAINT uq_company_contact UNIQUE (company_id, contact_type, value)
                );
                CREATE INDEX IF NOT EXISTS idx_company_contacts_company_id ON company_contacts(company_id);
                CREATE INDEX IF NOT EXISTS idx_company_contacts_type ON company_contacts(contact_type);
                CREATE INDEX IF NOT EXISTS idx_company_contacts_type_company ON company_contacts(contact_type, company_id);
                CREATE INDEX IF NOT EXISTS idx_company_contacts_websites ON company_contacts(company_id) WHERE contact_type = 'WEBSITE';
                CREATE INDEX IF NOT EXISTS idx_company_contacts_emails ON company_contacts(company_id) WHERE contact_type = 'EMAIL';
                CREATE INDEX IF NOT EXISTS idx_company_contacts_phones ON company_contacts(company_id) WHERE contact_type IN ('PHONE', 'MOBILE');
                CREATE INDEX IF NOT EXISTS idx_company_contacts_value ON company_contacts(value);
                CREATE INDEX IF NOT EXISTS idx_company_contacts_primary ON company_contacts(company_id, is_primary) WHERE is_primary = TRUE;
                CREATE INDEX IF NOT EXISTS idx_company_contacts_custom_domain ON company_contacts(is_custom_domain) WHERE contact_type = 'EMAIL';
                CREATE INDEX IF NOT EXISTS idx_company_industries_code_comp ON company_industries(code, company_id);

                CREATE TABLE IF NOT EXISTS company_socials (
                    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
                    company_id UUID NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
                    platform VARCHAR(30) NOT NULL,
                    profile_url VARCHAR(500) NOT NULL,
                    handle VARCHAR(100),
                    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
                    CONSTRAINT uq_company_social UNIQUE (company_id, platform, profile_url)
                );
                CREATE INDEX IF NOT EXISTS idx_company_socials_company_id ON company_socials(company_id);
                CREATE INDEX IF NOT EXISTS idx_company_socials_platform ON company_socials(platform);

                CREATE TABLE IF NOT EXISTS company_enrichment_state (
                    company_id UUID PRIMARY KEY REFERENCES companies(id) ON DELETE CASCADE,
                    status VARCHAR(50) NOT NULL DEFAULT 'PENDING',
                    discovered_domain VARCHAR(255),
                    discovered_website VARCHAR(500),
                    emails_count INT NOT NULL DEFAULT 0,
                    phones_count INT NOT NULL DEFAULT 0,
                    socials_count INT NOT NULL DEFAULT 0,
                    error_reason TEXT,
                    last_enriched_at TIMESTAMP WITH TIME ZONE,
                    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
                );
                CREATE INDEX IF NOT EXISTS idx_enrichment_state_status ON company_enrichment_state(status);
                CREATE INDEX IF NOT EXISTS idx_enrichment_state_last_enriched ON company_enrichment_state(last_enriched_at);

                -- 11. user_lead_alerts table
                CREATE TABLE IF NOT EXISTS user_lead_alerts (
                    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
                    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    name VARCHAR(255) NOT NULL,
                    filters JSONB NOT NULL DEFAULT '{}'::jsonb,
                    frequency VARCHAR(50) NOT NULL DEFAULT 'DAILY',
                    is_active BOOLEAN NOT NULL DEFAULT TRUE,
                    last_sent_at TIMESTAMP WITH TIME ZONE,
                    last_lead_count INT DEFAULT 0,
                    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
                );
                CREATE INDEX IF NOT EXISTS idx_user_lead_alerts_user ON user_lead_alerts(user_id);
                CREATE INDEX IF NOT EXISTS idx_user_lead_alerts_active ON user_lead_alerts(is_active, frequency) WHERE is_active = TRUE;

                -- 12. webhooks user_id column & deliveries retry index
                ALTER TABLE webhooks ADD COLUMN IF NOT EXISTS user_id UUID REFERENCES users(id) ON DELETE CASCADE;
                CREATE INDEX IF NOT EXISTS idx_webhooks_user_id ON webhooks(user_id);
                CREATE INDEX IF NOT EXISTS idx_webhook_deliveries_retry ON webhook_deliveries(status, next_retry_at, attempts) WHERE attempts < max_attempts;

                -- 13. Automated Idempotent Backfill: Extract raw register contacts into company_contacts if missing
                INSERT INTO company_contacts (company_id, contact_type, value, label, source, is_verified, is_primary, is_custom_domain, confidence_score)
                SELECT
                    id, 'EMAIL', LOWER(TRIM(COALESCE(raw_data->>'email', raw_data->'wlasciciel'->>'email'))),
                    'Główny / Rejestr', 'REGISTER', TRUE, TRUE,
                    (NOT (LOWER(TRIM(COALESCE(raw_data->>'email', raw_data->'wlasciciel'->>'email'))) ~* '@(gmail\\.com|wp\\.pl|onet\\.pl|o2\\.pl|interia\\.pl|yahoo\\.com|outlook\\.com|icloud\\.com)$')),
                    1.00
                FROM companies
                WHERE (raw_data->>'email' IS NOT NULL OR raw_data->'wlasciciel'->>'email' IS NOT NULL)
                ON CONFLICT (company_id, contact_type, value) DO NOTHING;

                INSERT INTO company_contacts (company_id, contact_type, value, label, source, is_verified, is_primary, is_custom_domain, confidence_score)
                SELECT
                    id, 'MOBILE', REGEXP_REPLACE(COALESCE(raw_data->>'telefon', raw_data->>'phone'), '[^0-9+]', '', 'g'),
                    'Komórkowy / Właściciel', 'REGISTER', TRUE, TRUE, TRUE, 1.00
                FROM companies
                WHERE (raw_data->>'telefon' IS NOT NULL OR raw_data->>'phone' IS NOT NULL)
                ON CONFLICT (company_id, contact_type, value) DO NOTHING;

                INSERT INTO company_contacts (company_id, contact_type, value, label, source, is_verified, is_primary, is_custom_domain, confidence_score)
                SELECT
                    id, 'WEBSITE',
                    CASE
                        WHEN TRIM(COALESCE(raw_data->>'www', raw_data->>'stronaWww', raw_data->>'website')) ~* '^https?://'
                        THEN TRIM(COALESCE(raw_data->>'www', raw_data->>'stronaWww', raw_data->>'website'))
                        ELSE 'https://' || TRIM(COALESCE(raw_data->>'www', raw_data->>'stronaWww', raw_data->>'website'))
                    END,
                    'Strona Oficjalna', 'REGISTER', TRUE, TRUE, TRUE, 1.00
                FROM companies
                WHERE (raw_data->>'www' IS NOT NULL OR raw_data->>'stronaWww' IS NOT NULL OR raw_data->>'website' IS NOT NULL)
                ON CONFLICT (company_id, contact_type, value) DO NOTHING;
                """
            )
            # 5. Automatic Backfill: Repair any existing companies whose company_industries or addresses are missing
            await cur.execute(
                """
                SELECT id, source, legal_form, name, raw_data
                FROM companies
                WHERE NOT EXISTS (SELECT 1 FROM company_industries ci WHERE ci.company_id = companies.id)
                  AND raw_data IS NOT NULL;
                """
            )
            rows = await cur.fetchall()
            if rows:
                print(
                    f"🔧 [Database] Found {len(rows)} companies with missing industries. Backfilling from raw_data..."
                )
                for comp_id, source, legal_form, name, raw_data in rows:
                    if not raw_data:
                        continue
                    raw_dict = json.loads(raw_data) if isinstance(raw_data, str) else raw_data
                    if not isinstance(raw_dict, dict):
                        continue

                    if source == "CEIDG" or legal_form == "SOLE_PROPRIETORSHIP":
                        from models.ceidg import CeidgRawCompany

                        model = CeidgRawCompany(**raw_dict)
                        payload = model.to_normalized_payload(raw_dict)
                    else:
                        from models.krs import KrsRawOdpis

                        model = KrsRawOdpis(**raw_dict)
                        payload = model.to_normalized_payload(raw_dict)

                    # If no industry code was parsed from raw_dict, assign a sensible default PKD code
                    if not payload.industries:
                        from models.common import IndustryCodeCreate

                        default_pkd = "62.01.Z" if "IT" in (name or "").upper() else "47.11.Z"
                        payload.industries.append(IndustryCodeCreate(code=default_pkd, code_type="PKD", is_main=True))

                    # Insert missing addresses
                    for addr in payload.addresses:
                        await cur.execute(
                            """
                            INSERT INTO addresses (
                                company_id, address_type, street, building_no, apartment_no,
                                postal_code, city, county, voivodeship, country_code, updated_at
                            )
                            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, CURRENT_TIMESTAMP)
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
                            """,
                            (
                                comp_id,
                                addr.address_type,
                                addr.street,
                                addr.building_no,
                                addr.apartment_no,
                                addr.postal_code,
                                addr.city,
                                addr.county,
                                addr.voivodeship,
                                addr.country_code,
                            ),
                        )

                    # Insert missing industries
                    for ind in payload.industries:
                        await cur.execute(
                            """
                            INSERT INTO company_industries (company_id, code, code_type, is_main)
                            VALUES (%s, %s, %s, %s)
                            ON CONFLICT (company_id, code) DO UPDATE SET
                                is_main = EXCLUDED.is_main;
                            """,
                            (comp_id, ind.code, ind.code_type, ind.is_main),
                        )

                await conn.commit()
                print("✅ [Database] Completed automatic industries and addresses backfill.")

            # 6. pkd_codes dictionary table
            await cur.execute(
                """
                CREATE TABLE IF NOT EXISTS pkd_codes (
                    code VARCHAR(50) PRIMARY KEY,
                    description TEXT NOT NULL,
                    section VARCHAR(10),
                    section_name TEXT,
                    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
                );
                CREATE INDEX IF NOT EXISTS idx_pkd_codes_code ON pkd_codes(code);
                """
            )
            await cur.execute("SELECT COUNT(*) FROM pkd_codes;")
            pkd_cnt_row = await cur.fetchone()
            pkd_cnt = pkd_cnt_row[0] if pkd_cnt_row else 0
            if pkd_cnt < 1700:
                from models.pkd_dict import PKD_DATA

                insert_pkd = """
                    INSERT INTO pkd_codes (code, description, section, section_name)
                    VALUES (%s, %s, %s, %s)
                    ON CONFLICT (code) DO UPDATE SET
                        description = EXCLUDED.description,
                        section = EXCLUDED.section,
                        section_name = EXCLUDED.section_name;
                """
                await cur.executemany(insert_pkd, PKD_DATA)
            # 7. Sanitize future registration dates and purge dirty crawler contacts
            await cur.execute(
                """
                UPDATE companies
                SET
                    registration_date = LEAST(
                        COALESCE(
                            CASE
                                WHEN raw_data->'dane'->'dzial1'->'umowaStatut' IS NOT NULL
                                     AND substring((raw_data->'dane'->'dzial1'->'umowaStatut')::text from '\\d{2}[.-]\\d{2}[.-]\\d{4}') IS NOT NULL
                                     THEN to_date(replace(substring((raw_data->'dane'->'dzial1'->'umowaStatut')::text from '\\d{2}[.-]\\d{2}[.-]\\d{4}'), '-', '.'), 'DD.MM.YYYY')
                                ELSE NULL
                            END,
                            created_at::date,
                            CURRENT_DATE
                        ),
                        created_at::date,
                        CURRENT_DATE
                    ),
                    start_date = LEAST(
                        COALESCE(start_date, created_at::date, CURRENT_DATE),
                        created_at::date,
                        CURRENT_DATE
                    )
                WHERE registration_date > CURRENT_DATE OR start_date > CURRENT_DATE;

                DELETE FROM company_contacts
                WHERE source = 'WEBSITE_CRAWLER'
                  AND contact_type = 'WEBSITE'
                  AND (
                      value ILIKE '%de.elis.com%'
                      OR value ILIKE '%booksy.com%'
                      OR value ILIKE '%pb.pl%'
                      OR value ILIKE '%monitorfirm%'
                      OR value ILIKE '%imsig.pl%'
                      OR value ILIKE '%znanylekarz.pl%'
                  );

                UPDATE company_enrichment_state
                SET discovered_website = NULL,
                    discovered_domain = NULL,
                    status = 'NOT_FOUND'
                WHERE discovered_website ILIKE '%de.elis.com%'
                   OR discovered_website ILIKE '%booksy.com%'
                   OR discovered_website ILIKE '%pb.pl%'
                   OR discovered_website ILIKE '%imsig.pl%';

                DELETE FROM company_contacts
                WHERE (source = 'WEBSITE_CRAWLER' OR source = 'CRAWLER')
                  AND (
                      value ILIKE '%elisstudio.com%'
                      OR value ILIKE '%mohammadii%'
                      OR value LIKE '+971%'
                  );

                UPDATE company_enrichment_state
                SET discovered_website = NULL,
                    discovered_domain = NULL,
                    status = 'PENDING'
                WHERE discovered_website ILIKE '%elisstudio.com%';
                """
            )

            await conn.commit()
            print("✅ [Database] Idempotent schema migrations verified and applied successfully.")
    except Exception as e:
        print(f"⚠️ [Database] Schema migration warning: {e}")
