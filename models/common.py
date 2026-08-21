from datetime import date, datetime
from typing import List, Optional, Any, Dict
from pydantic import BaseModel, Field


class AddressCreate(BaseModel):
    """Normalized address representation."""
    address_type: str = Field(default="MAIN", description="MAIN, CORRESPONDENCE, or BRANCH")
    street: Optional[str] = None
    building_no: Optional[str] = None
    apartment_no: Optional[str] = None
    postal_code: Optional[str] = None
    city: str
    county: Optional[str] = None
    voivodeship: Optional[str] = None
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
    source_id: Optional[str] = None
    legal_form: str = "SOLE_PROPRIETORSHIP"
    tax_id: Optional[str] = None       # NIP in PL, DIČ in CZ/SK
    vat_id: Optional[str] = None       # e.g. PL1234567890
    reg_id: Optional[str] = None       # REGON in PL, IČO in CZ/SK
    court_id: Optional[str] = None     # KRS in PL
    name: str
    short_name: Optional[str] = None
    status: str = "ACTIVE"             # ACTIVE, SUSPENDED, INACTIVE, LIQUIDATED
    registration_date: Optional[date] = None
    start_date: Optional[date] = None
    raw_data: Dict[str, Any] = Field(default_factory=dict)


class ParsedCompanyPayload(BaseModel):
    """Aggregated parsed entity containing company details, addresses, and industries."""
    company: CompanyCreate
    addresses: List[AddressCreate] = Field(default_factory=list)
    industries: List[IndustryCodeCreate] = Field(default_factory=list)


class VatEnrichmentCreate(BaseModel):
    """Normalized record for company_vat_enrichment table."""
    company_id: str
    nip: str
    vat_status: str                     # 'ACTIVE', 'EXEMPT', 'NOT_REGISTERED', 'UNKNOWN'
    is_vat_active: bool = False
    bank_accounts: List[str] = Field(default_factory=list)
    has_virtual_accounts: bool = False
    registration_legal_date: Optional[date] = None
    removal_date: Optional[date] = None
    restoration_date: Optional[date] = None
    request_id: Optional[str] = None
    raw_data: Dict[str, Any] = Field(default_factory=dict)
