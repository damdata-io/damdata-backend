"""
Data Enrichment Pipeline for Captured Business Entities.
Handles Register Contact Extraction, Web Crawler Execution, and Relational Database Upserts.
"""

import asyncio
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

        if target_website and (country_code or "PL") == "PL":
            target_lower = target_website.lower()
            if any(f in target_lower for f in ("de.", "fr.", "it.", "es.", "nl.", "cz.", "sk.", ".de/", "/de/")):
                target_website = None

        if not target_website:
            if is_async:
                async with conn.cursor() as cur:
                    await cur.execute(
                        "SELECT value, source FROM company_contacts WHERE company_id = %s AND contact_type = 'WEBSITE' LIMIT 1;",
                        (company_id,),
                    )
                    row = await cur.fetchone()
                    if row:
                        val = row[0]
                        src = row[1] if len(row) > 1 else "REGISTRY"
                        if is_aggregator_or_directory_domain(val):
                            # Purge dirty directory/catalog URL from contacts
                            await cur.execute(
                                "DELETE FROM company_contacts WHERE company_id = %s AND contact_type = 'WEBSITE' AND (source = 'WEBSITE_CRAWLER' OR value = %s);",
                                (company_id, val),
                            )
                            await conn.commit()
                        elif src == "WEBSITE_CRAWLER":
                            # Purge old crawler-discovered website so we re-discover cleanly with latest semantic rules!
                            await cur.execute(
                                "DELETE FROM company_contacts WHERE company_id = %s AND contact_type = 'WEBSITE' AND source = 'WEBSITE_CRAWLER';",
                                (company_id,),
                            )
                            await conn.commit()
                        else:
                            # Official registry website (CEIDG / KRS)
                            target_website = val
            else:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT value, source FROM company_contacts WHERE company_id = %s AND contact_type = 'WEBSITE' LIMIT 1;",
                        (company_id,),
                    )
                    row = cur.fetchone()
                    if row:
                        val = row[0]
                        src = row[1] if len(row) > 1 else "REGISTRY"
                        if is_aggregator_or_directory_domain(val):
                            cur.execute(
                                "DELETE FROM company_contacts WHERE company_id = %s AND contact_type = 'WEBSITE' AND (source = 'WEBSITE_CRAWLER' OR value = %s);",
                                (company_id, val),
                            )
                            conn.commit()
                        elif src == "WEBSITE_CRAWLER":
                            cur.execute(
                                "DELETE FROM company_contacts WHERE company_id = %s AND contact_type = 'WEBSITE' AND source = 'WEBSITE_CRAWLER';",
                                (company_id,),
                            )
                            conn.commit()
                        else:
                            target_website = val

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
            discovered_socials = await self.extractor.discover_social_profiles_for_company(
                company_name=name,
                city=city,
                country_code=country_code,
            )
            if discovered_socials:
                if is_async:
                    async with conn.cursor() as cur:
                        # Clean up previous crawler contacts & dirty foreign contacts
                        await cur.execute(
                            """
                            DELETE FROM company_contacts
                            WHERE company_id = %(company_id)s
                              AND (
                                  source = 'WEBSITE_CRAWLER'
                                  OR value LIKE '+971%%'
                                  OR value ILIKE '%%elisstudio.com%%'
                                  OR value ILIKE '%%mohammadii%%'
                              );
                            """,
                            {"company_id": company_id},
                        )
                        await cur.execute(
                            "DELETE FROM company_socials WHERE company_id = %(company_id)s;",
                            {"company_id": company_id},
                        )
                        for soc in discovered_socials:
                            await self.upsert_social_async(
                                cur,
                                CompanySocialCreate(
                                    company_id=company_id,
                                    platform=soc["platform"],
                                    profile_url=soc["profile_url"],
                                    handle=soc.get("handle"),
                                ),
                            )
                        await self.upsert_enrichment_state_async(
                            cur,
                            CompanyEnrichmentStateCreate(
                                company_id=company_id,
                                status="ENRICHED",
                                discovered_website=None,
                                discovered_domain=None,
                                emails_count=0,
                                phones_count=0,
                                socials_count=len(discovered_socials),
                            ),
                        )
                        await conn.commit()
                else:
                    with conn.cursor() as cur:
                        cur.execute(
                            """
                            DELETE FROM company_contacts
                            WHERE company_id = %(company_id)s
                              AND (
                                  source = 'WEBSITE_CRAWLER'
                                  OR value LIKE '+971%%'
                                  OR value ILIKE '%%elisstudio.com%%'
                                  OR value ILIKE '%%mohammadii%%'
                              );
                            """,
                            {"company_id": company_id},
                        )
                        cur.execute(
                            "DELETE FROM company_socials WHERE company_id = %(company_id)s;",
                            {"company_id": company_id},
                        )
                        for soc in discovered_socials:
                            self.upsert_social(
                                cur,
                                CompanySocialCreate(
                                    company_id=company_id,
                                    platform=soc["platform"],
                                    profile_url=soc["profile_url"],
                                    handle=soc.get("handle"),
                                ),
                            )
                        self.upsert_enrichment_state(
                            cur,
                            CompanyEnrichmentStateCreate(
                                company_id=company_id,
                                status="ENRICHED",
                                discovered_website=None,
                                discovered_domain=None,
                                emails_count=0,
                                phones_count=0,
                                socials_count=len(discovered_socials),
                            ),
                        )
                        conn.commit()
                return {"status": "ENRICHED", "emails": [], "phones": [], "socials": discovered_socials}

            # If no website and no social profiles discovered
            if is_async:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        DELETE FROM company_contacts
                        WHERE company_id = %(company_id)s
                          AND (
                              source = 'WEBSITE_CRAWLER'
                              OR value LIKE '+971%%'
                              OR value ILIKE '%%elisstudio.com%%'
                              OR value ILIKE '%%mohammadii%%'
                          );
                        """,
                        {"company_id": company_id},
                    )
                    await cur.execute(
                        """
                        DELETE FROM company_socials
                        WHERE company_id = %(company_id)s;
                        """,
                        {"company_id": company_id},
                    )
                    await self.upsert_enrichment_state_async(
                        cur,
                        CompanyEnrichmentStateCreate(
                            company_id=company_id,
                            status="NOT_FOUND",
                            discovered_website=None,
                            error_reason="No website URL or active social profile discoverable for company",
                        ),
                    )
                    await conn.commit()
            else:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        DELETE FROM company_contacts
                        WHERE company_id = %(company_id)s
                          AND (
                              source = 'WEBSITE_CRAWLER'
                              OR value LIKE '+971%%'
                              OR value ILIKE '%%elisstudio.com%%'
                              OR value ILIKE '%%mohammadii%%'
                          );
                        """,
                        {"company_id": company_id},
                    )
                    cur.execute(
                        """
                        DELETE FROM company_socials
                        WHERE company_id = %(company_id)s;
                        """,
                        {"company_id": company_id},
                    )
                    self.upsert_enrichment_state(
                        cur,
                        CompanyEnrichmentStateCreate(
                            company_id=company_id,
                            status="NOT_FOUND",
                            discovered_website=None,
                            error_reason="No website URL or active social profile discoverable for company",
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

        # If website crawl yielded no socials, complement with active social media discovery
        if not socials:
            discovered_socials = await self.extractor.discover_social_profiles_for_company(
                company_name=name,
                city=city,
                country_code=country_code,
            )
            if discovered_socials:
                socials.extend(discovered_socials)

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
                          OR value LIKE '+971%%'
                          OR value ILIKE '%%elisstudio.com%%'
                          OR value ILIKE '%%mohammadii%%'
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
                          OR value LIKE '+971%%'
                          OR value ILIKE '%%elisstudio.com%%'
                          OR value ILIKE '%%mohammadii%%'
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

    def get_companies_to_enrich(
        self,
        conn: psycopg.Connection,
        limit: int = 25,
        days_max: int = 14,
    ) -> list[dict[str, Any]]:
        """
        Synchronously retrieves newest companies needing digital footprint and contact enrichment.
        Pre-fetches city for targeted web discovery.
        """
        query = """
            SELECT c.id, c.name, c.tax_id, c.country_code,
                   (SELECT a.city FROM addresses a WHERE a.company_id = c.id AND a.address_type = 'MAIN' LIMIT 1) AS city,
                   (SELECT cc.value FROM company_contacts cc WHERE cc.company_id = c.id AND cc.contact_type = 'WEBSITE' LIMIT 1) AS website_hint
            FROM companies c
            LEFT JOIN company_enrichment_state s ON s.company_id = c.id
            WHERE c.country_code = 'PL'
              AND (s.id IS NULL OR (s.status NOT IN ('ENRICHED', 'NOT_FOUND') AND s.last_enriched_at < NOW() - INTERVAL '7 days'))
            ORDER BY c.registration_date DESC NULLS LAST, c.created_at DESC
            LIMIT %(limit)s;
        """
        with conn.cursor() as cur:
            cur.execute(query, {"limit": int(limit)})
            rows = cur.fetchall()
            return [
                {
                    "company_id": str(r[0]),
                    "name": r[1],
                    "tax_id": r[2],
                    "country_code": r[3] or "PL",
                    "city": r[4],
                    "website_hint": r[5],
                }
                for r in rows
            ]

    async def get_companies_to_enrich_async(
        self,
        conn: psycopg.AsyncConnection,
        limit: int = 25,
        days_max: int = 14,
    ) -> list[dict[str, Any]]:
        """
        Asynchronously retrieves newest companies needing digital footprint and contact enrichment.
        """
        query = """
            SELECT c.id, c.name, c.tax_id, c.country_code,
                   (SELECT a.city FROM addresses a WHERE a.company_id = c.id AND a.address_type = 'MAIN' LIMIT 1) AS city,
                   (SELECT cc.value FROM company_contacts cc WHERE cc.company_id = c.id AND cc.contact_type = 'WEBSITE' LIMIT 1) AS website_hint
            FROM companies c
            LEFT JOIN company_enrichment_state s ON s.company_id = c.id
            WHERE c.country_code = 'PL'
              AND (s.id IS NULL OR (s.status NOT IN ('ENRICHED', 'NOT_FOUND') AND s.last_enriched_at < NOW() - INTERVAL '7 days'))
            ORDER BY c.registration_date DESC NULLS LAST, c.created_at DESC
            LIMIT %(limit)s;
        """
        async with conn.cursor() as cur:
            await cur.execute(query, {"limit": int(limit)})
            rows = await cur.fetchall()
            return [
                {
                    "company_id": str(r[0]),
                    "name": r[1],
                    "tax_id": r[2],
                    "country_code": r[3] or "PL",
                    "city": r[4],
                    "website_hint": r[5],
                }
                for r in rows
            ]

    async def run_batch_enrichment(
        self,
        limit: int = 25,
        concurrency: int = 3,
        days_max: int = 14,
    ) -> dict[str, Any]:
        """
        Asynchronously enriches a batch of fresh companies with polite concurrency.
        """
        stats = {
            "processed": 0,
            "enriched": 0,
            "not_found": 0,
            "websites_found": 0,
            "emails_found": 0,
            "phones_found": 0,
        }

        try:
            async with await psycopg.AsyncConnection.connect(self.conn_str) as main_conn:
                companies = await self.get_companies_to_enrich_async(main_conn, limit=limit, days_max=days_max)

            if not companies:
                print("ℹ️ [Enrichment Worker] No pending companies found for enrichment.")
                return stats

            print(
                f"🚀 [Enrichment Worker] Starting background enrichment for {len(companies)} fresh companies (concurrency={concurrency})..."
            )
            sem = asyncio.Semaphore(concurrency)

            async def enrich_one(comp: dict[str, Any]):
                async with sem:
                    try:
                        async with await psycopg.AsyncConnection.connect(self.conn_str) as comp_conn:
                            res = await self.enrich_company_online(
                                conn=comp_conn,
                                company_id=comp["company_id"],
                                name=comp["name"],
                                tax_id=comp["tax_id"],
                                city=comp["city"],
                                website_hint=comp["website_hint"],
                                country_code=comp["country_code"],
                            )
                        stats["processed"] += 1
                        if res.get("status") == "ENRICHED":
                            stats["enriched"] += 1
                            if res.get("website"):
                                stats["websites_found"] += 1
                            stats["emails_found"] += len(res.get("emails", []))
                            stats["phones_found"] += len(res.get("phones", []))
                        else:
                            stats["not_found"] += 1
                        await asyncio.sleep(0.3)
                    except Exception as e:
                        print(f"⚠️ [Enrichment Worker] Error enriching {comp.get('name')}: {e}")
                        stats["processed"] += 1
                        stats["not_found"] += 1

            await asyncio.gather(*(enrich_one(c) for c in companies))
            print(
                f"✅ [Enrichment Worker] Batch finished: {stats['processed']} processed, "
                f"{stats['enriched']} enriched ({stats['websites_found']} websites, {stats['emails_found']} emails, {stats['phones_found']} phones), "
                f"{stats['not_found']} not found."
            )
            return stats
        except Exception as e:
            print(f"❌ [Enrichment Worker] Database connection error during batch: {e}")
            return stats

    def run_sync_batch(self, limit: int = 25, concurrency: int = 3, days_max: int = 14) -> dict[str, Any]:
        """
        Synchronous entrypoint for scheduler execution.
        """
        return asyncio.run(self.run_batch_enrichment(limit=limit, concurrency=concurrency, days_max=days_max))
