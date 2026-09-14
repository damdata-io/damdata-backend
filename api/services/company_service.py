"""
Companies and Leads Data Service for Search, Filtering, Lookup, CDC Feeds, and CSV Exports.
"""

import csv
import io
import json
from collections.abc import AsyncGenerator
from datetime import date, datetime
from typing import Any

from psycopg import AsyncConnection, sql
from pydantic import BaseModel

from api.schemas.auth import PlanTier
from api.schemas.company import (
    AddressSummary,
    CompanyContactSummary,
    CompanyDetailResponse,
    CompanyEnrichmentSummary,
    CompanyListItem,
    CompanySocialSummary,
    IndustrySummary,
    PaginationMeta,
    VatEnrichmentSummary,
)
from models.pkd_dict import resolve_pkd_description


def mask_contact_info(value: str | None, is_email: bool = False) -> str | None:
    """Masks sensitive contact details for unauthenticated guest previews."""
    if not value:
        return None
    if is_email:
        parts = value.split("@")
        if len(parts) == 2:
            user, domain = parts
            masked_user = user[:2] + "***" if len(user) > 2 else "***"
            return f"{masked_user}@{domain}"
        return "***@***.pl"
    if len(value) > 6:
        return value[:4] + " *** *** " + value[-2:]
    return "+48 *** *** ***"


def mask_iban(iban: str | None) -> str | None:
    """
    Masks sensitive financial IBAN bank account numbers for guests, trial, and basic tier users.
    Example: 'PL61109010140000071219812874' -> 'PL61******************2874'
             '27114011110000206349001001'   -> '2711******************1001'
    """
    if not iban:
        return None
    clean = iban.strip().replace(" ", "")
    if len(clean) >= 8:
        return f"{clean[:4]}{'*' * (len(clean) - 8)}{clean[-4:]}"
    return "****"


class CompanyFilterParams(BaseModel):
    """Normalized query parameters for company search and leads filtering."""

    date_from: date | None = None
    date_to: date | None = None
    pkd: list[str] | None = None
    voivodeship: str | None = None
    city: str | None = None
    county: str | None = None
    legal_form: str | None = None
    is_vat_active: bool | None = None
    has_email: bool | None = None
    has_phone: bool | None = None
    has_website: bool | None = None
    custom_domain_only: bool | None = None
    status: str | None = None
    search: str | None = None
    page: int = 1
    limit: int = 25


