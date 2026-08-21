from datetime import date, datetime
from typing import List, Optional, Any, Dict
from pydantic import BaseModel, Field


# ==============================================================================
# 1. DATABASE / DOMAIN NORMALIZED MODELS
# ==============================================================================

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
    status: str = "ACTIVE"             # ACTIVE, SUSPENDED, INACTIVE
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


# ==============================================================================
# 2. CEIDG RAW API SCHEMAS & PARSER
# ==============================================================================

CEIDG_STATUS_MAPPING = {
    "AKTYWNY": "ACTIVE",
    "ZAWIESZONY": "SUSPENDED",
    "WYKREŚLONY": "INACTIVE",
    "ZAPRZESTANO": "INACTIVE",
    "OCZEKUJE_NA_ROZPOCZECIE": "PENDING"
}


class CeidgRawOwner(BaseModel):
    imie: Optional[str] = None
    nazwisko: Optional[str] = None
    nip: Optional[str] = None
    regon: Optional[str] = None


class CeidgRawAddress(BaseModel):
    ulica: Optional[str] = None
    budynek: Optional[str] = None
    lokal: Optional[str] = None
    miasto: Optional[str] = None
    kod: Optional[str] = None
    poczta: Optional[str] = None
    wojewodztwo: Optional[str] = None
    powiat: Optional[str] = None
    gmina: Optional[str] = None
    kraj: Optional[str] = "PL"


class CeidgRawCompany(BaseModel):
    """Validates raw JSON record returned by CEIDG API v3."""
    id: Optional[str] = None
    nazwa: Optional[str] = None
    status: Optional[str] = "AKTYWNY"
    wlasciciel: Optional[CeidgRawOwner] = None
    adresDzialalnosci: Optional[CeidgRawAddress] = None
    adresKorespondencyjny: Optional[CeidgRawAddress] = None
    adresyDodatkowe: Optional[List[CeidgRawAddress]] = None
    pkdGlowny: Optional[str] = None
    pkd: Optional[List[str]] = None
    dataRozpoczecia: Optional[str] = None
    dataWpisuDoRejestru: Optional[str] = None
    dataZalozenia: Optional[str] = None

    class Config:
        extra = "allow"  # Allow unexpected fields from CEIDG without breaking

    def to_normalized_payload(self, raw_dict: dict) -> ParsedCompanyPayload:
        """Transforms validated CEIDG payload into normalized database models."""
        owner = self.wlasciciel or CeidgRawOwner()
        
        # 1. Tax ID (NIP) & Reg ID (REGON)
        nip = (owner.nip or raw_dict.get("nip") or "").strip()
        regon = (owner.regon or raw_dict.get("regon") or "").strip()
        
        # Fallback if no NIP present
        if not nip:
            nip = f"CEIDG_{self.id or 'UNKNOWN'}"

        # 2. Company Name & Short Name
        full_name = self.nazwa or f"{owner.imie or ''} {owner.nazwisko or ''}".strip() or "Nieznana firma"
        short_name = f"{owner.imie or ''} {owner.nazwisko or ''}".strip() or None

        # 3. Status mapping
        status_key = (self.status or "AKTYWNY").upper()
        normalized_status = CEIDG_STATUS_MAPPING.get(status_key, "ACTIVE")

        # 4. Dates parsing
        def parse_date(d_str: Optional[str]) -> Optional[date]:
            if not d_str:
                return None
            try:
                return datetime.strptime(d_str[:10], "%Y-%m-%d").date()
            except (ValueError, TypeError):
                return None

        reg_date = parse_date(self.dataWpisuDoRejestru or self.dataZalozenia or self.dataRozpoczecia) or date.today()
        start_date = parse_date(self.dataRozpoczecia) or reg_date

        company = CompanyCreate(
            country_code="PL",
            source="CEIDG",
            source_id=self.id,
            legal_form="SOLE_PROPRIETORSHIP",
            tax_id=nip,
            vat_id=f"PL{nip}" if len(nip) == 10 and nip.isdigit() else None,
            reg_id=regon or None,
            court_id=None,
            name=full_name,
            short_name=short_name,
            status=normalized_status,
            registration_date=reg_date,
            start_date=start_date,
            raw_data=raw_dict
        )

        # 5. Addresses
        addresses: List[AddressCreate] = []

        # Main business address
        main_addr = self.adresDzialalnosci or self.adresKorespondencyjny
        if main_addr and main_addr.miasto:
            addresses.append(AddressCreate(
                address_type="MAIN",
                street=main_addr.ulica,
                building_no=main_addr.budynek,
                apartment_no=main_addr.lokal,
                postal_code=main_addr.kod,
                city=main_addr.miasto,
                county=main_addr.powiat,
                voivodeship=main_addr.wojewodztwo,
                country_code="PL"
            ))

        # Correspondence address (if different)
        if self.adresKorespondencyjny and self.adresKorespondencyjny.miasto:
            addresses.append(AddressCreate(
                address_type="CORRESPONDENCE",
                street=self.adresKorespondencyjny.ulica,
                building_no=self.adresKorespondencyjny.budynek,
                apartment_no=self.adresKorespondencyjny.lokal,
                postal_code=self.adresKorespondencyjny.kod,
                city=self.adresKorespondencyjny.miasto,
                county=self.adresKorespondencyjny.powiat,
                voivodeship=self.adresKorespondencyjny.wojewodztwo,
                country_code="PL"
            ))

        # 6. Industries (PKD codes)
        industries: List[IndustryCodeCreate] = []
        seen_codes = set()

        if self.pkdGlowny:
            clean_pkd = self.pkdGlowny.strip()
            industries.append(IndustryCodeCreate(code=clean_pkd, code_type="PKD", is_main=True))
            seen_codes.add(clean_pkd)

        if self.pkd:
            for code in self.pkd:
                clean_c = code.strip()
                if clean_c and clean_c not in seen_codes:
                    industries.append(IndustryCodeCreate(code=clean_c, code_type="PKD", is_main=False))
                    seen_codes.add(clean_c)

        return ParsedCompanyPayload(
            company=company,
            addresses=addresses,
            industries=industries
        )


