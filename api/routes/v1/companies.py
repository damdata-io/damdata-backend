"""
Companies and Business Entity Search, Lookup, Feed, and Export Endpoints.
"""

from datetime import date, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from fastapi import status as http_status
from fastapi.responses import StreamingResponse
from psycopg import AsyncConnection

from api.database import get_db
from api.dependencies import get_optional_auth_or_guest, get_optional_current_user, verify_api_key
from api.schemas.auth import ApiKeyRecord, UserProfileResponse
from api.schemas.company import (
    CompanyContactSummary,
    CompanyDetailResponse,
    CompanyIssueReportRequest,
    CompanyIssueReportResponse,
    CompanyListResponse,
    CompanySocialSummary,
)
from api.schemas.webhook import CompanyFeedResponse
from api.services.company_service import (
    CompanyFilterParams,
    export_companies_csv,
    get_company_by_tax_id,
    get_incremental_feed,
    search_companies,
)
from api.services.user_service import check_and_increment_export_quota
from clients.email_client import email_service

router = APIRouter(prefix="/companies", tags=["Companies"])


@router.get(
    "",
    response_model=CompanyListResponse,
    summary="Search and Filter Companies",
    description=(
        "Search and filter companies across multiple criteria: registration date range, "
        "PKD/NACE industry codes, geographic location (voivodeship, city, county), "
        "legal form, VAT status, contact availability (has_email, has_phone, custom_domain_only), "
        "or fuzzy name search. Max 100 items per page."
    ),
)
async def list_companies(
    date_from: Annotated[date | None, Query(description="Start registration date (YYYY-MM-DD)")] = None,
    date_to: Annotated[date | None, Query(description="End registration date (YYYY-MM-DD)")] = None,
    pkd: Annotated[
        list[str] | None, Query(description="Filter by PKD industry codes (e.g. ?pkd=62.01.Z&pkd=56.10.A)")
    ] = None,
    voivodeship: Annotated[str | None, Query(description="Filter by Voivodeship (e.g. MAZOWIECKIE)")] = None,
    city: Annotated[str | None, Query(description="Filter by City name (e.g. Warszawa)")] = None,
    county: Annotated[str | None, Query(description="Filter by County (e.g. m.st. Warszawa)")] = None,
    legal_form: Annotated[str | None, Query(description="SOLE_PROPRIETORSHIP, LLC, JOINT_STOCK, PARTNERSHIP")] = None,
    is_vat_active: Annotated[
        bool | None, Query(description="Filter by VAT White List active status (true/false)")
    ] = None,
    has_email: Annotated[bool | None, Query(description="Filter companies with email contact")] = None,
    has_phone: Annotated[bool | None, Query(description="Filter companies with phone/mobile number")] = None,
    has_website: Annotated[bool | None, Query(description="Filter companies with website")] = None,
    custom_domain_only: Annotated[
        bool | None, Query(description="Filter companies with corporate domain email (@firma.pl)")
    ] = None,
    status: Annotated[str | None, Query(description="Filter by operational status (e.g. ACTIVE)")] = None,
    search: Annotated[str | None, Query(description="Search by NIP, REGON, KRS number, or company name")] = None,
    page: Annotated[int, Query(ge=1, description="Page number (1-indexed)")] = 1,
    limit: Annotated[int, Query(ge=1, le=100, description="Number of records per page (max 100)")] = 25,
    current_key: ApiKeyRecord = Depends(get_optional_auth_or_guest),
    db: AsyncConnection = Depends(get_db),
) -> CompanyListResponse:
    """Executes filtered search across normalized companies."""
    # Enforce strict anti-scraping limits for unauthenticated visitors
    is_guest = current_key.prefix == "guest_preview"
    if is_guest:
        if page > 3:
            raise HTTPException(
                status_code=http_status.HTTP_401_UNAUTHORIZED,
                detail=(
                    "Przeglądanie bazy powyżej 3. strony podglądu wymaga darmowego konta. "
                    "Zarejestruj się na 7-dniowy darmowy Trial, aby odblokować wszystkie 49 500+ firm i eksporty."
                ),
            )
        limit = min(limit, 5)

    filters = CompanyFilterParams(
        date_from=date_from,
        date_to=date_to,
        pkd=pkd,
        voivodeship=voivodeship,
        city=city,
        county=county,
        legal_form=legal_form,
        is_vat_active=is_vat_active,
        has_email=has_email,
        has_phone=has_phone,
        has_website=has_website,
        custom_domain_only=custom_domain_only,
        status=status,
        search=search,
        page=page,
        limit=limit,
    )

    items, pagination = await search_companies(db, filters, is_guest=is_guest)
    return CompanyListResponse(items=items, pagination=pagination)


