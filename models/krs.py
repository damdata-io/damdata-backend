from datetime import date, datetime
from typing import List, Optional, Dict, Any
from pydantic import BaseModel, Field

from models.common import AddressCreate, IndustryCodeCreate, CompanyCreate, ParsedCompanyPayload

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
    "ODDZIAŁ PRZEDSIĘBIORCY ZAGRANICZNEGO": "FOREIGN_BRANCH"
}


class KrsRawIdentifikatory(BaseModel):
    regon: Optional[str] = None
    nip: Optional[str] = None

    class Config:
        extra = "allow"


class KrsRawDanePodmiotu(BaseModel):
    formaPrawna: Optional[str] = None
    identyfikatory: Optional[KrsRawIdentifikatory] = None
    nazwa: Optional[str] = None
    czyProwadziDzialalnoscZInnymiPodmiotami: Optional[bool] = False
    czyPosiadaStatusOPP: Optional[bool] = False

    class Config:
        extra = "allow"


class KrsRawSiedziba(BaseModel):
    kraj: Optional[str] = "POLSKA"
    wojewodztwo: Optional[str] = None
    powiat: Optional[str] = None
    gmina: Optional[str] = None
    miejscowosc: Optional[str] = None

    class Config:
        extra = "allow"


class KrsRawAdres(BaseModel):
    ulica: Optional[str] = None
    nrDomu: Optional[str] = None
    nrLokalu: Optional[str] = None
    miejscowosc: Optional[str] = None
    kodPocztowy: Optional[str] = None
    poczta: Optional[str] = None
    kraj: Optional[str] = "POLSKA"

    class Config:
        extra = "allow"


class KrsRawSiedzibaIAdres(BaseModel):
    siedziba: Optional[KrsRawSiedziba] = None
    adres: Optional[KrsRawAdres] = None
    adresPocztyElektronicznej: Optional[str] = None
    adresStronyInternetowej: Optional[str] = None
    adresDoDoreczenElektronicznychWpisanyDoBAE: Optional[str] = None

    class Config:
        extra = "allow"


class KrsRawPrzedmiotDzialalnosciItem(BaseModel):
    opis: Optional[str] = None
    kodDzial: Optional[str] = None
    kodKlasa: Optional[str] = None
    kodPodklasa: Optional[str] = None

    class Config:
        extra = "allow"

    def to_pkd_code(self) -> Optional[str]:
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
    przedmiotPrzewazajacejDzialalnosci: Optional[List[KrsRawPrzedmiotDzialalnosciItem]] = Field(default_factory=list)
    przedmiotPozostalejDzialalnosci: Optional[List[KrsRawPrzedmiotDzialalnosciItem]] = Field(default_factory=list)

    class Config:
        extra = "allow"


class KrsRawDzial1(BaseModel):
    danePodmiotu: Optional[KrsRawDanePodmiotu] = None
    siedzibaIAdres: Optional[KrsRawSiedzibaIAdres] = None
    kapital: Optional[Dict[str, Any]] = None
    umowaStatut: Optional[Dict[str, Any]] = None

    class Config:
        extra = "allow"


class KrsRawDzial3(BaseModel):
    przedmiotDzialalnosci: Optional[KrsRawPrzedmiotDzialalnosci] = None

    class Config:
        extra = "allow"


class KrsRawDzial6(BaseModel):
    likwidacja: Optional[Any] = None
    rozwiazanieUniewaznienie: Optional[Any] = None
    zawieszenieWznowienie: Optional[Any] = None

    class Config:
        extra = "allow"


class KrsRawDane(BaseModel):
    dzial1: Optional[KrsRawDzial1] = None
    dzial2: Optional[Dict[str, Any]] = None
    dzial3: Optional[KrsRawDzial3] = None
    dzial4: Optional[Dict[str, Any]] = None
    dzial5: Optional[Dict[str, Any]] = None
    dzial6: Optional[KrsRawDzial6] = None

    class Config:
        extra = "allow"


class KrsRawNaglowekA(BaseModel):
    rejestr: Optional[str] = None
    numerKRS: Optional[str] = None
    dataCzasOdpisu: Optional[str] = None
    stanZDnia: Optional[str] = None
    dataRejestracjiWKRS: Optional[str] = None
    numerOstatniegoWpisu: Optional[int] = None
    dataOstatniegoWpisu: Optional[str] = None
    sygnaturaAktSprawyDotyczacejOstatniegoWpisu: Optional[str] = None
    oznaczenieSaduDokonujacegoOstatniegoWpisu: Optional[str] = None
    stanPozycji: Optional[int] = 1

    class Config:
        extra = "allow"


class KrsRawOdpis(BaseModel):
    """Validates raw JSON record returned by KRS API for a single company."""
    rodzaj: Optional[str] = None
    naglowekA: Optional[KrsRawNaglowekA] = None
    dane: Optional[KrsRawDane] = None

    class Config:
        extra = "allow"

    def to_normalized_payload(self, raw_dict: dict) -> ParsedCompanyPayload:
        """Transforms validated KRS payload into normalized database models."""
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
        def parse_date(d_str: Optional[str]) -> Optional[date]:
            if not d_str:
                return None
            clean_str = d_str.strip()[:10]
            # Try DD.MM.YYYY
            try:
                return datetime.strptime(clean_str, "%d.%m.%Y").date()
            except (ValueError, TypeError):
                pass
            # Try YYYY-MM-DD
            try:
                return datetime.strptime(clean_str, "%Y-%m-%d").date()
            except (ValueError, TypeError):
                return None

        reg_date = parse_date(naglowek.dataRejestracjiWKRS) or parse_date(naglowek.stanZDnia) or date.today()
        start_date = reg_date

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
            raw_data=raw_dict
        )

        # 6. Addresses
        addresses: List[AddressCreate] = []
        city = (adres.miejscowosc or siedziba.miejscowosc or "").strip()
        if city:
            addresses.append(AddressCreate(
                address_type="MAIN",
                street=adres.ulica,
                building_no=adres.nrDomu,
                apartment_no=adres.nrLokalu,
                postal_code=adres.kodPocztowy,
                city=city,
                county=siedziba.powiat,
                voivodeship=siedziba.wojewodztwo,
                country_code="PL"
            ))

        # 7. Industries (PKD codes from dzial3)
        industries: List[IndustryCodeCreate] = []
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

        return ParsedCompanyPayload(
            company=company,
            addresses=addresses,
            industries=industries
        )


class KrsRawResponse(BaseModel):
    """Wrapper for KRS API response containing 'odpis' object."""
    odpis: Optional[KrsRawOdpis] = None

    class Config:
        extra = "allow"
