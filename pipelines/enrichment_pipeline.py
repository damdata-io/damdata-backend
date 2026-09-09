"""
Data Enrichment Pipeline for Captured Business Entities.
Handles Register Contact Extraction, Web Crawler Execution, and Relational Database Upserts.
"""

import os
from typing import Any

import psycopg
from dotenv import load_dotenv

from clients.enrichment_client import (
    EnrichmentExtractor,
    is_aggregator_or_directory_domain,
)
from models.common import (
    CompanyContactCreate,
    CompanyEnrichmentStateCreate,
    CompanySocialCreate,
)

load_dotenv()

DB_HOST = os.getenv("DB_HOST", "localhost")
DB_PORT = int(os.getenv("DB_PORT", 5432))
DB_NAME = os.getenv("DB_NAME", "damdata")
DB_USER = os.getenv("DB_USER", "postgres")
DB_PASS = os.getenv("DB_PASS", "")

CONN_STR = f"host={DB_HOST} port={DB_PORT} dbname={DB_NAME} user={DB_USER} password={DB_PASS}"


class EnrichmentPipeline:
    """
    Orchestrator for company contact and digital footprint enrichment.
    """

    def __init__(self, conn_str: str = CONN_STR):
        self.conn_str = conn_str
        self.extractor = EnrichmentExtractor()

    def upsert_contact(self, cur: psycopg.Cursor, contact: CompanyContactCreate) -> None:
        """Idempotently saves or updates a company contact record."""
        sql = """
            INSERT INTO company_contacts (
                company_id, contact_type, value, label, source, is_verified, is_primary, is_custom_domain, confidence_score, updated_at
            )
            VALUES (
                %(company_id)s, %(contact_type)s, %(value)s, %(label)s, %(source)s, %(is_verified)s, %(is_primary)s, %(is_custom_domain)s, %(confidence_score)s, CURRENT_TIMESTAMP
            )
            ON CONFLICT (company_id, contact_type, value) DO UPDATE SET
                label = COALESCE(EXCLUDED.label, company_contacts.label),
                is_verified = EXCLUDED.is_verified,
                is_primary = EXCLUDED.is_primary,
                is_custom_domain = EXCLUDED.is_custom_domain,
                confidence_score = EXCLUDED.confidence_score,
                updated_at = CURRENT_TIMESTAMP;
        """
        cur.execute(
            sql,
            {
                "company_id": contact.company_id,
                "contact_type": contact.contact_type,
                "value": contact.value,
                "label": contact.label,
                "source": contact.source,
                "is_verified": contact.is_verified,
                "is_primary": contact.is_primary,
                "is_custom_domain": contact.is_custom_domain,
                "confidence_score": contact.confidence_score,
            },
        )

    async def upsert_contact_async(self, cur: Any, contact: CompanyContactCreate) -> None:
        """Idempotently saves or updates a company contact record on an async cursor."""
        sql = """
            INSERT INTO company_contacts (
                company_id, contact_type, value, label, source, is_verified, is_primary, is_custom_domain, confidence_score, updated_at
            )
            VALUES (
                %(company_id)s, %(contact_type)s, %(value)s, %(label)s, %(source)s, %(is_verified)s, %(is_primary)s, %(is_custom_domain)s, %(confidence_score)s, CURRENT_TIMESTAMP
            )
            ON CONFLICT (company_id, contact_type, value) DO UPDATE SET
                label = COALESCE(EXCLUDED.label, company_contacts.label),
                is_verified = EXCLUDED.is_verified,
                is_primary = EXCLUDED.is_primary,
                is_custom_domain = EXCLUDED.is_custom_domain,
                confidence_score = EXCLUDED.confidence_score,
                updated_at = CURRENT_TIMESTAMP;
        """
        await cur.execute(
            sql,
            {
                "company_id": contact.company_id,
                "contact_type": contact.contact_type,
                "value": contact.value,
                "label": contact.label,
                "source": contact.source,
                "is_verified": contact.is_verified,
                "is_primary": contact.is_primary,
                "is_custom_domain": contact.is_custom_domain,
                "confidence_score": contact.confidence_score,
            },
        )

    def upsert_social(self, cur: psycopg.Cursor, social: CompanySocialCreate) -> None:
        """Idempotently records social media profile links."""
        sql = """
            INSERT INTO company_socials (
                company_id, platform, profile_url, handle
            )
            VALUES (
                %(company_id)s, %(platform)s, %(profile_url)s, %(handle)s
            )
            ON CONFLICT (company_id, platform, profile_url) DO NOTHING;
        """
        cur.execute(
            sql,
            {
                "company_id": social.company_id,
                "platform": social.platform,
                "profile_url": social.profile_url,
                "handle": social.handle,
            },
        )

    async def upsert_social_async(self, cur: Any, social: CompanySocialCreate) -> None:
        """Idempotently records social media profile links on an async cursor."""
        sql = """
            INSERT INTO company_socials (
                company_id, platform, profile_url, handle
            )
            VALUES (
                %(company_id)s, %(platform)s, %(profile_url)s, %(handle)s
            )
            ON CONFLICT (company_id, platform, profile_url) DO NOTHING;
        """
        await cur.execute(
            sql,
            {
                "company_id": social.company_id,
                "platform": social.platform,
                "profile_url": social.profile_url,
                "handle": social.handle,
            },
        )

    def upsert_enrichment_state(self, cur: psycopg.Cursor, state: CompanyEnrichmentStateCreate) -> None:
        """Tracks the enrichment status, discovered domain, and contact counts."""
        sql = """
            INSERT INTO company_enrichment_state (
                company_id, status, discovered_domain, discovered_website, emails_count, phones_count, socials_count, error_reason, last_enriched_at, updated_at
            )
            VALUES (
                %(company_id)s, %(status)s, %(discovered_domain)s, %(discovered_website)s, %(emails_count)s, %(phones_count)s, %(socials_count)s, %(error_reason)s, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP
            )
            ON CONFLICT (company_id) DO UPDATE SET
                status = EXCLUDED.status,
                discovered_domain = COALESCE(EXCLUDED.discovered_domain, company_enrichment_state.discovered_domain),
                discovered_website = COALESCE(EXCLUDED.discovered_website, company_enrichment_state.discovered_website),
                emails_count = EXCLUDED.emails_count,
                phones_count = EXCLUDED.phones_count,
                socials_count = EXCLUDED.socials_count,
                error_reason = EXCLUDED.error_reason,
                last_enriched_at = CURRENT_TIMESTAMP,
                updated_at = CURRENT_TIMESTAMP;
        """
        cur.execute(
            sql,
            {
                "company_id": state.company_id,
                "status": state.status,
                "discovered_domain": state.discovered_domain,
                "discovered_website": state.discovered_website,
                "emails_count": state.emails_count,
                "phones_count": state.phones_count,
                "socials_count": state.socials_count,
                "error_reason": state.error_reason,
            },
        )

    async def upsert_enrichment_state_async(self, cur: Any, state: CompanyEnrichmentStateCreate) -> None:
        """Tracks the enrichment status, discovered domain, and contact counts on an async cursor."""
        sql = """
            INSERT INTO company_enrichment_state (
                company_id, status, discovered_domain, discovered_website, emails_count, phones_count, socials_count, error_reason, last_enriched_at, updated_at
            )
            VALUES (
                %(company_id)s, %(status)s, %(discovered_domain)s, %(discovered_website)s, %(emails_count)s, %(phones_count)s, %(socials_count)s, %(error_reason)s, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP
            )
            ON CONFLICT (company_id) DO UPDATE SET
                status = EXCLUDED.status,
                discovered_domain = COALESCE(EXCLUDED.discovered_domain, company_enrichment_state.discovered_domain),
                discovered_website = COALESCE(EXCLUDED.discovered_website, company_enrichment_state.discovered_website),
                emails_count = EXCLUDED.emails_count,
                phones_count = EXCLUDED.phones_count,
                socials_count = EXCLUDED.socials_count,
                error_reason = EXCLUDED.error_reason,
                last_enriched_at = CURRENT_TIMESTAMP,
                updated_at = CURRENT_TIMESTAMP;
        """
        await cur.execute(
            sql,
            {
                "company_id": state.company_id,
                "status": state.status,
                "discovered_domain": state.discovered_domain,
                "discovered_website": state.discovered_website,
                "emails_count": state.emails_count,
                "phones_count": state.phones_count,
                "socials_count": state.socials_count,
                "error_reason": state.error_reason,
            },
        )

    def enrich_from_raw_payload(
        self,
        cur: psycopg.Cursor,
        company_id: str,
        raw_dict: dict[str, Any] | None,
        source: str = "CEIDG",
        country_code: str = "PL",
    ) -> int:
        """
        Extracts and saves direct contact details present in raw register payloads (CEIDG / KRS / ARES).
        Returns number of contacts saved.
        """
        if not raw_dict or not isinstance(raw_dict, dict):
            return 0

        contacts_saved = 0

        # Helper to safely search nested keys
        def find_in_dict(d: dict, *keys: str) -> Any:
            for k in keys:
                if k in d and d[k]:
                    return d[k]
            return None

        # 1. Email Extraction from raw data
        raw_email = find_in_dict(raw_dict, "email", "adresPocztyElektronicznej", "mail", "adresEmail") or find_in_dict(
            raw_dict.get("wlasciciel", {}) if isinstance(raw_dict.get("wlasciciel"), dict) else {}, "email"
        )
        if raw_email:
            res = self.extractor.clean_and_classify_email(str(raw_email))
            if res:
                em, is_cust = res
                self.upsert_contact(
                    cur,
                    CompanyContactCreate(
                        company_id=company_id,
                        contact_type="EMAIL",
                        value=em,
                        label="Główny / Biuro",
                        source="REGISTER",
                        is_verified=True,
                        is_primary=True,
                        is_custom_domain=is_cust,
                        confidence_score=1.0,
                    ),
                )
                contacts_saved += 1

        # 2. Phone Extraction from raw data
        raw_phone = find_in_dict(raw_dict, "telefon", "telefonKomorkowy", "numerTelefonu", "phone") or find_in_dict(
            raw_dict.get("wlasciciel", {}) if isinstance(raw_dict.get("wlasciciel"), dict) else {}, "telefon"
        )
        if raw_phone:
            res = self.extractor.normalize_phone(str(raw_phone), country_code=country_code)
            if res:
                norm_ph, ph_type = res
                self.upsert_contact(
                    cur,
                    CompanyContactCreate(
                        company_id=company_id,
                        contact_type=ph_type,
                        value=norm_ph,
                        label="Komórkowy / Właściciel" if ph_type == "MOBILE" else "Centrala stacjonarna",
                        source="REGISTER",
                        is_verified=True,
                        is_primary=True,
                        is_custom_domain=True,
                        confidence_score=1.0,
                    ),
                )
                contacts_saved += 1

        # 3. Website Extraction from raw data
        raw_website = find_in_dict(raw_dict, "stronaWww", "adresStronyInternetowej", "linkWWW", "website")
        if raw_website and not is_aggregator_or_directory_domain(str(raw_website)):
            clean_web = str(raw_website).strip()
            if not clean_web.startswith("http"):
                clean_web = f"https://{clean_web}"
            self.upsert_contact(
                cur,
                CompanyContactCreate(
                    company_id=company_id,
                    contact_type="WEBSITE",
                    value=clean_web,
                    label="Strona Oficjalna",
                    source="REGISTER",
                    is_verified=True,
                    is_primary=True,
                    is_custom_domain=True,
                    confidence_score=1.0,
                ),
            )
            contacts_saved += 1

        return contacts_saved

    async def enrich_company_online(
        self,
        conn: psycopg.AsyncConnection | psycopg.Connection,
        company_id: str,
        name: str,
        tax_id: str | None = None,
        city: str | None = None,
        website_hint: str | None = None,
        country_code: str = "PL",
    ) -> dict[str, Any]:
        """
        Asynchronously enriches company by crawling its website or digital footprint.
        Supports both psycopg.AsyncConnection and synchronous psycopg.Connection.
        """
        import inspect

        is_async = hasattr(conn, "commit") and inspect.iscoroutinefunction(conn.commit)
        target_website = website_hint

        # If website_hint is a known directory/aggregator, discard it immediately
        if target_website and is_aggregator_or_directory_domain(target_website):
            target_website = None

        if not target_website:
            if is_async:
                async with conn.cursor() as cur:
                    await cur.execute(
                        "SELECT value FROM company_contacts WHERE company_id = %s AND contact_type = 'WEBSITE' LIMIT 1;",
                        (company_id,),
                    )
                    row = await cur.fetchone()
                    if row:
                        if is_aggregator_or_directory_domain(row[0]):
                            # Purge dirty directory/catalog URL from contacts
                            await cur.execute(
                                "DELETE FROM company_contacts WHERE company_id = %s AND contact_type = 'WEBSITE' AND (source = 'WEBSITE_CRAWLER' OR value = %s);",
                                (company_id, row[0]),
                            )
                            await conn.commit()
                        else:
                            target_website = row[0]
            else:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT value FROM company_contacts WHERE company_id = %s AND contact_type = 'WEBSITE' LIMIT 1;",
                        (company_id,),
                    )
                    row = cur.fetchone()
                    if row:
                        if is_aggregator_or_directory_domain(row[0]):
                            cur.execute(
                                "DELETE FROM company_contacts WHERE company_id = %s AND contact_type = 'WEBSITE' AND (source = 'WEBSITE_CRAWLER' OR value = %s);",
                                (company_id, row[0]),
                            )
                            conn.commit()
                        else:
                            target_website = row[0]

        if not target_website:
            discovered_site = await self.extractor.discover_website_for_company(
                name,
                tax_id=tax_id,
                city=city,
                country_code=country_code,
            )
            if discovered_site and not is_aggregator_or_directory_domain(discovered_site):
                target_website = discovered_site
                if is_async:
                    async with conn.cursor() as cur:
                        # Purge any previous WEBSITE_CRAWLER website entry so the new one replaces it
                        await cur.execute(
                            "DELETE FROM company_contacts WHERE company_id = %s AND contact_type = 'WEBSITE' AND source = 'WEBSITE_CRAWLER';",
                            (company_id,),
                        )
                        await self.upsert_contact_async(
                            cur,
                            CompanyContactCreate(
                                company_id=company_id,
                                contact_type="WEBSITE",
                                value=discovered_site,
                                label="Strona WWW",
                                source="WEBSITE_CRAWLER",
                                is_verified=True,
                                is_primary=True,
                                is_custom_domain=True,
                                confidence_score=0.95,
                            ),
                        )
                        await conn.commit()
                else:
                    with conn.cursor() as cur:
                        cur.execute(
                            "DELETE FROM company_contacts WHERE company_id = %s AND contact_type = 'WEBSITE' AND source = 'WEBSITE_CRAWLER';",
                            (company_id,),
                        )
                        self.upsert_contact(
                            cur,
                            CompanyContactCreate(
                                company_id=company_id,
                                contact_type="WEBSITE",
                                value=discovered_site,
                                label="Strona WWW",
                                source="WEBSITE_CRAWLER",
                                is_verified=True,
                                is_primary=True,
                                is_custom_domain=True,
                                confidence_score=0.95,
                            ),
                        )
                        conn.commit()

        if not target_website:
            if is_async:
                async with conn.cursor() as cur:
                    await self.upsert_enrichment_state_async(
                        cur,
                        CompanyEnrichmentStateCreate(
                            company_id=company_id,
                            status="NOT_FOUND",
                            error_reason="No website URL discoverable for company",
                        ),
                    )
                    await conn.commit()
            else:
                with conn.cursor() as cur:
                    self.upsert_enrichment_state(
                        cur,
                        CompanyEnrichmentStateCreate(
                            company_id=company_id,
                            status="NOT_FOUND",
                            error_reason="No website URL discoverable for company",
                        ),
                    )
                    conn.commit()
            return {"status": "NOT_FOUND", "emails": [], "phones": [], "socials": []}

        # Perform asynchronous website crawl
        crawl_res = await self.extractor.crawl_website_for_contacts(target_website, country_code=country_code)

        emails = crawl_res.get("emails", [])
        phones = crawl_res.get("phones", [])
        socials = crawl_res.get("socials", [])
        domain = crawl_res.get("domain")

        if is_async:
            async with conn.cursor() as cur:
                # Clean up previous crawler contacts and socials before storing fresh crawl data
                await cur.execute(
                    """
                    DELETE FROM company_contacts
                    WHERE company_id = %(company_id)s
                      AND (
                          (source = 'WEBSITE_CRAWLER' AND (contact_type != 'WEBSITE' OR value != %(target_website)s))
                          OR value IN ('+48230483254', '+48464360883', '230483254', '464360883')
                      );
                    """,
                    {"company_id": company_id, "target_website": target_website},
                )
                await cur.execute(
                    """
                    DELETE FROM company_socials
                    WHERE company_id = %(company_id)s;
                    """,
                    {"company_id": company_id},
                )

                # Save discovered emails
                for em in emails:
                    await self.upsert_contact_async(
                        cur,
                        CompanyContactCreate(
                            company_id=company_id,
                            contact_type="EMAIL",
                            value=em["value"],
                            label=em.get("label", "Kontakt"),
                            source="WEBSITE_CRAWLER",
                            is_verified=em.get("is_verified", False),
                            is_primary=em.get("is_primary", False),
                            is_custom_domain=em.get("is_custom_domain", True),
                            confidence_score=em.get("confidence_score", 0.90),
                        ),
                    )

                # Save discovered phones
                for ph in phones:
                    await self.upsert_contact_async(
                        cur,
                        CompanyContactCreate(
                            company_id=company_id,
                            contact_type=ph["type"],
                            value=ph["value"],
                            label=ph.get("label", "Telefon"),
                            source="WEBSITE_CRAWLER",
                            is_verified=True,
                            is_primary=ph.get("is_primary", False),
                            is_custom_domain=True,
                            confidence_score=ph.get("confidence_score", 0.90),
                        ),
                    )

                # Save discovered social links
                for soc in socials:
                    await self.upsert_social_async(
                        cur,
                        CompanySocialCreate(
                            company_id=company_id,
                            platform=soc["platform"],
                            profile_url=soc["profile_url"],
                            handle=soc.get("handle"),
                        ),
                    )

                # Record final enrichment state
                await self.upsert_enrichment_state_async(
                    cur,
                    CompanyEnrichmentStateCreate(
                        company_id=company_id,
                        status="ENRICHED" if (emails or phones or socials) else "NOT_FOUND",
                        discovered_domain=domain,
                        discovered_website=target_website,
                        emails_count=len(emails),
                        phones_count=len(phones),
                        socials_count=len(socials),
                    ),
                )
                await conn.commit()
        else:
            with conn.cursor() as cur:
                # Clean up previous crawler contacts and socials before storing fresh crawl data
                cur.execute(
                    """
                    DELETE FROM company_contacts
                    WHERE company_id = %(company_id)s
                      AND (
                          (source = 'WEBSITE_CRAWLER' AND (contact_type != 'WEBSITE' OR value != %(target_website)s))
                          OR value IN ('+48230483254', '+48464360883', '230483254', '464360883')
                      );
                    """,
                    {"company_id": company_id, "target_website": target_website},
                )
                cur.execute(
                    """
                    DELETE FROM company_socials
                    WHERE company_id = %(company_id)s;
                    """,
                    {"company_id": company_id},
                )

                # Save discovered emails
                for em in emails:
                    self.upsert_contact(
                        cur,
                        CompanyContactCreate(
                            company_id=company_id,
                            contact_type="EMAIL",
                            value=em["value"],
                            label=em.get("label", "Kontakt"),
                            source="WEBSITE_CRAWLER",
                            is_verified=em.get("is_verified", False),
                            is_primary=em.get("is_primary", False),
                            is_custom_domain=em.get("is_custom_domain", True),
                            confidence_score=em.get("confidence_score", 0.90),
                        ),
                    )

                # Save discovered phones
                for ph in phones:
                    self.upsert_contact(
                        cur,
                        CompanyContactCreate(
                            company_id=company_id,
                            contact_type=ph["type"],
                            value=ph["value"],
                            label=ph.get("label", "Telefon"),
                            source="WEBSITE_CRAWLER",
                            is_verified=True,
                            is_primary=ph.get("is_primary", False),
                            is_custom_domain=True,
                            confidence_score=ph.get("confidence_score", 0.90),
                        ),
                    )

                # Save discovered social links
                for soc in socials:
                    self.upsert_social(
                        cur,
                        CompanySocialCreate(
                            company_id=company_id,
                            platform=soc["platform"],
                            profile_url=soc["profile_url"],
                            handle=soc.get("handle"),
                        ),
                    )

                # Record final enrichment state
                self.upsert_enrichment_state(
                    cur,
                    CompanyEnrichmentStateCreate(
                        company_id=company_id,
                        status="ENRICHED" if (emails or phones or socials) else "NOT_FOUND",
                        discovered_domain=domain,
                        discovered_website=target_website,
                        emails_count=len(emails),
                        phones_count=len(phones),
                        socials_count=len(socials),
                    ),
                )
                conn.commit()

        return {
            "status": "ENRICHED" if (emails or phones or socials) else "NOT_FOUND",
            "domain": domain,
            "website": target_website,
            "emails": emails,
            "phones": phones,
            "socials": socials,
        }