@router.get(
    "/feed",
    response_model=CompanyFeedResponse,
    summary="Incremental Change Data Capture (CDC) Feed",
    description=(
        "Pulls newly registered or modified companies incrementally. Pass ?since=<ISO-8601-timestamp> "
        "to receive records created or updated after that point in time. Returns next_since_cursor for continuous streaming."
    ),
)
async def get_companies_feed(
    since: Annotated[datetime | None, Query(description="Fetch records modified after this UTC ISO timestamp")] = None,
    limit: Annotated[int, Query(ge=1, le=500, description="Batch size (max 500 records)")] = 100,
    pkd: Annotated[list[str] | None, Query(description="Filter feed by PKD codes")] = None,
    voivodeship: Annotated[str | None, Query(description="Filter feed by Voivodeship")] = None,
    current_key: ApiKeyRecord = Depends(verify_api_key),
    db: AsyncConnection = Depends(get_db),
) -> CompanyFeedResponse:
    """Incremental sync feed for automated CRM synchronization."""
    items, next_cursor, has_more = await get_incremental_feed(
        db=db,
        since=since,
        limit=limit,
        pkd=pkd,
        voivodeship=voivodeship,
    )

    return CompanyFeedResponse(
        items=items,
        count=len(items),
        next_since_cursor=next_cursor,
        has_more=has_more,
    )


