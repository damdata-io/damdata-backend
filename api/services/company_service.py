"""
Company and Lead Query Service with Optimized Parameterized SQL and CSV Streaming.
"""

import csv
import io
from collections.abc import AsyncGenerator
from datetime import date, datetime
from typing import Any

from psycopg import AsyncConnection, sql

from api.schemas.company import (
    AddressSummary,
    CompanyDetailResponse,
    CompanyListItem,
    IndustrySummary,
    PaginationMeta,
    VatEnrichmentSummary,
)


class CompanyFilterParams:
    """Encapsulates search and filter parameters for companies and leads."""

    def __init__(
        self,
        date_from: date | None = None,
        date_to: date | None = None,
        pkd: list[str] | str | None = None,
        voivodeship: str | None = None,
        city: str | None = None,
        county: str | None = None,
        legal_form: str | None = None,
        is_vat_active: bool | None = None,
        status: str | None = None,
        search: str | None = None,
        page: int = 1,
        limit: int = 25,
    ):
        self.date_from = date_from
        self.date_to = date_to

        # Normalize PKD codes into a clean list
        if isinstance(pkd, str):
            self.pkd = [p.strip().upper() for p in pkd.split(",") if p.strip()]
        elif isinstance(pkd, list):
            self.pkd = [p.strip().upper() for item in pkd for p in item.split(",") if p.strip()]
        else:
            self.pkd = None

        self.voivodeship = voivodeship.strip().upper() if voivodeship else None
        self.city = city.strip() if city else None
        self.county = county.strip() if county else None
        self.legal_form = legal_form.strip().upper() if legal_form else None
        self.is_vat_active = is_vat_active
        self.status = status.strip().upper() if status else None
        self.search = search.strip() if search else None
        self.page = max(1, page)
        self.limit = max(1, min(100, limit))

    @property
    def offset(self) -> int:
        return (self.page - 1) * self.limit


