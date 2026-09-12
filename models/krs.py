from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, Field

from models.common import (
    AddressCreate,
    CompanyCreate,
    IndustryCodeCreate,
    ParsedCompanyPayload,
)

KRS_LEGAL_FORM_MAPPING = {
    "SPÓŁKA Z OGRANICZONĄ ODPOWIEDZIALNOŚCIĄ": "LLC",
    "SPÓŁKA AKCYJNA": "JOINT_STOCK",
    "PROSTA SPÓŁKA AKCYJNA": "SIMPLE_JOINT_STOCK",
    "SPÓŁKA KOMANDYTOWA": "LIMITED_PARTNERSHIP",
    "SPÓŁKA KOMANDYTOWO-AKCYJNA": "LIMITED_JOINT_STOCK_PARTNERSHIP",
    "SPÓŁKA JAWNA": "GENERAL_PARTNERSHIP",
    "SPÓŁKA PARTNERSKA": "PROFESSIONAL_PARTNERSHIP",
    "SPÓŁDZIELNIA": "COOPERATIVE",
    "STOWARZYSZENIE": "ASSOCIATION",
    "FUNDACJA": "FOUNDATION",
    "PRZEDSIĘBIORSTWO PAŃSTWOWE": "STATE_OWNED_ENTERPRISE",
    "ODDZIAŁ PRZEDSIĘBIORCY ZAGRANICZNEGO": "FOREIGN_BRANCH",
}


class KrsRawIdentifikatory(BaseModel):
    regon: str | None = None
    nip: str | None = None

    class Config:
        extra = "allow"


class KrsRawDanePodmiotu(BaseModel):
    formaPrawna: str | None = None
    identyfikatory: KrsRawIdentifikatory | None = None
    nazwa: str | None = None
    czyProwadziDzialalnoscZInnymiPodmiotami: bool | None = False
    czyPosiadaStatusOPP: bool | None = False

    class Config:
        extra = "allow"


class KrsRawSiedziba(BaseModel):
    kraj: str | None = "POLSKA"
    wojewodztwo: str | None = None
    powiat: str | None = None
    gmina: str | None = None
    miejscowosc: str | None = None

    class Config:
        extra = "allow"


class KrsRawAdres(BaseModel):
    ulica: str | None = None
    nrDomu: str | None = None
    nrLokalu: str | None = None
    miejscowosc: str | None = None
    kodPocztowy: str | None = None
    poczta: str | None = None
    kraj: str | None = "POLSKA"

    class Config:
        extra = "allow"


class KrsRawSiedzibaIAdres(BaseModel):
    siedziba: KrsRawSiedziba | None = None
    adres: KrsRawAdres | None = None
    adresPocztyElektronicznej: str | None = None
    adresStronyInternetowej: str | None = None
    adresDoDoreczenElektronicznychWpisanyDoBAE: str | None = None

    class Config:
        extra = "allow"


class KrsRawPrzedmiotDzialalnosciItem(BaseModel):
    opis: str | None = None
    kodDzial: str | None = None
    kodKlasa: str | None = None
    kodPodklasa: str | None = None

    class Config:
        extra = "allow"

    def to_pkd_code(self) -> str | None:
        """Formats PKD code from components, e.g. 62.01.Z."""
        if not self.kodDzial or not self.kodKlasa:
            return None
        dzial = self.kodDzial.strip()
        klasa = self.kodKlasa.strip()
        podklasa = (self.kodPodklasa or "").strip()
        if podklasa:
            return f"{dzial}.{klasa}.{podklasa}"
        return f"{dzial}.{klasa}"


class KrsRawPrzedmiotDzialalnosci(BaseModel):
    przedmiotPrzewazajacejDzialalnosci: list[KrsRawPrzedmiotDzialalnosciItem] | None = Field(default_factory=list)
    przedmiotPozostalejDzialalnosci: list[KrsRawPrzedmiotDzialalnosciItem] | None = Field(default_factory=list)

    class Config:
        extra = "allow"


