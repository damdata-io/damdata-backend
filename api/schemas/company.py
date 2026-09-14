"""
Company and Lead Pydantic Schemas for Search, Filtering, Lookup, and Export.
"""

from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field


class AddressSummary(BaseModel):
    """Normalized address representation."""

    address_type: str = Field(default="MAIN", description="MAIN, CORRESPONDENCE, ADDITIONAL")
    street: str | None = None
    building_number: str | None = None
    apartment_number: str | None = None
    postal_code: str | None = None
    city: str | None = None
    county: str | None = None
    voivodeship: str | None = None
    country_code: str = "PL"


class IndustrySummary(BaseModel):
    """Normalized industry (PKD/NACE) classification."""

    code: str
    description: str | None = None
    is_main: bool = False


class VatEnrichmentSummary(BaseModel):
    """Ministry of Finance VAT White List details."""

    vat_status: str = Field(description="ACTIVE, EXEMPT, NOT_REGISTERED")
    is_vat_active: bool
    bank_accounts: list[str] = Field(default_factory=list)
    has_virtual_accounts: bool = False
    registration_legal_date: date | None = None
    request_id: str | None = None
    checked_at: datetime | None = None


class CompanyContactSummary(BaseModel):
    """Normalized contact detail (email, phone, mobile, website)."""

    type: str = Field(description="'EMAIL', 'PHONE', 'MOBILE', 'WEBSITE', 'WHATSAPP'")
    value: str
    label: str | None = Field(default=None, description="e.g. 'Główny / Biuro', 'Zarząd', 'Sprzedaż'")
    source: str = Field(default="WEBSITE_CRAWLER", description="'REGISTER', 'WEBSITE_CRAWLER', 'GOOGLE_MAPS'")
    is_verified: bool = False
    is_primary: bool = False
    is_custom_domain: bool = True
    confidence_score: float = 1.0


class CompanySocialSummary(BaseModel):
    """Social media profile entry."""

    platform: str = Field(description="'LINKEDIN', 'FACEBOOK', 'INSTAGRAM', 'TWITTER', 'GITHUB'")
    profile_url: str
    handle: str | None = None


class CompanyEnrichmentSummary(BaseModel):
    """Enrichment metadata status."""

    status: str = "ENRICHED"
    discovered_domain: str | None = None
    discovered_website: str | None = None
    emails_count: int = 0
    phones_count: int = 0
    socials_count: int = 0
    last_enriched_at: datetime | None = None


class CompanyListItem(BaseModel):
    """Lightweight company schema for search results and lead lists."""

    id: UUID
    country_code: str = "PL"
    tax_id: str = Field(description="Tax Identification Number (NIP)")
    register_id: str | None = Field(default=None, description="REGON or National Register ID")
    krs_number: str | None = Field(default=None, description="KRS Number for commercial companies")
    name: str
    legal_form: str
    status: str
    registration_date: date | None = None
    start_date: date | None = None
    registry_update_date: date | None = None
    email: str | None = None
    phone: str | None = None
    primary_email: str | None = None
    primary_phone: str | None = None
    website: str | None = None
    contacts: list[CompanyContactSummary] = Field(default_factory=list)
    socials: list[CompanySocialSummary] = Field(default_factory=list)
    enrichment_status: str | None = None
    main_address: AddressSummary | None = None
    main_pkd: IndustrySummary | None = None
    pkd_codes: list[str] = Field(default_factory=list, description="All associated PKD/NACE industry codes")
    is_vat_active: bool | None = None
    vat_status: str | None = None
    created_at: datetime


class PaginationMeta(BaseModel):
    """Standard pagination metadata."""

    page: int = Field(ge=1, description="Current page number")
    limit: int = Field(ge=1, le=100, description="Items per page")
    total_items: int = Field(ge=0, description="Total matching items across all pages")
    total_pages: int = Field(ge=0, description="Total number of pages")
    has_next: bool
    has_prev: bool


class CompanyListResponse(BaseModel):
    """Paginated search response for companies and leads."""

    items: list[CompanyListItem]
    pagination: PaginationMeta


class CompanyDetailResponse(BaseModel):
    """Complete, detailed company profile with all addresses, industries, contacts, and VAT history."""

    id: UUID
    country_code: str = "PL"
    tax_id: str
    register_id: str | None = None
    krs_number: str | None = None
    name: str
    legal_form: str
    status: str
    registration_date: date | None = None
    start_date: date | None = None
    registry_update_date: date | None = None
    registry_entry_number: int | None = None
    email: str | None = None
    phone: str | None = None
    primary_email: str | None = None
    primary_phone: str | None = None
    website: str | None = None
    contacts: list[CompanyContactSummary] = Field(default_factory=list)
    socials: list[CompanySocialSummary] = Field(default_factory=list)
    addresses: list[AddressSummary] = Field(default_factory=list)
    industries: list[IndustrySummary] = Field(default_factory=list)
    vat_enrichment: VatEnrichmentSummary | None = None
    enrichment: CompanyEnrichmentSummary | None = None
    created_at: datetime
    updated_at: datetime


class CompanyIssueReportRequest(BaseModel):
    """Payload for reporting incorrect website, phone, email or other company details."""

    issue_type: Literal[
        "INCORRECT_WEBSITE",
        "INCORRECT_SOCIAL",
        "INCORRECT_PHONE",
        "INCORRECT_EMAIL",
        "WRONG_COMPANY",
        "OTHER",
    ] = Field(..., description="Category of reported issue")
    reported_value: str | None = Field(
        default=None, max_length=500, description="The erroneous value observed (e.g. wrong URL or phone)"
    )
    correct_value: str | None = Field(default=None, max_length=500, description="Suggested correct value if known")
    description: str | None = Field(
        default=None, max_length=1000, description="Additional context or notes from the reporter"
    )
    user_email: str | None = Field(default=None, max_length=255, description="Optional reporter contact email")


class CompanyIssueReportResponse(BaseModel):
    """Confirmation response for submitted data issue report."""

    status: str = "success"
    ticket_number: int
    message: str