def build_company_query(filters: CompanyFilterParams, for_export: bool = False) -> tuple[sql.Composed, dict[str, Any]]:
    """Constructs dynamic, type-safe parameterized SQL query using psycopg.sql."""
    conditions = [sql.SQL("1=1")]
    params: dict[str, Any] = {
        "limit": filters.limit if not for_export else 10000,
        "offset": filters.offset if not for_export else 0,
    }

    if filters.date_from:
        conditions.append(sql.SQL("c.registration_date >= %(date_from)s"))
        params["date_from"] = filters.date_from

    if filters.date_to:
        conditions.append(sql.SQL("c.registration_date <= %(date_to)s"))
        params["date_to"] = filters.date_to

    if filters.legal_form:
        conditions.append(sql.SQL("c.legal_form = %(legal_form)s"))
        params["legal_form"] = filters.legal_form

    if filters.status:
        conditions.append(sql.SQL("c.status = %(status)s"))
        params["status"] = filters.status

    if filters.is_vat_active is not None:
        conditions.append(sql.SQL("v.is_vat_active = %(is_vat_active)s"))
        params["is_vat_active"] = filters.is_vat_active

    if filters.voivodeship:
        conditions.append(
            sql.SQL(
                "EXISTS (SELECT 1 FROM addresses a WHERE a.company_id = c.id AND UPPER(a.voivodeship) = %(voivodeship)s)"
            )
        )
        params["voivodeship"] = filters.voivodeship

    if filters.city:
        conditions.append(
            sql.SQL("EXISTS (SELECT 1 FROM addresses a WHERE a.company_id = c.id AND a.city ILIKE %(city)s)")
        )
        params["city"] = f"%{filters.city}%"

    if filters.county:
        conditions.append(
            sql.SQL("EXISTS (SELECT 1 FROM addresses a WHERE a.company_id = c.id AND a.county ILIKE %(county)s)")
        )
        params["county"] = f"%{filters.county}%"

    if filters.pkd:
        conditions.append(
            sql.SQL(
                "EXISTS (SELECT 1 FROM company_industries ci WHERE ci.company_id = c.id AND ci.code = ANY(%(pkd_list)s))"
            )
        )
        params["pkd_list"] = filters.pkd

    if filters.search:
        # Search by exact NIP, REGON, KRS or fuzzy name
        clean_search = filters.search.replace("-", "").strip()
        conditions.append(
            sql.SQL(
                "(c.tax_id = %(clean_search)s OR c.register_id = %(clean_search)s OR c.krs_number = %(clean_search)s OR c.name ILIKE %(search_like)s)"
            )
        )
        params["clean_search"] = clean_search
        params["search_like"] = f"%{filters.search}%"

    where_clause = sql.SQL(" AND ").join(conditions)

    query = sql.SQL("""
    SELECT
        c.id, c.country_code, c.tax_id, c.register_id, c.krs_number, c.name,
        c.legal_form, c.status, c.registration_date, c.email, c.phone, c.website,
        c.created_at,
        v.is_vat_active, v.vat_status,
        -- Main Address JSON
        (SELECT json_build_object(
            'address_type', a.address_type,
            'street', a.street,
            'building_number', a.building_number,
            'apartment_number', a.apartment_number,
            'postal_code', a.postal_code,
            'city', a.city,
            'county', a.county,
            'voivodeship', a.voivodeship,
            'country_code', a.country_code
         ) FROM addresses a WHERE a.company_id = c.id AND a.address_type = 'MAIN' LIMIT 1) AS main_address,
        -- Main Industry JSON
        (SELECT json_build_object(
            'code', ind.code,
            'description', pkd.description,
            'is_main', ind.is_main
         ) FROM company_industries ind
           LEFT JOIN pkd_codes pkd ON pkd.code = ind.code
           WHERE ind.company_id = c.id AND ind.is_main = TRUE LIMIT 1) AS main_pkd,
        -- All PKD Codes array
        (SELECT COALESCE(array_agg(ind.code), ARRAY[]::VARCHAR[])
         FROM company_industries ind WHERE ind.company_id = c.id) AS pkd_codes,
        COUNT(*) OVER() AS total_count
    FROM companies c
    LEFT JOIN company_vat_enrichment v ON v.company_id = c.id
    WHERE {where_clause}
    ORDER BY c.registration_date DESC NULLS LAST, c.created_at DESC
    LIMIT %(limit)s OFFSET %(offset)s;
    """).format(where_clause=where_clause)

    return query, params