class KrsRawDzial1(BaseModel):
    danePodmiotu: KrsRawDanePodmiotu | None = None
    siedzibaIAdres: KrsRawSiedzibaIAdres | None = None
    kapital: dict[str, Any] | None = None
    umowaStatut: dict[str, Any] | None = None

    class Config:
        extra = "allow"


class KrsRawDzial3(BaseModel):
    przedmiotDzialalnosci: KrsRawPrzedmiotDzialalnosci | None = None

    class Config:
        extra = "allow"


class KrsRawDzial6(BaseModel):
    likwidacja: Any | None = None
    rozwiazanieUniewaznienie: Any | None = None
    zawieszenieWznowienie: Any | None = None

    class Config:
        extra = "allow"


class KrsRawDane(BaseModel):
    dzial1: KrsRawDzial1 | None = None
    dzial2: dict[str, Any] | None = None
    dzial3: KrsRawDzial3 | None = None
    dzial4: dict[str, Any] | None = None
    dzial5: dict[str, Any] | None = None
    dzial6: KrsRawDzial6 | None = None

    class Config:
        extra = "allow"


class KrsRawNaglowekA(BaseModel):
    rejestr: str | None = None
    numerKRS: str | None = None
    dataCzasOdpisu: str | None = None
    stanZDnia: str | None = None
    dataRejestracjiWKRS: str | None = None
    numerOstatniegoWpisu: int | None = None
    dataOstatniegoWpisu: str | None = None
    sygnaturaAktSprawyDotyczacejOstatniegoWpisu: str | None = None
    oznaczenieSaduDokonujacegoOstatniegoWpisu: str | None = None
    stanPozycji: int | None = 1

    class Config:
        extra = "allow"


