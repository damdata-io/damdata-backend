from datetime import date, datetime
from typing import Any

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
    wlasciciel: Any = None
    adresDzialalnosci: Any = None
    adresKorespondencyjny: Any = None
    adresyDodatkowe: Any = None
    pkdGlowny: Any = None
    pkd: Any = None
    dataRozpoczecia: str | None = None
    dataWpisuDoRejestru: str | None = None
    dataZalozenia: str | None = None

    class Config:
        extra = "allow"

    def to_normalized_payload(self, raw_dict: dict | None = None) -> ParsedCompanyPayload:
        """Transforms validated CEIDG payload into normalized database models."""
        raw_dict = raw_dict or self.model_dump()

        # Helper to extract dict from object or dict
        def to_dict(val: Any) -> dict:
            if isinstance(val, dict):
                return val
            if hasattr(val, "model_dump"):
                return val.model_dump()
            if hasattr(val, "__dict__"):
                return val.__dict__
            return {}

        owner_dict = to_dict(self.wlasciciel) or to_dict(raw_dict.get("wlasciciel"))

        # 1. Tax ID (NIP) & Reg ID (REGON)
        nip = (
            (
                owner_dict.get("nip")
                or raw_dict.get("nip")
                or (self.wlasciciel.nip if hasattr(self.wlasciciel, "nip") else None)
                or ""
            )
            .strip()
            .replace("-", "")
        )
        regon = (
            owner_dict.get("regon")
            or raw_dict.get("regon")
            or (self.wlasciciel.regon if hasattr(self.wlasciciel, "regon") else None)
            or ""
        ).strip()

        # Fallback if no NIP present
        if not nip:
            nip = f"CEIDG_{self.id or 'UNKNOWN'}"

        # 2. Company Name & Short Name
        imie = owner_dict.get("imie") or ""
        nazwisko = owner_dict.get("nazwisko") or ""
        full_name = self.nazwa or f"{imie} {nazwisko}".strip() or "Nieznana firma"
        short_name = f"{imie} {nazwisko}".strip() or None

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

        # Collect all valid registration / founding / start dates
        creation_date_candidates = [
            parse_date(self.dataZalozenia or raw_dict.get("dataZalozenia")),
            parse_date(self.dataRozpoczecia or raw_dict.get("dataRozpoczecia")),
            parse_date(self.dataWpisuDoRejestru or raw_dict.get("dataWpisuDoRejestru") or raw_dict.get("dataWpisu")),
        ]
        valid_creation_dates = [d for d in creation_date_candidates if d is not None]
        reg_date = min(valid_creation_dates) if valid_creation_dates else date.today()
        start_date = parse_date(self.dataRozpoczecia or raw_dict.get("dataRozpoczecia")) or reg_date

        # Identify latest registry modification/update date if later than registration
        update_candidates = [
            parse_date(self.dataWpisuDoRejestru or raw_dict.get("dataWpisuDoRejestru")),
            parse_date(raw_dict.get("dataWpisu")),
            parse_date(raw_dict.get("dataOstatniejZmiany")),
        ]
        valid_updates = [d for d in update_candidates if d is not None and d > reg_date]
        if valid_updates:
            raw_dict["registry_update_date"] = max(valid_updates).isoformat()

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

        main_addr = (
            to_dict(self.adresDzialalnosci)
            or to_dict(raw_dict.get("adresDzialalnosci"))
            or to_dict(raw_dict.get("adres"))
        )
        city = main_addr.get("miasto") or main_addr.get("miejscowosc") or main_addr.get("city")
        if city:
            addresses.append(
                AddressCreate(
                    address_type="MAIN",
                    street=main_addr.get("ulica") or main_addr.get("street"),
                    building_no=main_addr.get("budynek") or main_addr.get("nrBudynku") or main_addr.get("building"),
                    apartment_no=main_addr.get("lokal") or main_addr.get("nrLokalu") or main_addr.get("apartment"),
                    postal_code=main_addr.get("kod") or main_addr.get("kodPocztowy") or main_addr.get("postal_code"),
                    city=city,
                    county=main_addr.get("powiat") or main_addr.get("county"),
                    voivodeship=main_addr.get("wojewodztwo") or main_addr.get("voivodeship"),
                    country_code="PL",
                )
            )

        corresp_addr = to_dict(self.adresKorespondencyjny) or to_dict(raw_dict.get("adresKorespondencyjny"))
        corresp_city = corresp_addr.get("miasto") or corresp_addr.get("miejscowosc") or corresp_addr.get("city")
        if corresp_city:
            addresses.append(
                AddressCreate(
                    address_type="CORRESPONDENCE",
                    street=corresp_addr.get("ulica") or corresp_addr.get("street"),
                    building_no=corresp_addr.get("budynek")
                    or corresp_addr.get("nrBudynku")
                    or corresp_addr.get("building"),
                    apartment_no=corresp_addr.get("lokal")
                    or corresp_addr.get("nrLokalu")
                    or corresp_addr.get("apartment"),
                    postal_code=corresp_addr.get("kod")
                    or corresp_addr.get("kodPocztowy")
                    or corresp_addr.get("postal_code"),
                    city=corresp_city,
                    county=corresp_addr.get("powiat") or corresp_addr.get("county"),
                    voivodeship=corresp_addr.get("wojewodztwo") or corresp_addr.get("voivodeship"),
                    country_code="PL",
                )
            )

        # 6. Industries (PKD codes)
        def extract_code(val: Any) -> str | None:
            if isinstance(val, str):
                return val
            if isinstance(val, dict):
                return val.get("kod") or val.get("code") or val.get("symbol") or val.get("pkd")
            return None

        def format_pkd(code_str: str) -> str:
            clean = code_str.strip().upper()
            if len(clean) == 5 and clean[:4].isdigit() and clean[4].isalpha():
                return f"{clean[:2]}.{clean[2:4]}.{clean[4:]}"
            return clean

        industries: list[IndustryCodeCreate] = []
        seen_codes = set()

        raw_main = (
            self.pkdGlowny or raw_dict.get("pkdGlowny") or raw_dict.get("pkd_glowny") or raw_dict.get("glownyPkd")
        )
        main_code = extract_code(raw_main)
        if main_code:
            c_code = format_pkd(main_code)
            industries.append(IndustryCodeCreate(code=c_code, code_type="PKD", is_main=True))
            seen_codes.add(c_code)

        raw_pkd_candidates = (
            self.pkd or raw_dict.get("pkd") or raw_dict.get("kodyPkd") or raw_dict.get("pkdDodatkowe") or []
        )
        if not isinstance(raw_pkd_candidates, list):
            raw_pkd_candidates = [raw_pkd_candidates]

        for i, item in enumerate(raw_pkd_candidates):
            c_raw = extract_code(item)
            if not c_raw or not isinstance(c_raw, str):
                continue
            clean_c = format_pkd(c_raw)
            if clean_c and clean_c not in seen_codes:
                is_primary = len(industries) == 0 and i == 0
                industries.append(IndustryCodeCreate(code=clean_c, code_type="PKD", is_main=is_primary))
                seen_codes.add(clean_c)

        return ParsedCompanyPayload(company=company, addresses=addresses, industries=industries)