# ==============================================================================
# 3. MINISTRY OF FINANCE (MF) WHITE LIST VAT SCHEMAS & PARSER
# ==============================================================================

MF_VAT_STATUS_MAPPING = {
    "Czynny": "ACTIVE",
    "Zwolniony": "EXEMPT",
    "Niezarejestrowany": "NOT_REGISTERED"
}


class MfVatSubjectRaw(BaseModel):
    """Raw entity data from MF White List API."""
    name: Optional[str] = None
    nip: Optional[str] = None
    statusVat: Optional[str] = "Niezarejestrowany"
    regon: Optional[str] = None
    pesel: Optional[str] = None
    krs: Optional[str] = None
    residenceAddress: Optional[str] = None
    workingAddress: Optional[str] = None
    accountNumbers: Optional[List[str]] = Field(default_factory=list)
    hasVirtualAccounts: Optional[bool] = False
    registrationLegalDate: Optional[str] = None
    registrationDenialDate: Optional[str] = None
    restorationDate: Optional[str] = None
    removalDate: Optional[str] = None

    class Config:
        extra = "allow"

    def to_normalized_vat(self, company_id: str, request_id: Optional[str] = None) -> VatEnrichmentCreate:
        raw_status = (self.statusVat or "").strip()
        normalized_status = MF_VAT_STATUS_MAPPING.get(raw_status, "UNKNOWN")
        is_active = (normalized_status == "ACTIVE")

        def parse_date(d_str: Optional[str]) -> Optional[date]:
            if not d_str:
                return None
            try:
                return datetime.strptime(d_str[:10], "%Y-%m-%d").date()
            except (ValueError, TypeError):
                return None

        return VatEnrichmentCreate(
            company_id=company_id,
            nip=self.nip or "",
            vat_status=normalized_status,
            is_vat_active=is_active,
            bank_accounts=self.accountNumbers or [],
            has_virtual_accounts=bool(self.hasVirtualAccounts),
            registration_legal_date=parse_date(self.registrationLegalDate),
            removal_date=parse_date(self.removalDate),
            restoration_date=parse_date(self.restorationDate),
            request_id=request_id,
            raw_data=self.model_dump()
        )