class KrsRawOdpis(BaseModel):
    """Validates raw JSON record returned by KRS API for a single company."""

    rodzaj: str | None = None
    naglowekA: KrsRawNaglowekA | None = None
    dane: KrsRawDane | None = None

    class Config:
        extra = "allow"

    def to_normalized_payload(self, raw_dict: dict | None = None) -> ParsedCompanyPayload:
        """Transforms validated KRS payload into normalized database models."""
        raw_dict = raw_dict or self.model_dump()
        naglowek = self.naglowekA or KrsRawNaglowekA()
        dane = self.dane or KrsRawDane()
        dzial1 = dane.dzial1 or KrsRawDzial1()
        podmiot = dzial1.danePodmiotu or KrsRawDanePodmiotu()
        identyfikatory = podmiot.identyfikatory or KrsRawIdentifikatory()
        siedziba_adres = dzial1.siedzibaIAdres or KrsRawSiedzibaIAdres()
        siedziba = siedziba_adres.siedziba or KrsRawSiedziba()
        adres = siedziba_adres.adres or KrsRawAdres()
        dzial3 = dane.dzial3 or KrsRawDzial3()
        dzial6 = dane.dzial6 or KrsRawDzial6()

        # 1. KRS Number & Tax ID (NIP) / REGON
        krs_no = (naglowek.numerKRS or "").strip()
        nip = (identyfikatory.nip or "").strip().replace("-", "")
        regon = (identyfikatory.regon or "").strip()

        # Fallback if no NIP present
        if not nip:
            nip = f"KRS_{krs_no}" if krs_no else "KRS_UNKNOWN"

        # 2. Company Name
        full_name = (podmiot.nazwa or "").strip() or f"Firma KRS {krs_no}"

        # 3. Legal Form Mapping
        raw_forma = (podmiot.formaPrawna or "").strip().upper()
        normalized_legal_form = KRS_LEGAL_FORM_MAPPING.get(raw_forma, "LLC" if "OGRANICZONĄ" in raw_forma else "OTHER")

        # 4. Status Mapping
        if naglowek.stanPozycji == 2:
            normalized_status = "INACTIVE"
        elif dzial6.likwidacja:
            normalized_status = "LIQUIDATED"
        elif dzial6.zawieszenieWznowienie:
            normalized_status = "SUSPENDED"
        else:
            normalized_status = "ACTIVE"

        # 5. Dates parsing
        def parse_date(d_str: str | None) -> date | None:
            if not d_str:
                return None
            clean_str = d_str.strip()[:10]
            for fmt in ("%d.%m.%Y", "%d-%m-%Y", "%Y-%m-%d"):
                try:
                    return datetime.strptime(clean_str, fmt).date()
                except (ValueError, TypeError):
                    pass
            return None

        today = date.today()

        # Check statute / notarial deed date from umowaStatut
        statute_date = None
        if dzial1.umowaStatut:
            import re

            m = re.search(r"\b(\d{2}[.-]\d{2}[.-]\d{4})\b", str(dzial1.umowaStatut))
            if m:
                statute_date = parse_date(m.group(1))

        # Prioritize true court registration date, but sanitize against future date anomalies
        reg_krs_str = naglowek.dataRejestracjiWKRS or (raw_dict.get("naglowekA") or {}).get("dataRejestracjiWKRS")
        reg_date = parse_date(reg_krs_str)

        # Sanity check: court registration date can NEVER be in the future
        if reg_date and reg_date > today:
            reg_date = statute_date if (statute_date and statute_date <= today) else today
        elif not reg_date:
            reg_date = statute_date or parse_date(naglowek.stanZDnia) or today

        start_date = reg_date

        # Identify latest entry date and entry number in KRS
        last_entry_date_str = naglowek.dataOstatniegoWpisu or (raw_dict.get("naglowekA") or {}).get(
            "dataOstatniegoWpisu"
        )
        last_entry_num = naglowek.numerOstatniegoWpisu or (raw_dict.get("naglowekA") or {}).get("numerOstatniegoWpisu")
        last_entry_date = parse_date(last_entry_date_str)
        if last_entry_date and last_entry_date > reg_date:
            raw_dict["registry_update_date"] = last_entry_date.isoformat()
        if last_entry_num:
            raw_dict["registry_entry_number"] = last_entry_num

        company = CompanyCreate(
            country_code="PL",
            source="KRS",
            source_id=krs_no or None,
            legal_form=normalized_legal_form,
            tax_id=nip,
            vat_id=f"PL{nip}" if len(nip) == 10 and nip.isdigit() else None,
            reg_id=regon or None,
            court_id=krs_no or None,
            name=full_name,
            short_name=None,
            status=normalized_status,
            registration_date=reg_date,
            start_date=start_date,
            raw_data=raw_dict,
        )

        # 6. Addresses
        addresses: list[AddressCreate] = []
        city = (adres.miejscowosc or siedziba.miejscowosc or "").strip()
        if city:
            addresses.append(
                AddressCreate(
                    address_type="MAIN",
                    street=adres.ulica,
                    building_no=adres.nrDomu,
                    apartment_no=adres.nrLokalu,
                    postal_code=adres.kodPocztowy,
                    city=city,
                    county=siedziba.powiat,
                    voivodeship=siedziba.wojewodztwo,
                    country_code="PL",
                )
            )

        # 7. Industries (PKD codes from dzial3)
        industries: list[IndustryCodeCreate] = []
        seen_codes = set()

        if dzial3.przedmiotDzialalnosci:
            # Main business activity
            for item in dzial3.przedmiotDzialalnosci.przedmiotPrzewazajacejDzialalnosci or []:
                pkd_code = item.to_pkd_code()
                if pkd_code and pkd_code not in seen_codes:
                    industries.append(IndustryCodeCreate(code=pkd_code, code_type="PKD", is_main=True))
                    seen_codes.add(pkd_code)

            # Secondary business activities
            for item in dzial3.przedmiotDzialalnosci.przedmiotPozostalejDzialalnosci or []:
                pkd_code = item.to_pkd_code()
                if pkd_code and pkd_code not in seen_codes:
                    industries.append(IndustryCodeCreate(code=pkd_code, code_type="PKD", is_main=False))
                    seen_codes.add(pkd_code)

        return ParsedCompanyPayload(company=company, addresses=addresses, industries=industries)


class KrsRawResponse(BaseModel):
    """Wrapper for KRS API response containing 'odpis' object."""

    odpis: KrsRawOdpis | None = None

    class Config:
        extra = "allow"
