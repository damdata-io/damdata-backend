"""
B2B Sales Leads Feed, Streaming, & Export Endpoints.
"""

from datetime import date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi import status as http_status
from fastapi.responses import StreamingResponse
from psycopg import AsyncConnection

from api.database import get_db
from api.dependencies import get_optional_auth_or_guest, verify_api_key
from api.schemas.auth import ApiKeyRecord
from api.schemas.company import CompanyListResponse
from api.schemas.webhook import CompanyFeedResponse
from api.services.company_service import (
    CompanyFilterParams,
    export_companies_csv,
    get_incremental_feed,
    search_companies,
)
from api.services.user_service import check_and_increment_export_quota

router = APIRouter(prefix="/leads", tags=["B2B Leads Feed"])


@router.get(
    "",
    response_model=CompanyListResponse,
    summary="Get Fresh B2B Registered Leads",
    description=(
        "Dedicated sales feed of newly registered companies tailored for POS terminals, "
        "accounting, leasing, and banking outbound teams. Filter by date, PKD codes, "
        "voivodeships, and VAT status."
    ),
)
async def get_b2b_leads(
    registered_from: Annotated[date | None, Query(description="Filter leads registered from date (YYYY-MM-DD)")] = None,
    registered_to: Annotated[date | None, Query(description="Filter leads registered to date (YYYY-MM-DD)")] = None,
    date_from: Annotated[date | None, Query(description="Alias for registered_from (YYYY-MM-DD)")] = None,
    date_to: Annotated[date | None, Query(description="Alias for registered_to (YYYY-MM-DD)")] = None,
    pkd: Annotated[list[str] | None, Query(description="Filter by target PKD codes (e.g. 56.10.A, 62.01.Z)")] = None,
    voivodeship: Annotated[str | None, Query(description="Target Voivodeship (e.g. MAZOWIECKIE)")] = None,
    city: Annotated[str | None, Query(description="Target City (e.g. Warszawa)")] = None,
    county: Annotated[str | None, Query(description="Target County (e.g. m.st. Warszawa)")] = None,
    legal_form: Annotated[str | None, Query(description="SOLE_PROPRIETORSHIP for JDG or LLC for Sp. z o.o.")] = None,
    is_vat_active: Annotated[bool | None, Query(description="Only active VAT registered entities")] = None,
    has_email: Annotated[bool | None, Query(description="Filter leads with contact email")] = None,
    has_phone: Annotated[bool | None, Query(description="Filter leads with contact phone")] = None,
    has_website: Annotated[bool | None, Query(description="Filter leads with website / domain")] = None,
    custom_domain_only: Annotated[
        bool | None, Query(description="Filter leads with corporate domain email (@firma.pl)")
    ] = None,
    status: Annotated[str | None, Query(description="Filter by operational status (e.g. ACTIVE)")] = None,
    search: Annotated[str | None, Query(description="Search keyword")] = None,
    page: Annotated[int, Query(ge=1, description="Page number")] = 1,
    limit: Annotated[int, Query(ge=1, le=100, description="Page size (max 100)")] = 25,
    current_key: ApiKeyRecord = Depends(get_optional_auth_or_guest),
    db: AsyncConnection = Depends(get_db),
) -> CompanyListResponse:
    """Retrieves newly registered business leads."""
    # Enforce strict anti-scraping limits for unauthenticated visitors
    is_guest = current_key.prefix == "guest_preview"
    if is_guest:
        if page > 3:
            raise HTTPException(
                status_code=http_status.HTTP_401_UNAUTHORIZED,
                detail=(
                    "Przeglądanie bazy powyżej 3. strony podglądu wymaga darmowego konta. "
                    "Zarejestruj się na 7-dniowy darmowy Trial, aby odblokować wszystkie 49 500+ leadów i eksporty."
                ),
            )
        limit = min(limit, 5)

    effective_date_from = registered_from or date_from
    effective_date_to = registered_to or date_to

    filters = CompanyFilterParams(
        date_from=effective_date_from,
        date_to=effective_date_to,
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
    summary="Incremental B2B Sales Leads Feed",
    description="Pulls newly registered sales leads incrementally. Pass ?since=<ISO-timestamp> to receive only changes since your last poll.",
)
async def get_b2b_leads_feed(
    since: Annotated[
        datetime | None, Query(description="Fetch leads modified/created after this UTC ISO timestamp")
    ] = None,
    limit: Annotated[int, Query(ge=1, le=500, description="Batch size (max 500 records)")] = 100,
    pkd: Annotated[list[str] | None, Query(description="Filter feed by target PKD codes")] = None,
    voivodeship: Annotated[str | None, Query(description="Filter feed by Voivodeship")] = None,
    current_key: ApiKeyRecord = Depends(verify_api_key),
    db: AsyncConnection = Depends(get_db),
) -> CompanyFeedResponse:
    """Incremental leads feed for automated CRM synchronization."""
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
    summary="Export B2B Leads to CSV / Excel",
    description="Streams fresh B2B leads to a CSV file formatted for direct import into CRM systems (HubSpot, Pipedrive, Salesforce, Excel).",
)
async def export_b2b_leads(
    registered_from: Annotated[date | None, Query(description="Filter leads registered from date")] = None,
    registered_to: Annotated[date | None, Query(description="Filter leads registered to date")] = None,
    date_from: Annotated[date | None, Query(description="Alias for registered_from")] = None,
    date_to: Annotated[date | None, Query(description="Alias for registered_to")] = None,
    pkd: Annotated[list[str] | None, Query(description="Filter by target PKD codes")] = None,
    voivodeship: Annotated[str | None, Query(description="Target Voivodeship")] = None,
    city: Annotated[str | None, Query(description="Target City")] = None,
    county: Annotated[str | None, Query(description="Target County")] = None,
    legal_form: Annotated[str | None, Query(description="SOLE_PROPRIETORSHIP, LLC")] = None,
    is_vat_active: Annotated[bool | None, Query(description="Active VAT only")] = None,
    has_email: Annotated[bool | None, Query(description="Filter leads with contact email")] = None,
    has_phone: Annotated[bool | None, Query(description="Filter leads with contact phone")] = None,
    has_website: Annotated[bool | None, Query(description="Filter leads with website / domain")] = None,
    custom_domain_only: Annotated[
        bool | None, Query(description="Filter leads with corporate domain email (@firma.pl)")
    ] = None,
    status: Annotated[str | None, Query(description="Filter by operational status")] = None,
    search: Annotated[str | None, Query(description="Search keyword")] = None,
    limit: Annotated[int | None, Query(description="Maximum records to export", ge=1, le=50000)] = None,
    current_key: ApiKeyRecord = Depends(verify_api_key),
    db: AsyncConnection = Depends(get_db),
):
    """Streams CSV leads directly to client."""
    effective_date_from = registered_from or date_from
    effective_date_to = registered_to or date_to

    filters = CompanyFilterParams(
        date_from=effective_date_from,
        date_to=effective_date_to,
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
    )

    # 1. Enforce tier export limits and track monthly quota
    max_export_rows = await check_and_increment_export_quota(
        db=db,
        current_key=current_key,
        requested_limit=limit,
    )

    filename = f"damdata_leads_{date.today().strftime('%Y%m%d')}.csv"
    return StreamingResponse(
        export_companies_csv(db, filters, max_records=max_export_rows),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
