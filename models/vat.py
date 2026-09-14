from datetime import date, datetime

from pydantic import BaseModel, Field

from models.common import VatEnrichmentCreate

MF_VAT_STATUS_MAPPING = {"Czynny": "ACTIVE", "Zwolniony": "EXEMPT", "Niezarejestrowany": "NOT_REGISTERED"}


class MfVatSubjectRaw(BaseModel):
    """Raw entity data from MF White List API."""

    name: str | None = None
    nip: str | None = None
    statusVat: str | None = "Niezarejestrowany"
    regon: str | None = None
    pesel: str | None = None
    krs: str | None = None
    residenceAddress: str | None = None
    workingAddress: str | None = None
    accountNumbers: list[str] | None = Field(default_factory=list)
    hasVirtualAccounts: bool | None = False
    registrationLegalDate: str | None = None
    registrationDenialDate: str | None = None
    restorationDate: str | None = None
    removalDate: str | None = None

    class Config:
        extra = "allow"

    def to_normalized_vat(self, company_id: str, request_id: str | None = None) -> VatEnrichmentCreate:
        raw_status = (self.statusVat or "").strip()
        normalized_status = MF_VAT_STATUS_MAPPING.get(raw_status, "UNKNOWN")
        is_active = normalized_status == "ACTIVE"

        def parse_date(d_str: str | None) -> date | None:
            if not d_str:
                return None
            try:
                return datetime.strptime(d_str[:10], "%Y-%m-%d").date()
            except (ValueError, TypeError):
                return None

        return VatEnrichmentCreate(
            company_id=company_id,
            nip=(self.nip or "").strip().replace("-", ""),
            vat_status=normalized_status,
            is_vat_active=is_active,
            bank_accounts=self.accountNumbers or [],
            has_virtual_accounts=bool(self.hasVirtualAccounts),
            registration_legal_date=parse_date(self.registrationLegalDate),
            removal_date=parse_date(self.removalDate),
            restoration_date=parse_date(self.restorationDate),
            request_id=request_id,
            raw_data=self.model_dump(),
        )