async def search_companies(
    db: AsyncConnection,
    filters: CompanyFilterParams,
) -> tuple[list[CompanyListItem], PaginationMeta]:
    """Executes high-performance filtered search across companies and leads."""
    query, params = build_company_query(filters, for_export=False)

    async with db.cursor() as cur:
        await cur.execute(query, params)
        rows = await cur.fetchall()

    if not rows:
        pagination = PaginationMeta(
            page=filters.page,
            limit=filters.limit,
            total_items=0,
            total_pages=0,
            has_next=False,
            has_prev=filters.page > 1,
        )
        return [], pagination

    total_items = rows[0][18]  # total_count from window function
    total_pages = (total_items + filters.limit - 1) // filters.limit

    items = []
    for r in rows:
        # Address parsing
        addr_dict = r[15]
        main_address = AddressSummary(**addr_dict) if addr_dict else None

        # Main PKD parsing
        pkd_dict = r[16]
        main_pkd = IndustrySummary(**pkd_dict) if pkd_dict else None

        items.append(
            CompanyListItem(
                id=r[0],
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
                is_vat_active=r[13],
                vat_status=r[14],
                main_address=main_address,
                main_pkd=main_pkd,
                pkd_codes=r[17] or [],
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


async def get_company_by_tax_id(tax_id: str, db: AsyncConnection) -> CompanyDetailResponse | None:
    """Retrieves full company profile including all addresses, industries, and VAT history."""
    clean_id = tax_id.replace("-", "").strip()

    async with db.cursor() as cur:
        # 1. Base company details
        await cur.execute(
            """
            SELECT id, country_code, tax_id, register_id, krs_number, name,
                   legal_form, status, registration_date, email, phone, website,
                   created_at, updated_at
            FROM companies
            WHERE tax_id = %(id)s OR register_id = %(id)s OR krs_number = %(id)s
            LIMIT 1;
            """,
            {"id": clean_id},
        )
        comp_row = await cur.fetchone()

        if not comp_row:
            return None

        company_id = comp_row[0]

        # 2. Addresses
        await cur.execute(
            """
            SELECT address_type, street, building_number, apartment_number,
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
            SELECT ci.code, pkd.description, ci.is_main
            FROM company_industries ci
            LEFT JOIN pkd_codes pkd ON pkd.code = ci.code
            WHERE ci.company_id = %(company_id)s
            ORDER BY ci.is_main DESC, ci.code ASC;
            """,
            {"company_id": company_id},
        )
        ind_rows = await cur.fetchall()
        industries = [
            IndustrySummary(
                code=ir[0],
                description=ir[1],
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
            WHERE company_id = %(company_id)s
            LIMIT 1;
            """,
            {"company_id": company_id},
        )
        vat_row = await cur.fetchone()
        vat_enrichment = None
        if vat_row:
            vat_enrichment = VatEnrichmentSummary(
                vat_status=vat_row[0],
                is_vat_active=vat_row[1],
                bank_accounts=vat_row[2] or [],
                has_virtual_accounts=vat_row[3] or False,
                registration_legal_date=vat_row[4],
                request_id=vat_row[5],
                checked_at=vat_row[6],
            )

    return CompanyDetailResponse(
        id=comp_row[0],
        country_code=comp_row[1],
        tax_id=comp_row[2],
        register_id=comp_row[3],
        krs_number=comp_row[4],
        name=comp_row[5],
        legal_form=comp_row[6],
        status=comp_row[7],
        registration_date=comp_row[8],
        email=comp_row[9],
        phone=comp_row[10],
        website=comp_row[11],
        addresses=addresses,
        industries=industries,
        vat_enrichment=vat_enrichment,
        created_at=comp_row[12],
        updated_at=comp_row[13],
    )


async def export_companies_csv(
    db: AsyncConnection,
    filters: CompanyFilterParams,
) -> AsyncGenerator[str, None]:
    """Generates streaming CSV content with UTF-8 BOM encoding for seamless Excel import."""
    query, params = build_company_query(filters, for_export=True)

    # 1. Output UTF-8 BOM so Microsoft Excel renders Polish characters correctly
    yield "\ufeff"

    output = io.StringIO()
    writer = csv.writer(output, delimiter=";")

    # 2. Write CSV Header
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

    # 3. Stream data rows
    async with db.cursor() as cur:
        await cur.execute(query, params)
        async for r in cur:
            addr = r[15] or {}
            pkd = r[16] or {}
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
                pkd.get("code") or "",
                pkd.get("description") or "",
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
        "limit": limit + 1,  # fetch one extra to determine has_more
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
        c.id, c.country_code, c.tax_id, c.register_id, c.krs_number, c.name,
        c.legal_form, c.status, c.registration_date, c.email, c.phone, c.website,
        c.created_at, c.updated_at,
        v.is_vat_active, v.vat_status,
        -- Main Address JSON
        (SELECT json_build_object(
            'address_type', a.address_type,
            'street', a.street,
            'building_number', a.building_number,
            'apartment_number', a.apartment_number,
            'postal_code', a.postal_code,
            'city', a.city,
            'county', a.county,
            'voivodeship', a.voivodeship,
            'country_code', a.country_code
         ) FROM addresses a WHERE a.company_id = c.id AND a.address_type = 'MAIN' LIMIT 1) AS main_address,
        -- Main Industry JSON
        (SELECT json_build_object(
            'code', ind.code,
            'description', pkd.description,
            'is_main', ind.is_main
         ) FROM company_industries ind
           LEFT JOIN pkd_codes pkd ON pkd.code = ind.code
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
        main_pkd = IndustrySummary(**pkd_dict) if pkd_dict else None

        record_updated = r[13] or r[12]  # updated_at or created_at
        if record_updated:
            latest_cursor = record_updated

        items.append(
            CompanyListItem(
                id=r[0],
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