def _escape_like(value: str) -> str:
    """Escapes LIKE/ILIKE metacharacters (\\, %, _) in user input to prevent
    Slow Query DoS attacks through crafted wildcard patterns on large tables."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def build_company_query(
    filters: CompanyFilterParams,
    for_export: bool = False,
) -> tuple[sql.Composed, sql.Composed, dict[str, Any], bool]:
    """Constructs dynamic, parameterized SQL query using psycopg.sql composables."""
    conditions = [sql.SQL("1=1")]
    params: dict[str, Any] = {}
    has_custom_filters = False

    if not for_export:
        params["limit"] = filters.limit
        params["offset"] = (filters.page - 1) * filters.limit

    # 1. Date filters
    if filters.date_from:
        conditions.append(sql.SQL("c.registration_date >= %(date_from)s"))
        params["date_from"] = filters.date_from
        has_custom_filters = True

    if filters.date_to:
        conditions.append(sql.SQL("c.registration_date <= %(date_to)s"))
        params["date_to"] = filters.date_to
        has_custom_filters = True

    # 2. Status & Legal Form
    if filters.status:
        conditions.append(sql.SQL("c.status = %(status)s"))
        params["status"] = filters.status.upper()
        has_custom_filters = True

    if filters.legal_form:
        conditions.append(sql.SQL("c.legal_form = %(legal_form)s"))
        params["legal_form"] = filters.legal_form.upper()
        has_custom_filters = True

    # 3. VAT Filter
    if filters.is_vat_active is not None:
        conditions.append(
            sql.SQL(
                "EXISTS (SELECT 1 FROM company_vat_enrichment v WHERE v.company_id = c.id AND v.is_vat_active = %(is_vat_active)s)"
            )
        )
        params["is_vat_active"] = filters.is_vat_active
        has_custom_filters = True

    # 4. Contact Filters (Email, Phone, Website, Custom Domain)
    if filters.has_email is True:
        conditions.append(
            sql.SQL(
                "EXISTS (SELECT 1 FROM company_contacts cc WHERE cc.company_id = c.id AND cc.contact_type = 'EMAIL')"
            )
        )
        has_custom_filters = True
    elif filters.has_email is False:
        conditions.append(
            sql.SQL(
                "NOT EXISTS (SELECT 1 FROM company_contacts cc WHERE cc.company_id = c.id AND cc.contact_type = 'EMAIL')"
            )
        )
        has_custom_filters = True

    if filters.has_phone is True:
        conditions.append(
            sql.SQL(
                "EXISTS (SELECT 1 FROM company_contacts cc WHERE cc.company_id = c.id AND cc.contact_type IN ('PHONE', 'MOBILE'))"
            )
        )
        has_custom_filters = True
    elif filters.has_phone is False:
        conditions.append(
            sql.SQL(
                "NOT EXISTS (SELECT 1 FROM company_contacts cc WHERE cc.company_id = c.id AND cc.contact_type IN ('PHONE', 'MOBILE'))"
            )
        )
        has_custom_filters = True

    if filters.has_website is True:
        conditions.append(
            sql.SQL(
                "EXISTS (SELECT 1 FROM company_contacts cc WHERE cc.company_id = c.id AND cc.contact_type = 'WEBSITE')"
            )
        )
        has_custom_filters = True
    elif filters.has_website is False:
        conditions.append(
            sql.SQL(
                "NOT EXISTS (SELECT 1 FROM company_contacts cc WHERE cc.company_id = c.id AND cc.contact_type = 'WEBSITE')"
            )
        )
        has_custom_filters = True

    if filters.custom_domain_only is True:
        conditions.append(
            sql.SQL(
                "EXISTS (SELECT 1 FROM company_contacts cc WHERE cc.company_id = c.id AND cc.contact_type = 'EMAIL' AND cc.is_custom_domain = TRUE)"
            )
        )
        has_custom_filters = True

    # 5. Location & Industry (Subquery / Join matching)
    if filters.voivodeship:
        conditions.append(
            sql.SQL(
                "EXISTS (SELECT 1 FROM addresses a WHERE a.company_id = c.id AND UPPER(a.voivodeship) = %(voivodeship)s)"
            )
        )
        params["voivodeship"] = filters.voivodeship.strip().upper()
        has_custom_filters = True

    if filters.city:
        conditions.append(
            sql.SQL("EXISTS (SELECT 1 FROM addresses a WHERE a.company_id = c.id AND a.city ILIKE %(city)s)")
        )
        params["city"] = f"%{_escape_like(filters.city)}%"
        has_custom_filters = True

    if filters.county:
        conditions.append(
            sql.SQL("EXISTS (SELECT 1 FROM addresses a WHERE a.company_id = c.id AND a.county ILIKE %(county)s)")
        )
        params["county"] = f"%{_escape_like(filters.county)}%"
        has_custom_filters = True

    if filters.pkd:
        normalized_pkd = [p.strip().upper() for p in filters.pkd if p.strip()]
        if normalized_pkd:
            conditions.append(
                sql.SQL(
                    "EXISTS (SELECT 1 FROM company_industries ci WHERE ci.company_id = c.id AND ci.code = ANY(%(pkd_list)s))"
                )
            )
            params["pkd_list"] = normalized_pkd
            has_custom_filters = True

    if filters.search:
        raw_search = filters.search.strip()
        clean_search = raw_search.replace("-", "")
        conditions.append(
            sql.SQL(
                "(c.tax_id = %(raw_search)s OR c.tax_id = %(clean_search)s OR c.reg_id = %(raw_search)s OR c.reg_id = %(clean_search)s OR c.court_id = %(raw_search)s OR c.court_id = %(clean_search)s OR c.name ILIKE %(search_like)s)"
            )
        )
        params["raw_search"] = raw_search
        params["clean_search"] = clean_search
        params["search_like"] = f"%{_escape_like(raw_search)}%"
        has_custom_filters = True

    where_clause = sql.SQL(" AND ").join(conditions)

    if for_export:
        data_query = sql.SQL("""
        SELECT
            c.id, c.country_code, c.tax_id, c.reg_id AS register_id, c.court_id AS krs_number, c.name,
            c.legal_form, c.status, c.registration_date,
            COALESCE(cc_email.value, c.raw_data->>'email') AS email,
            COALESCE(cc_phone.value, c.raw_data->>'phone', c.raw_data->>'telefon') AS phone,
            COALESCE(cc_web.value, c.raw_data->>'website', c.raw_data->>'stronaWww', c.raw_data->>'www') AS website,
            c.created_at,
            v.is_vat_active, v.vat_status,
            -- Main Address JSON via direct 1-to-1 LEFT JOIN
            CASE WHEN a_main.id IS NOT NULL THEN json_build_object(
                'address_type', a_main.address_type,
                'street', a_main.street,
                'building_number', a_main.building_no,
                'apartment_number', a_main.apartment_no,
                'postal_code', a_main.postal_code,
                'city', a_main.city,
                'county', a_main.county,
                'voivodeship', a_main.voivodeship,
                'country_code', a_main.country_code
            ) ELSE NULL END AS main_address,
            -- Main Industry JSON via LATERAL JOIN
            main_pkd.data AS main_pkd,
            -- All PKD Codes array via LATERAL JOIN
            COALESCE(all_pkd.codes, ARRAY[]::VARCHAR[]) AS pkd_codes
        FROM companies c
        LEFT JOIN addresses a_main ON a_main.company_id = c.id AND a_main.address_type = 'MAIN'
        LEFT JOIN company_vat_enrichment v ON v.company_id = c.id
        LEFT JOIN LATERAL (
            SELECT cc.value
            FROM company_contacts cc
            WHERE cc.company_id = c.id AND cc.contact_type = 'EMAIL'
            ORDER BY cc.is_primary DESC, cc.confidence_score DESC
            LIMIT 1
        ) cc_email ON true
        LEFT JOIN LATERAL (
            SELECT cc.value
            FROM company_contacts cc
            WHERE cc.company_id = c.id AND cc.contact_type IN ('MOBILE', 'PHONE')
            ORDER BY cc.is_primary DESC, cc.confidence_score DESC
            LIMIT 1
        ) cc_phone ON true
        LEFT JOIN LATERAL (
            SELECT cc.value
            FROM company_contacts cc
            WHERE cc.company_id = c.id AND cc.contact_type = 'WEBSITE'
            ORDER BY cc.is_primary DESC
            LIMIT 1
        ) cc_web ON true
        LEFT JOIN LATERAL (
            SELECT json_build_object(
                'code', ind.code,
                'description', COALESCE(pkd.description, pkd_dot_z.description, pkd_class.description, pkd_group.description, pkd_div.description, 'Działalność gospodarcza'),
                'is_main', ind.is_main
            ) AS data
            FROM company_industries ind
            LEFT JOIN pkd_codes pkd ON pkd.code = ind.code
            LEFT JOIN pkd_codes pkd_dot_z ON pkd_dot_z.code = (ind.code || '.Z')
            LEFT JOIN pkd_codes pkd_class ON pkd_class.code = SUBSTRING(ind.code, 1, 5)
            LEFT JOIN pkd_codes pkd_group ON pkd_group.code = SUBSTRING(ind.code, 1, 4)
            LEFT JOIN pkd_codes pkd_div ON pkd_div.code = SUBSTRING(ind.code, 1, 2)
            WHERE ind.company_id = c.id
            ORDER BY ind.is_main DESC, ind.id ASC
            LIMIT 1
        ) main_pkd ON true
        LEFT JOIN LATERAL (
            SELECT COALESCE(array_agg(ind.code), ARRAY[]::VARCHAR[]) AS codes
            FROM company_industries ind
            WHERE ind.company_id = c.id
        ) all_pkd ON true
        WHERE {where_clause}
        ORDER BY c.registration_date DESC NULLS LAST, c.created_at DESC
        """).format(where_clause=where_clause)
        count_query = sql.SQL("SELECT COUNT(*) FROM companies c WHERE {where_clause};").format(
            where_clause=where_clause
        )
    else:
        # High-performance CTE Pagination
        data_query = sql.SQL("""
        WITH paged AS (
            SELECT
                c.id, c.country_code, c.tax_id, c.reg_id AS register_id, c.court_id AS krs_number, c.name,
                c.legal_form, c.status, c.registration_date,
                c.raw_data,
                c.created_at
            FROM companies c
            WHERE {where_clause}
            ORDER BY c.registration_date DESC NULLS LAST, c.created_at DESC
            LIMIT %(limit)s OFFSET %(offset)s
        )
        SELECT
            p.id, p.country_code, p.tax_id, p.register_id, p.krs_number, p.name,
            p.legal_form, p.status, p.registration_date,
            COALESCE((SELECT cc.value FROM company_contacts cc WHERE cc.company_id = p.id AND cc.contact_type = 'EMAIL' ORDER BY cc.is_primary DESC, cc.confidence_score DESC LIMIT 1), p.raw_data->>'email') AS email,
            COALESCE((SELECT cc.value FROM company_contacts cc WHERE cc.company_id = p.id AND cc.contact_type IN ('MOBILE', 'PHONE') ORDER BY cc.is_primary DESC, cc.confidence_score DESC LIMIT 1), p.raw_data->>'phone', p.raw_data->>'telefon') AS phone,
            COALESCE((SELECT cc.value FROM company_contacts cc WHERE cc.company_id = p.id AND cc.contact_type = 'WEBSITE' ORDER BY cc.is_primary DESC LIMIT 1), p.raw_data->>'website', p.raw_data->>'stronaWww', p.raw_data->>'www') AS website,
            p.created_at,
            v.is_vat_active, v.vat_status,
            -- Main Address JSON
            (SELECT json_build_object(
                'address_type', a.address_type,
                'street', a.street,
                'building_number', a.building_no,
                'apartment_number', a.apartment_no,
                'postal_code', a.postal_code,
                'city', a.city,
                'county', a.county,
                'voivodeship', a.voivodeship,
                'country_code', a.country_code
              ) FROM addresses a WHERE a.company_id = p.id AND a.address_type = 'MAIN' LIMIT 1) AS main_address,
            -- Main Industry JSON
            (SELECT json_build_object(
                'code', ind.code,
                'description', COALESCE(pkd.description, pkd_dot_z.description, pkd_class.description, pkd_group.description, pkd_div.description, 'Działalność gospodarcza'),
                'is_main', ind.is_main
              ) FROM company_industries ind
                LEFT JOIN pkd_codes pkd ON pkd.code = ind.code
                LEFT JOIN pkd_codes pkd_dot_z ON pkd_dot_z.code = (ind.code || '.Z')
                LEFT JOIN pkd_codes pkd_class ON pkd_class.code = SUBSTRING(ind.code, 1, 5)
                LEFT JOIN pkd_codes pkd_group ON pkd_group.code = SUBSTRING(ind.code, 1, 4)
                LEFT JOIN pkd_codes pkd_div ON pkd_div.code = SUBSTRING(ind.code, 1, 2)
                WHERE ind.company_id = p.id
                ORDER BY ind.is_main DESC, ind.id ASC LIMIT 1) AS main_pkd,
            -- All PKD Codes array
            (SELECT COALESCE(array_agg(ind.code), ARRAY[]::VARCHAR[])
             FROM company_industries ind WHERE ind.company_id = p.id) AS pkd_codes,
            -- Aggregated Contacts Array
            (SELECT COALESCE(json_agg(json_build_object(
                'type', cc.contact_type,
                'value', cc.value,
                'label', cc.label,
                'source', cc.source,
                'is_verified', cc.is_verified,
                'is_primary', cc.is_primary,
                'is_custom_domain', cc.is_custom_domain,
                'confidence_score', cc.confidence_score
             ) ORDER BY cc.is_primary DESC, cc.confidence_score DESC), '[]'::json)
             FROM company_contacts cc WHERE cc.company_id = p.id) AS contacts,
            -- Aggregated Socials Array
            (SELECT COALESCE(json_agg(json_build_object(
                'platform', cs.platform,
                'profile_url', cs.profile_url,
                'handle', cs.handle
             )), '[]'::json)
             FROM company_socials cs WHERE cs.company_id = p.id) AS socials,
            -- Enrichment State Status
            (SELECT es.status FROM company_enrichment_state es WHERE es.company_id = p.id LIMIT 1) AS enrichment_status
        FROM paged p
        LEFT JOIN company_vat_enrichment v ON v.company_id = p.id;
        """).format(where_clause=where_clause)

        count_query = sql.SQL("SELECT COUNT(*) FROM companies c WHERE {where_clause};").format(
            where_clause=where_clause
        )

    return data_query, count_query, params, has_custom_filters


async def search_companies(
    db: AsyncConnection,
    filters: CompanyFilterParams,
    is_guest: bool = False,
) -> tuple[list[CompanyListItem], PaginationMeta]:
    """Executes ultra-high-performance (<10ms) filtered search across companies and leads."""
    data_query, count_query, params, has_custom_filters = build_company_query(filters, for_export=False)

    async with db.cursor() as cur:
        # 1. Fetch paginated records via indexed CTE
        await cur.execute(data_query, params)
        rows = await cur.fetchall()

        # 2. Fast count resolution
        if not has_custom_filters:
            # Fast count from pg_class statistics or standard scan
            await cur.execute("SELECT reltuples::bigint FROM pg_class WHERE relname = 'companies';")
            count_res = await cur.fetchone()
            total_items = count_res[0] if (count_res and count_res[0] > 0) else len(rows)
        else:
            await cur.execute(count_query, params)
            count_res = await cur.fetchone()
            total_items = count_res[0] if count_res else 0

    if not rows and total_items == 0:
        pagination = PaginationMeta(
            page=filters.page,
            limit=filters.limit,
            total_items=0,
            total_pages=0,
            has_next=False,
            has_prev=filters.page > 1,
        )
        return [], pagination

    raw_total_pages = max(1, (total_items + filters.limit - 1) // filters.limit)
    total_pages = min(2, raw_total_pages) if is_guest else raw_total_pages

    items = []
    for r in rows:
        addr_dict = r[15]
        main_address = AddressSummary(**addr_dict) if addr_dict else None

        pkd_dict = r[16]
        if pkd_dict:
            code = pkd_dict.get("code")
            desc = pkd_dict.get("description")
            if not desc or desc == "Działalność gospodarcza":
                pkd_dict["description"] = resolve_pkd_description(code)
            main_pkd = IndustrySummary(**pkd_dict)
        else:
            main_pkd = None

        # Mask contact details for unauthenticated guest preview
        email = mask_contact_info(r[9], is_email=True) if is_guest else r[9]
        phone = mask_contact_info(r[10], is_email=False) if is_guest else r[10]

        contacts_raw = r[18] if len(r) > 18 and r[18] else []
        contacts_list = [
            CompanyContactSummary(
                type=c["type"],
                value=mask_contact_info(c["value"], is_email=(c["type"] == "EMAIL")) if is_guest else c["value"],
                label=c.get("label"),
                source=c.get("source", "REGISTER"),
                is_verified=c.get("is_verified", False),
                is_primary=c.get("is_primary", False),
                is_custom_domain=c.get("is_custom_domain", True),
                confidence_score=float(c.get("confidence_score", 1.0)),
            )
            for c in contacts_raw
            if isinstance(c, dict)
        ]

        socials_raw = r[19] if len(r) > 19 and r[19] else []
        socials_list = [
            CompanySocialSummary(
                platform=s["platform"],
                profile_url=s["profile_url"],
                handle=s.get("handle"),
            )
            for s in socials_raw
            if isinstance(s, dict)
        ]

        enrichment_status = r[20] if len(r) > 20 else None

        items.append(
            CompanyListItem(
                id=str(r[0]),
                country_code=r[1],
                tax_id=r[2],
                register_id=r[3],
                krs_number=r[4],
                name=r[5],
                legal_form=r[6],
                status=r[7],
                registration_date=r[8],
                email=email,
                phone=phone,
                primary_email=email,
                primary_phone=phone,
                website=r[11],
                created_at=r[12],
                is_vat_active=r[13],
                vat_status=r[14],
                main_address=main_address,
                main_pkd=main_pkd,
                pkd_codes=r[17] or [],
                contacts=contacts_list,
                socials=socials_list,
                enrichment_status=enrichment_status,
            )
        )

    pagination = PaginationMeta(
        page=filters.page,
        limit=filters.limit,
        total_items=total_items,
        total_pages=total_pages,
        has_next=filters.page < total_pages,
        has_prev=filters.page > 1,
    )

    return items, pagination


async def get_company_by_tax_id(
    tax_id: str,
    db: AsyncConnection,
    is_guest: bool = False,
    tier: PlanTier | str | None = None,
) -> CompanyDetailResponse | None:
    """Retrieves full company profile including all addresses, industries, contacts, socials, and VAT history."""
    raw_id = tax_id.strip()
    clean_id = raw_id.replace("-", "")
    krs_padded = clean_id.zfill(10) if clean_id.isdigit() else clean_id
    krs_unpadded = clean_id.lstrip("0") if clean_id.isdigit() else clean_id

    tier_str = str(getattr(tier, "value", tier) or "").upper()
    # Mask IBANs for guests, trial, and basic tier; unmasked only for PRO and ENTERPRISE
    is_privileged = not is_guest and tier_str in ("PRO", "ENTERPRISE")
    should_mask_iban = not is_privileged
    # Mask crawler contacts for guests and BASIC/TRIAL tiers (AGENTS.md 2.D)
    should_mask_crawler_contacts = is_guest or tier_str in ("TRIAL", "BASIC")

    async with db.cursor() as cur:
        # 1. Base company details
        await cur.execute(
            """
            SELECT id, country_code, tax_id, reg_id AS register_id, court_id AS krs_number, name,
                   legal_form, status, registration_date, start_date,
                   raw_data->>'email' AS email,
                   raw_data->>'phone' AS phone,
                   raw_data->>'website' AS website,
                   created_at, updated_at, raw_data
            FROM companies
            WHERE tax_id = %(raw_id)s
               OR tax_id = %(clean_id)s
               OR reg_id = %(raw_id)s
               OR reg_id = %(clean_id)s
               OR court_id = %(raw_id)s
               OR court_id = %(clean_id)s
               OR court_id = %(krs_padded)s
               OR court_id = %(krs_unpadded)s
               OR id::text = %(raw_id)s
            LIMIT 1;
            """,
            {
                "raw_id": raw_id,
                "clean_id": clean_id,
                "krs_padded": krs_padded,
                "krs_unpadded": krs_unpadded,
            },
        )
        comp_row = await cur.fetchone()

        if not comp_row:
            return None

        company_id = comp_row[0]

        # 2. Addresses
        await cur.execute(
            """
            SELECT address_type, street, building_no, apartment_no,
                   postal_code, city, county, voivodeship, country_code
            FROM addresses
            WHERE company_id = %(company_id)s
            ORDER BY (address_type = 'MAIN') DESC;
            """,
            {"company_id": company_id},
        )
        addr_rows = await cur.fetchall()
        addresses = [
            AddressSummary(
                address_type=ar[0],
                street=ar[1],
                building_number=ar[2],
                apartment_number=ar[3],
                postal_code=ar[4],
                city=ar[5],
                county=ar[6],
                voivodeship=ar[7],
                country_code=ar[8],
            )
            for ar in addr_rows
        ]

        # 3. Industries
        await cur.execute(
            """
            SELECT ci.code,
                   COALESCE(pkd.description, pkd_dot_z.description, pkd_class.description, pkd_group.description, pkd_div.description) AS description,
                   ci.is_main
            FROM company_industries ci
            LEFT JOIN pkd_codes pkd ON pkd.code = ci.code
            LEFT JOIN pkd_codes pkd_dot_z ON pkd_dot_z.code = (ci.code || '.Z')
            LEFT JOIN pkd_codes pkd_class ON pkd_class.code = SUBSTRING(ci.code, 1, 5)
            LEFT JOIN pkd_codes pkd_group ON pkd_group.code = SUBSTRING(ci.code, 1, 4)
            LEFT JOIN pkd_codes pkd_div ON pkd_div.code = SUBSTRING(ci.code, 1, 2)
            WHERE ci.company_id = %(company_id)s
            ORDER BY ci.is_main DESC, ci.code ASC;
            """,
            {"company_id": company_id},
        )
        ind_rows = await cur.fetchall()
        industries = [
            IndustrySummary(
                code=ir[0],
                description=ir[1] if (ir[1] and ir[1] != "Działalność gospodarcza") else resolve_pkd_description(ir[0]),
                is_main=ir[2],
            )
            for ir in ind_rows
        ]

        # 4. VAT enrichment
        await cur.execute(
            """
            SELECT vat_status, is_vat_active, bank_accounts, has_virtual_accounts,
                   registration_legal_date, request_id, checked_at
            FROM company_vat_enrichment
            WHERE company_id = %(company_id)s;
            """,
            {"company_id": company_id},
        )
        vat_row = await cur.fetchone()
        vat_enrichment = None
        if vat_row:
            raw_bank_accounts = vat_row[2] or []
            if should_mask_iban:
                bank_accounts = [mask_iban(acc) for acc in raw_bank_accounts if acc]
            else:
                bank_accounts = raw_bank_accounts

            vat_enrichment = VatEnrichmentSummary(
                vat_status=vat_row[0],
                is_vat_active=vat_row[1],
                bank_accounts=bank_accounts,
                has_virtual_accounts=vat_row[3],
                registration_legal_date=vat_row[4],
                request_id=vat_row[5],
                checked_at=vat_row[6],
            )

        # 5. Contacts
        await cur.execute(
            """
            SELECT contact_type, value, label, source, is_verified, is_primary, is_custom_domain, confidence_score
            FROM company_contacts
            WHERE company_id = %(company_id)s
            ORDER BY
                CASE contact_type
                    WHEN 'WEBSITE' THEN 1
                    WHEN 'MOBILE' THEN 2
                    WHEN 'PHONE' THEN 3
                    WHEN 'EMAIL' THEN 4
                    ELSE 5
                END ASC,
                is_primary DESC,
                confidence_score DESC;
            """,
            {"company_id": company_id},
        )
        contact_rows = await cur.fetchall()
        from clients.enrichment_client import (
            EnrichmentExtractor,
            is_aggregator_or_directory_domain,
        )

        contacts = []
        for cr in contact_rows:
            c_type = cr[0]
            c_val = cr[1]
            c_source = cr[3]

            if c_type == "EMAIL" and not EnrichmentExtractor.clean_and_classify_email(c_val):
                continue
            if c_type == "WEBSITE":
                if is_aggregator_or_directory_domain(c_val):
                    continue
                # If discovered by crawler, verify foreign regional redirects don't leak for PL companies
                if c_source == "WEBSITE_CRAWLER" and (comp_row[1] or "PL") == "PL":
                    val_lower = c_val.lower()
                    if any(f in val_lower for f in ("de.", "fr.", "it.", "es.", "nl.", "cz.", "sk.", ".de/", "/de/")):
                        continue
            if c_type in ("PHONE", "MOBILE") and not EnrichmentExtractor.is_valid_phone_contact(
                c_val, country_code=comp_row[1] or "PL"
            ):
                continue

            # Masking rule:
            # - Guests have all contacts masked
            # - BASIC & TRIAL have crawler contacts masked (AGENTS.md 2.D)
            # - PRO & ENTERPRISE have unmasked crawler and register contacts
            if is_guest or (c_source == "CRAWLER" and should_mask_crawler_contacts):
                masked_val = mask_contact_info(c_val, is_email=(c_type == "EMAIL"))
            else:
                masked_val = c_val

            contacts.append(
                CompanyContactSummary(
                    type=c_type,
                    value=masked_val,
                    label=cr[2],
                    source=c_source,
                    is_verified=cr[4],
                    is_primary=cr[5],
                    is_custom_domain=cr[6],
                    confidence_score=float(cr[7]),
                )
            )

        # 6. Live enrichment summary
        await cur.execute(
            """
            SELECT status, discovered_domain, discovered_website,
                   emails_count, phones_count, socials_count, last_enriched_at
            FROM company_enrichment_state
            WHERE company_id = %(company_id)s
            LIMIT 1;
            """,
            {"company_id": company_id},
        )
        enrich_row = await cur.fetchone()
        if enrich_row:
            enrich_domain = enrich_row[1]
            enrich_website = enrich_row[2]
            if enrich_website and is_aggregator_or_directory_domain(enrich_website):
                enrich_website = None
                enrich_domain = None
            if enrich_website and (comp_row[1] or "PL") == "PL":
                val_lower = enrich_website.lower()
                if any(f in val_lower for f in ("de.", "fr.", "it.", "es.", "nl.", "cz.", "sk.", ".de/", "/de/")):
                    enrich_website = None
                    enrich_domain = None
            enrichment = CompanyEnrichmentSummary(
                status=enrich_row[0],
                discovered_domain=enrich_domain,
                discovered_website=enrich_website,
                emails_count=enrich_row[3],
                phones_count=enrich_row[4],
                socials_count=enrich_row[5],
                last_enriched_at=enrich_row[6],
            )
        else:
            enrichment = None

        # 6. Socials
        await cur.execute(
            """
            SELECT platform, profile_url, handle
            FROM company_socials
            WHERE company_id = %(company_id)s
            ORDER BY platform ASC;
            """,
            {"company_id": company_id},
        )
        soc_rows = await cur.fetchall()
        socials = [
            CompanySocialSummary(
                platform=sr[0],
                profile_url=sr[1],
                handle=sr[2],
            )
            for sr in soc_rows
        ]

    raw_payload = comp_row[15] or {} if len(comp_row) > 15 else {}
    if isinstance(raw_payload, str):
        try:
            raw_payload = json.loads(raw_payload)
        except Exception:
            raw_payload = {}

    def to_date_obj(d: Any) -> date | None:
        if d is None:
            return None
        if isinstance(d, datetime):
            return d.date()
        if isinstance(d, date):
            return d
        if isinstance(d, str):
            clean = d.strip()[:10]
            for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%d-%m-%Y"):
                try:
                    return datetime.strptime(clean, fmt).date()
                except (ValueError, TypeError):
                    pass
        return None

    today = date.today()
    reg_date = to_date_obj(comp_row[8])
    start_date = to_date_obj(comp_row[9])
    needs_date_heal = False

    if reg_date and reg_date > today:
        needs_date_heal = True
        statute_date = None
        d1 = (raw_payload.get("dane") or {}).get("dzial1") or {}
        statute_val = d1.get("umowaStatut")
        if statute_val:
            import re

            m = re.search(r"\b(\d{2}[.-]\d{2}[.-]\d{4})\b", str(statute_val))
            if m:
                clean_statute = m.group(1).replace("-", ".")
                try:
                    p_statute = datetime.strptime(clean_statute, "%d.%m.%Y").date()
                    if p_statute <= today:
                        statute_date = p_statute
                except Exception:
                    pass
        created_date = to_date_obj(comp_row[13]) or today
        reg_date = statute_date or created_date
        if reg_date > today:
            reg_date = today

    if start_date and start_date > today:
        needs_date_heal = True
        start_date = reg_date

    if needs_date_heal:
        try:
            async with db.cursor() as cur:
                await cur.execute(
                    """
                    UPDATE companies
                    SET registration_date = %(reg_date)s,
                        start_date = %(start_date)s,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = %(company_id)s;
                    """,
                    {"reg_date": reg_date, "start_date": start_date, "company_id": company_id},
                )
                await db.commit()
        except Exception:
            pass

    # Extract registry update date & entry number if available
    registry_update_date = None
    update_str = (
        raw_payload.get("registry_update_date")
        or raw_payload.get("dataWpisuDoRejestru")
        or raw_payload.get("dataOstatniejZmiany")
        or (raw_payload.get("naglowekA") or {}).get("dataOstatniegoWpisu")
    )
    if update_str:
        try:
            clean_up_str = str(update_str).strip()[:10]
            if "." in clean_up_str:
                parsed_up = datetime.strptime(clean_up_str, "%d.%m.%Y").date()
            else:
                parsed_up = datetime.strptime(clean_up_str, "%Y-%m-%d").date()
            if reg_date and parsed_up > reg_date:
                registry_update_date = parsed_up
        except Exception:
            pass

    registry_entry_number = (
        raw_payload.get("registry_entry_number")
        or raw_payload.get("numerOstatniegoWpisu")
        or (raw_payload.get("naglowekA") or {}).get("numerOstatniegoWpisu")
    )

    email = mask_contact_info(comp_row[10], is_email=True) if is_guest else comp_row[10]
    raw_phone = comp_row[11] if (comp_row[11] and EnrichmentExtractor.is_valid_phone_contact(comp_row[11])) else None
    phone = mask_contact_info(raw_phone, is_email=False) if is_guest else raw_phone
    primary_email = next((c.value for c in contacts if c.type == "EMAIL" and c.is_primary), None) or email
    primary_phone = next((c.value for c in contacts if c.type in ("PHONE", "MOBILE") and c.is_primary), None) or phone
    raw_website = comp_row[12] if (comp_row[12] and not is_aggregator_or_directory_domain(comp_row[12])) else None
    website = next((c.value for c in contacts if c.type == "WEBSITE"), None) or raw_website

    return CompanyDetailResponse(
        id=str(comp_row[0]),
        country_code=comp_row[1],
        tax_id=comp_row[2],
        register_id=comp_row[3],
        krs_number=comp_row[4],
        name=comp_row[5],
        legal_form=comp_row[6],
        status=comp_row[7],
        registration_date=reg_date,
        start_date=start_date,
        registry_update_date=registry_update_date,
        registry_entry_number=int(registry_entry_number) if registry_entry_number else None,
        email=email,
        phone=phone,
        primary_email=primary_email,
        primary_phone=primary_phone,
        website=website,
        contacts=contacts,
        socials=socials,
        addresses=addresses,
        industries=industries,
        vat_enrichment=vat_enrichment,
        enrichment=enrichment,
        created_at=comp_row[13],
        updated_at=comp_row[14],
    )


async def export_companies_csv(
    db: AsyncConnection,
    filters: CompanyFilterParams,
    max_records: int | None = None,
) -> AsyncGenerator[str, None]:
    """Generates streaming CSV content with UTF-8 BOM encoding for seamless Excel import."""
    query, _, params, _ = build_company_query(filters, for_export=True)
    if max_records and max_records > 0:
        params["export_limit"] = max_records
        query = sql.SQL("{} LIMIT %(export_limit)s;").format(query)
    else:
        query = sql.SQL("{};").format(query)

    yield "\ufeff"

    output = io.StringIO()
    writer = csv.writer(output, delimiter=";")

    header = [
        "NIP",
        "REGON",
        "KRS",
        "Nazwa Firmy",
        "Forma Prawna",
        "Status",
        "Data Rejestracji",
        "Województwo",
        "Powiat",
        "Miejscowość",
        "Kod Pocztowy",
        "Ulica",
        "Nr Budynku",
        "Główny PKD",
        "Opis PKD",
        "Wszystkie PKD",
        "Status VAT",
        "Czy Czynny VAT",
        "Email",
        "Telefon",
        "Strona WWW",
    ]
    writer.writerow(header)
    yield output.getvalue()
    output.seek(0)
    output.truncate(0)

    async with db.cursor() as cur:
        await cur.execute(query, params)
        async for r in cur:
            addr = r[15] or {}
            pkd = r[16] or {}
            pkd_code = pkd.get("code") or ""
            pkd_desc = pkd.get("description") or ""
            if not pkd_desc or pkd_desc == "Działalność gospodarcza":
                pkd_desc = resolve_pkd_description(pkd_code)
            pkd_codes = ",".join(r[17] or [])

            row = [
                r[2] or "",  # NIP
                r[3] or "",  # REGON
                r[4] or "",  # KRS
                r[5] or "",  # Name
                r[6] or "",  # Legal Form
                r[7] or "",  # Status
                str(r[8]) if r[8] else "",  # Reg Date
                addr.get("voivodeship") or "",
                addr.get("county") or "",
                addr.get("city") or "",
                addr.get("postal_code") or "",
                addr.get("street") or "",
                addr.get("building_number") or "",
                pkd_code,
                pkd_desc,
                pkd_codes,
                r[14] or "",  # VAT status
                "TAK" if r[13] else ("NIE" if r[13] is not None else "NIEZWERYFIKOWANY"),
                r[9] or "",  # Email
                r[10] or "",  # Phone
                r[11] or "",  # Website
            ]
            writer.writerow(row)
            yield output.getvalue()
            output.seek(0)
            output.truncate(0)


async def get_incremental_feed(
    db: AsyncConnection,
    since: datetime | None = None,
    limit: int = 100,
    pkd: list[str] | None = None,
    voivodeship: str | None = None,
) -> tuple[list[CompanyListItem], datetime | None, bool]:
    """
    Fetches newly registered or modified companies incrementally using a timestamp cursor.
    Orders chronologically (updated_at ASC, id ASC) to guarantee reliable pagination without gaps.
    """
    limit = max(1, min(500, limit))
    conditions = [sql.SQL("1=1")]
    params: dict[str, Any] = {
        "limit": limit + 1,
    }

    if since:
        conditions.append(sql.SQL("(c.updated_at > %(since)s OR (c.updated_at IS NULL AND c.created_at > %(since)s))"))
        params["since"] = since

    if voivodeship:
        conditions.append(
            sql.SQL(
                "EXISTS (SELECT 1 FROM addresses a WHERE a.company_id = c.id AND UPPER(a.voivodeship) = %(voivodeship)s)"
            )
        )
        params["voivodeship"] = voivodeship.strip().upper()

    if pkd:
        normalized_pkd = [p.strip().upper() for p in pkd if p.strip()]
        if normalized_pkd:
            conditions.append(
                sql.SQL(
                    "EXISTS (SELECT 1 FROM company_industries ci WHERE ci.company_id = c.id AND ci.code = ANY(%(pkd_list)s))"
                )
            )
            params["pkd_list"] = normalized_pkd

    where_clause = sql.SQL(" AND ").join(conditions)

    query = sql.SQL("""
    SELECT
        c.id, c.country_code, c.tax_id, c.reg_id AS register_id, c.court_id AS krs_number, c.name,
        c.legal_form, c.status, c.registration_date,
        c.raw_data->>'email' AS email,
        c.raw_data->>'phone' AS phone,
        c.raw_data->>'website' AS website,
        c.created_at, c.updated_at,
        v.is_vat_active, v.vat_status,
        -- Main Address JSON
        (SELECT json_build_object(
            'address_type', a.address_type,
            'street', a.street,
            'building_number', a.building_no,
            'apartment_number', a.apartment_no,
            'postal_code', a.postal_code,
            'city', a.city,
            'county', a.county,
            'voivodeship', a.voivodeship,
            'country_code', a.country_code
         ) FROM addresses a WHERE a.company_id = c.id AND a.address_type = 'MAIN' LIMIT 1) AS main_address,
        -- Main Industry JSON
        (SELECT json_build_object(
            'code', ind.code,
            'description', COALESCE(pkd.description, pkd_dot_z.description, pkd_class.description, pkd_group.description, pkd_div.description),
            'is_main', ind.is_main
         ) FROM company_industries ind
           LEFT JOIN pkd_codes pkd ON pkd.code = ind.code
           LEFT JOIN pkd_codes pkd_dot_z ON pkd_dot_z.code = (ind.code || '.Z')
           LEFT JOIN pkd_codes pkd_class ON pkd_class.code = SUBSTRING(ind.code, 1, 5)
           LEFT JOIN pkd_codes pkd_group ON pkd_group.code = SUBSTRING(ind.code, 1, 4)
           LEFT JOIN pkd_codes pkd_div ON pkd_div.code = SUBSTRING(ind.code, 1, 2)
           WHERE ind.company_id = c.id AND ind.is_main = TRUE LIMIT 1) AS main_pkd,
        -- All PKD Codes array
        (SELECT COALESCE(array_agg(ind.code), ARRAY[]::VARCHAR[])
         FROM company_industries ind WHERE ind.company_id = c.id) AS pkd_codes
    FROM companies c
    LEFT JOIN company_vat_enrichment v ON v.company_id = c.id
    WHERE {where_clause}
    ORDER BY COALESCE(c.updated_at, c.created_at) ASC, c.id ASC
    LIMIT %(limit)s;
    """).format(where_clause=where_clause)

    async with db.cursor() as cur:
        await cur.execute(query, params)
        rows = await cur.fetchall()

    has_more = len(rows) > limit
    returned_rows = rows[:limit]

    items = []
    latest_cursor: datetime | None = None

    for r in returned_rows:
        addr_dict = r[16]
        main_address = AddressSummary(**addr_dict) if addr_dict else None

        pkd_dict = r[17]
        if pkd_dict:
            code = pkd_dict.get("code")
            desc = pkd_dict.get("description")
            if not desc or desc == "Działalność gospodarcza":
                pkd_dict["description"] = resolve_pkd_description(code)
            main_pkd = IndustrySummary(**pkd_dict)
        else:
            main_pkd = None

        record_updated = r[13] or r[12]
        if record_updated:
            latest_cursor = record_updated

        items.append(
            CompanyListItem(
                id=str(r[0]),
                country_code=r[1],
                tax_id=r[2],
                register_id=r[3],
                krs_number=r[4],
                name=r[5],
                legal_form=r[6],
                status=r[7],
                registration_date=r[8],
                email=r[9],
                phone=r[10],
                website=r[11],
                created_at=r[12],
                is_vat_active=r[14],
                vat_status=r[15],
                main_address=main_address,
                main_pkd=main_pkd,
                pkd_codes=r[18] or [],
            )
        )

    return items, latest_cursor, has_more
