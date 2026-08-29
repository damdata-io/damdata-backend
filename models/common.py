from datetime import date
from typing import Any

from pydantic import BaseModel, Field


class AddressCreate(BaseModel):
    """Normalized address representation."""

    address_type: str = Field(default="MAIN", description="MAIN, CORRESPONDENCE, or BRANCH")
    street: str | None = None
    building_no: str | None = None
    apartment_no: str | None = None
    postal_code: str | None = None
    city: str
    county: str | None = None
    voivodeship: str | None = None
    country_code: str = "PL"


class IndustryCodeCreate(BaseModel):
    """Normalized industry / NACE / PKD code."""

    code: str
    code_type: str = "PKD"
    is_main: bool = False


class CompanyCreate(BaseModel):
    """Normalized company record ready for database upsert."""

    country_code: str = "PL"
    source: str = "CEIDG"
    source_id: str | None = None
    legal_form: str = "SOLE_PROPRIETORSHIP"
    tax_id: str | None = None  # NIP in PL, DIČ in CZ/SK
    vat_id: str | None = None  # e.g. PL1234567890
    reg_id: str | None = None  # REGON in PL, IČO in CZ/SK
    court_id: str | None = None  # KRS in PL
    name: str
    short_name: str | None = None
    status: str = "ACTIVE"  # ACTIVE, SUSPENDED, INACTIVE, LIQUIDATED
    registration_date: date | None = None
    start_date: date | None = None
    raw_data: dict[str, Any] = Field(default_factory=dict)


class ParsedCompanyPayload(BaseModel):
    """Aggregated parsed entity containing company details, addresses, and industries."""

    company: CompanyCreate
    addresses: list[AddressCreate] = Field(default_factory=list)
    industries: list[IndustryCodeCreate] = Field(default_factory=list)


class VatEnrichmentCreate(BaseModel):
    """Normalized record for company_vat_enrichment table."""

    company_id: str
    nip: str
    vat_status: str  # 'ACTIVE', 'EXEMPT', 'NOT_REGISTERED', 'UNKNOWN'
    is_vat_active: bool = False
    bank_accounts: list[str] = Field(default_factory=list)
    has_virtual_accounts: bool = False
    registration_legal_date: date | None = None
    removal_date: date | None = None
    restoration_date: date | None = None
    request_id: str | None = None
    raw_data: dict[str, Any] = Field(default_factory=dict)


class CompanyContactCreate(BaseModel):
    """Normalized multi-contact record (email, mobile, landline, website)."""

    company_id: str
    contact_type: str = Field(..., description="'EMAIL', 'PHONE', 'MOBILE', 'WEBSITE', 'WHATSAPP'")
    value: str
    label: str | None = Field(default=None, description="e.g. 'Główny / Biuro', 'Zarząd', 'Sprzedaż'")
    source: str = Field(default="WEBSITE_CRAWLER", description="'REGISTER', 'WEBSITE_CRAWLER', 'GOOGLE_MAPS'")
    is_verified: bool = False
    is_primary: bool = False
    is_custom_domain: bool = True
    confidence_score: float = 1.0


class CompanySocialCreate(BaseModel):
    """Normalized social profile record."""

    company_id: str
    platform: str = Field(..., description="'LINKEDIN', 'FACEBOOK', 'INSTAGRAM', 'TWITTER', 'GITHUB'")
    profile_url: str
    handle: str | None = None


class CompanyEnrichmentStateCreate(BaseModel):
    """Tracking metadata for company enrichment."""

    company_id: str
    status: str = "ENRICHED"
    discovered_domain: str | None = None
    discovered_website: str | None = None
    emails_count: int = 0
    phones_count: int = 0
    socials_count: int = 0
    error_reason: str | None = None