@router.get(
    "/export",
    summary="Export Companies to CSV",
    description="Streams a CSV export of filtered companies with UTF-8 BOM encoding for seamless Microsoft Excel import.",
)
async def export_companies(
    date_from: Annotated[date | None, Query(description="Start registration date (YYYY-MM-DD)")] = None,
    date_to: Annotated[date | None, Query(description="End registration date (YYYY-MM-DD)")] = None,
    pkd: Annotated[list[str] | None, Query(description="Filter by PKD industry codes")] = None,
    voivodeship: Annotated[str | None, Query(description="Filter by Voivodeship")] = None,
    city: Annotated[str | None, Query(description="Filter by City")] = None,
    county: Annotated[str | None, Query(description="Filter by County")] = None,
    legal_form: Annotated[str | None, Query(description="SOLE_PROPRIETORSHIP, LLC, etc.")] = None,
    is_vat_active: Annotated[bool | None, Query(description="Filter by active VAT status")] = None,
    has_email: Annotated[bool | None, Query(description="Filter companies with email contact")] = None,
    has_phone: Annotated[bool | None, Query(description="Filter companies with phone/mobile number")] = None,
    has_website: Annotated[bool | None, Query(description="Filter companies with website")] = None,
    custom_domain_only: Annotated[
        bool | None, Query(description="Filter companies with corporate domain email (@firma.pl)")
    ] = None,
    search: Annotated[str | None, Query(description="Search by NIP, REGON, or name")] = None,
    limit: Annotated[int | None, Query(description="Number of records to export", ge=1, le=50000)] = None,
    current_key: ApiKeyRecord = Depends(verify_api_key),
    db: AsyncConnection = Depends(get_db),
):
    """Streams CSV file directly to client and tracks lead quota usage."""
    # 1. Resolve user ID and verify export quota
    max_export_rows = await check_and_increment_export_quota(
        db=db,
        current_key=current_key,
        requested_limit=limit,
    )

    filters = CompanyFilterParams(
        date_from=date_from,
        date_to=date_to,
        pkd=pkd,
        voivodeship=voivodeship,
        city=city,
        county=county,
        legal_form=legal_form,
        is_vat_active=is_vat_active,
        has_email=has_email,
        has_phone=has_phone,
        has_website=has_website,
        custom_domain_only=custom_domain_only,
        search=search,
    )

    filename = f"damdata_export_{date.today().strftime('%Y%m%d')}.csv"
    return StreamingResponse(
        export_companies_csv(db, filters, max_records=max_export_rows),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get(
    "/{tax_id}",
    response_model=CompanyDetailResponse,
    summary="Get Company by NIP / KRS / REGON",
    description="Retrieves a complete company profile including all addresses, PKD industry codes, contacts, socials, and VAT White List verification.",
)
async def get_company(
    tax_id: str,
    current_key: ApiKeyRecord = Depends(get_optional_auth_or_guest),
    db: AsyncConnection = Depends(get_db),
) -> CompanyDetailResponse:
    """Retrieves full company profile."""
    is_guest = current_key.prefix == "guest_preview"
    company = await get_company_by_tax_id(tax_id, db, is_guest=is_guest, tier=current_key.tier)
    if (
        not company
        or (company.legal_form == "OTHER" and not is_guest)
        or (company.registration_date and company.registration_date > date.today())
    ):
        # Trigger on-demand live lookup across official public registers (CEIDG / KRS / MF White List)
        from api.services.on_demand_service import lookup_and_persist_company_on_demand

        discovered = await lookup_and_persist_company_on_demand(tax_id, db)
        if discovered:
            company = await get_company_by_tax_id(tax_id, db, is_guest=is_guest, tier=current_key.tier)

    if not company:
        raise HTTPException(
            status_code=http_status.HTTP_404_NOT_FOUND,
            detail=f"Company with identifier '{tax_id}' was not found in register.",
        )
    return company


@router.post(
    "/{tax_id}/enrich",
    response_model=CompanyDetailResponse,
    summary="Trigger On-Demand Data Enrichment",
    description="Crawls the company's digital footprint and website to extract and verify additional emails, phone numbers, and social links.",
)
async def enrich_company(
    tax_id: str,
    website_hint: Annotated[str | None, Query(description="Optional direct website URL to crawl")] = None,
    current_key: ApiKeyRecord = Depends(verify_api_key),
    db: AsyncConnection = Depends(get_db),
) -> CompanyDetailResponse:
    """Enriches company on demand."""
    from api.schemas.auth import PlanTier

    if current_key.tier == PlanTier.BASIC:
        raise HTTPException(
            status_code=http_status.HTTP_403_FORBIDDEN,
            detail=(
                "Funkcja wzbogacania danych na żywo (Live Web Crawler) jest dostępna w pakietach PRO i ENTERPRISE. "
                "Przejdź do zakładki Subskrypcja, aby zwiększyć pakiet."
            ),
        )

    raw_id = tax_id.strip()
    clean_id = raw_id.replace("-", "")

    async with db.cursor() as cur:
        await cur.execute(
            """
            SELECT c.id, c.name, c.tax_id, c.country_code,
                   (SELECT a.city FROM addresses a WHERE a.company_id = c.id AND a.address_type = 'MAIN' LIMIT 1) AS city
            FROM companies c
            WHERE c.tax_id = %(raw_id)s
               OR c.tax_id = %(clean_id)s
               OR c.reg_id = %(raw_id)s
               OR c.reg_id = %(clean_id)s
               OR c.court_id = %(raw_id)s
               OR c.court_id = %(clean_id)s
               OR c.id::text = %(raw_id)s
            LIMIT 1;
            """,
            {"raw_id": raw_id, "clean_id": clean_id},
        )
        row = await cur.fetchone()
        if not row:
            raise HTTPException(
                status_code=http_status.HTTP_404_NOT_FOUND,
                detail=f"Company with identifier '{tax_id}' was not found in register.",
            )
        comp_id, comp_name, comp_tax_id, comp_country, comp_city = row

    from pipelines.enrichment_pipeline import EnrichmentPipeline

    pipeline = EnrichmentPipeline()
    await pipeline.enrich_company_online(
        conn=db,
        company_id=str(comp_id),
        name=comp_name,
        tax_id=comp_tax_id,
        city=comp_city,
        website_hint=website_hint,
        country_code=comp_country or "PL",
    )

    enriched_comp = await get_company_by_tax_id(raw_id, db, is_guest=False, tier=current_key.tier)
    if not enriched_comp:
        raise HTTPException(
            status_code=http_status.HTTP_404_NOT_FOUND,
            detail="Failed to retrieve company after enrichment.",
        )
    return enriched_comp


@router.get(
    "/{tax_id}/contacts",
    response_model=list[CompanyContactSummary],
    summary="Get Company Contacts",
    description="Returns all normalized contact records (emails, mobile/landline phones, websites) for a company.",
)
async def get_company_contacts(
    tax_id: str,
    current_key: ApiKeyRecord = Depends(get_optional_auth_or_guest),
    db: AsyncConnection = Depends(get_db),
) -> list[CompanyContactSummary]:
    """Retrieves all contacts for a company."""
    company = await get_company(tax_id, current_key, db)
    return company.contacts


@router.get(
    "/{tax_id}/socials",
    response_model=list[CompanySocialSummary],
    summary="Get Company Social Profiles",
    description="Returns all discovered social media profiles (LinkedIn, Facebook, Instagram, Twitter/X, GitHub).",
)
async def get_company_socials(
    tax_id: str,
    current_key: ApiKeyRecord = Depends(get_optional_auth_or_guest),
    db: AsyncConnection = Depends(get_db),
) -> list[CompanySocialSummary]:
    """Retrieves all social media links for a company."""
    company = await get_company(tax_id, current_key, db)
    return company.socials


@router.post(
    "/{tax_id}/report-issue",
    response_model=CompanyIssueReportResponse,
    status_code=http_status.HTTP_201_CREATED,
    summary="Report Company Data Issue",
    description=(
        "Reports an incorrect website, phone number, email address, or name collision for a company. "
        "Creates a verified support ticket and dispatches notification to the data verification team."
    ),
)
async def report_company_issue(
    tax_id: str,
    payload: CompanyIssueReportRequest,
    background_tasks: BackgroundTasks,
    current_user: UserProfileResponse | None = Depends(get_optional_current_user),
    db: AsyncConnection = Depends(get_db),
) -> CompanyIssueReportResponse:
    """Creates a data issue report ticket for a given company."""
    raw_id = tax_id.strip()
    clean_id = raw_id.replace("-", "")

    async with db.cursor() as cur:
        await cur.execute(
            """
            SELECT c.id, c.name, c.tax_id, c.country_code
            FROM companies c
            WHERE c.tax_id = %(raw_id)s
               OR c.tax_id = %(clean_id)s
               OR c.reg_id = %(raw_id)s
               OR c.reg_id = %(clean_id)s
               OR c.court_id = %(raw_id)s
               OR c.court_id = %(clean_id)s
               OR c.id::text = %(raw_id)s
            LIMIT 1;
            """,
            {"raw_id": raw_id, "clean_id": clean_id},
        )
        comp_row = await cur.fetchone()
        if not comp_row:
            raise HTTPException(
                status_code=http_status.HTTP_404_NOT_FOUND,
                detail=f"Company with identifier '{tax_id}' was not found.",
            )
        comp_id, comp_name, comp_tax_id, comp_country = comp_row

        user_id = UUID(current_user.id) if current_user else None
        reporter_email = (
            payload.user_email.strip().lower()
            if payload.user_email
            else (current_user.email if current_user else "support@damdata.io")
        )
        reporter_name = current_user.full_name if current_user else "Użytkownik DamData"

        issue_labels = {
            "INCORRECT_WEBSITE": "Niepoprawna strona WWW",
            "INCORRECT_SOCIAL": "Niepoprawny profil social media",
            "INCORRECT_PHONE": "Niepoprawny numer telefonu",
            "INCORRECT_EMAIL": "Niepoprawny adres e-mail",
            "WRONG_COMPANY": "Błędne powiązanie podmiotu (inna firma)",
            "OTHER": "Inny problem z danymi",
        }
        issue_label = issue_labels.get(payload.issue_type, payload.issue_type)

        subject = f"[Zgłoszenie błędu] {comp_name} (NIP: {comp_tax_id})"
        message_parts = [
            "**Zgłoszenie błędu danych firmy**",
            f"- **Firma**: {comp_name}",
            f"- **NIP**: {comp_tax_id} ({comp_country or 'PL'})",
            f"- **Typ problemu**: {issue_label} (`{payload.issue_type}`)",
        ]
        if payload.reported_value:
            message_parts.append(f"- **Zgłoszona (błędna) wartość**: {payload.reported_value.strip()}")
        if payload.correct_value:
            message_parts.append(f"- **Sugerowana (prawidłowa) wartość**: {payload.correct_value.strip()}")
        if payload.description:
            message_parts.append(f"\n**Uwagi zgłaszającego**:\n{payload.description.strip()}")

        ticket_message = "\n".join(message_parts)

        await cur.execute(
            """
            INSERT INTO support_tickets (
                user_id, email, full_name, subject, message, status, priority, source
            )
            VALUES (
                %(user_id)s, %(email)s, %(full_name)s, %(subject)s, %(message)s, 'NEW', 'NORMAL', 'DATA_ISSUE_REPORT'
            )
            RETURNING id, ticket_number;
            """,
            {
                "user_id": user_id,
                "email": reporter_email,
                "full_name": reporter_name,
                "subject": subject,
                "message": ticket_message,
            },
        )
        inserted = await cur.fetchone()
        await db.commit()
        ticket_number = inserted[1]

    # Send admin notification in background
    background_tasks.add_task(
        email_service.send_admin_new_ticket_alert,
        ticket_number=ticket_number,
        customer_email=reporter_email,
        customer_name=reporter_name,
        subject=subject,
        message=ticket_message,
    )

    return CompanyIssueReportResponse(
        status="success",
        ticket_number=ticket_number,
        message="Zgłoszenie błędu danych zostało pomyślnie zarejestrowane. Dziękujemy!",
    )
