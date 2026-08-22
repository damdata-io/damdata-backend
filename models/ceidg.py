from datetime import date, datetime

from pydantic import BaseModel

from models.common import (
    AddressCreate,
    CompanyCreate,
    IndustryCodeCreate,
    ParsedCompanyPayload,
)

CEIDG_STATUS_MAPPING = {
    "AKTYWNY": "ACTIVE",
    "ZAWIESZONY": "SUSPENDED",
    "WYKREŚLONY": "INACTIVE",
    "ZAPRZESTANO": "INACTIVE",
    "OCZEKUJE_NA_ROZPOCZECIE": "PENDING",
}


class CeidgRawOwner(BaseModel):
    imie: str | None = None
    nazwisko: str | None = None
    nip: str | None = None
    regon: str | None = None


class CeidgRawAddress(BaseModel):
    ulica: str | None = None
    budynek: str | None = None
    lokal: str | None = None
    miasto: str | None = None
    kod: str | None = None
    poczta: str | None = None
    wojewodztwo: str | None = None
    powiat: str | None = None
    gmina: str | None = None
    kraj: str | None = "PL"


class CeidgRawCompany(BaseModel):
    """Validates raw JSON record returned by CEIDG API v3."""

    id: str | None = None
    nazwa: str | None = None
    status: str | None = "AKTYWNY"
    wlasciciel: CeidgRawOwner | None = None
    adresDzialalnosci: CeidgRawAddress | None = None
    adresKorespondencyjny: CeidgRawAddress | None = None
    adresyDodatkowe: list[CeidgRawAddress] | None = None
    pkdGlowny: str | None = None
    pkd: list[str] | None = None
    dataRozpoczecia: str | None = None
    dataWpisuDoRejestru: str | None = None
    dataZalozenia: str | None = None

    class Config:
        extra = "allow"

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
        def parse_date(d_str: str | None) -> date | None:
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
            raw_data=raw_dict,
        )

        # 5. Addresses
        addresses: list[AddressCreate] = []

        # Main business address
        main_addr = self.adresDzialalnosci or self.adresKorespondencyjny
        if main_addr and main_addr.miasto:
            addresses.append(
                AddressCreate(
                    address_type="MAIN",
                    street=main_addr.ulica,
                    building_no=main_addr.budynek,
                    apartment_no=main_addr.lokal,
                    postal_code=main_addr.kod,
                    city=main_addr.miasto,
                    county=main_addr.powiat,
                    voivodeship=main_addr.wojewodztwo,
                    country_code="PL",
                )
            )

        # Correspondence address (if different)
        if self.adresKorespondencyjny and self.adresKorespondencyjny.miasto:
            addresses.append(
                AddressCreate(
                    address_type="CORRESPONDENCE",
                    street=self.adresKorespondencyjny.ulica,
                    building_no=self.adresKorespondencyjny.budynek,
                    apartment_no=self.adresKorespondencyjny.lokal,
                    postal_code=self.adresKorespondencyjny.kod,
                    city=self.adresKorespondencyjny.miasto,
                    county=self.adresKorespondencyjny.powiat,
                    voivodeship=self.adresKorespondencyjny.wojewodztwo,
                    country_code="PL",
                )
            )

        # 6. Industries (PKD codes)
        industries: list[IndustryCodeCreate] = []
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

        return ParsedCompanyPayload(company=company, addresses=addresses, industries=industries)
