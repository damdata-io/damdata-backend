"""
On-Demand Live Company Lookup Service.
Coordinates real-time querying across CEIDG v3, KRS, and MF VAT White List when a requested
company is not yet indexed in DamData's relational database.
"""

import asyncio
import contextlib
import json
from typing import Any

from psycopg import AsyncConnection

from clients.ceidg_client import CeidgClient
from clients.enrichment_client import is_aggregator_or_directory_domain
from clients.krs_client import KrsClient
from clients.vat_client import VatWhitelistClient
from models.common import (
    AddressCreate,
    CompanyCreate,
    ParsedCompanyPayload,
    VatEnrichmentCreate,
)


async def _upsert_company_payload_async(
    cur: Any, payload: ParsedCompanyPayload, vat_enrichment: VatEnrichmentCreate | None = None
) -> str:
    """Async relational upsert for normalized company payload, addresses, industries, and VAT."""
    c = payload.company

    # 1. Upsert Company
    company_sql = """
        INSERT INTO companies (
            country_code, source, source_id, legal_form, tax_id, vat_id, reg_id, court_id,
            name, short_name, status, registration_date, start_date, raw_data, updated_at
        )
        VALUES (
            %(country_code)s, %(source)s, %(source_id)s, %(legal_form)s, %(tax_id)s, %(vat_id)s, %(reg_id)s, %(court_id)s,
            %(name)s, %(short_name)s, %(status)s, %(registration_date)s, %(start_date)s, %(raw_data)s, CURRENT_TIMESTAMP
        )
        ON CONFLICT (country_code, tax_id) DO UPDATE SET
            legal_form = CASE
                WHEN EXCLUDED.legal_form IS NOT NULL AND EXCLUDED.legal_form != 'OTHER' THEN EXCLUDED.legal_form
                WHEN companies.legal_form = 'OTHER' AND EXCLUDED.legal_form != 'OTHER' THEN EXCLUDED.legal_form
                ELSE companies.legal_form
            END,
            name = EXCLUDED.name,
            short_name = COALESCE(EXCLUDED.short_name, companies.short_name),
            status = EXCLUDED.status,
            source = CASE
                WHEN companies.source = 'MF_VAT' AND EXCLUDED.source IN ('CEIDG', 'KRS') THEN EXCLUDED.source
                ELSE companies.source
            END,
            reg_id = COALESCE(EXCLUDED.reg_id, companies.reg_id),
            court_id = COALESCE(EXCLUDED.court_id, companies.court_id),
            vat_id = COALESCE(EXCLUDED.vat_id, companies.vat_id),
            registration_date = COALESCE(
                LEAST(companies.registration_date, EXCLUDED.registration_date),
                companies.registration_date,
                EXCLUDED.registration_date
            ),
            start_date = COALESCE(
                LEAST(companies.start_date, EXCLUDED.start_date),
                companies.start_date,
                EXCLUDED.start_date
            ),
            raw_data = EXCLUDED.raw_data,
            updated_at = CURRENT_TIMESTAMP
        RETURNING id;
    """

    await cur.execute(
        company_sql,
        {
            "country_code": c.country_code,
            "source": c.source,
            "source_id": c.source_id,
            "legal_form": c.legal_form,
            "tax_id": c.tax_id,
            "vat_id": c.vat_id,
            "reg_id": c.reg_id,
            "court_id": c.court_id,
            "name": c.name,
            "short_name": c.short_name,
            "status": c.status,
            "registration_date": c.registration_date,
            "start_date": c.start_date,
            "raw_data": json.dumps(c.raw_data),
        },
    )
    row = await cur.fetchone()
    company_id = str(row[0])

    # 2. Upsert Addresses
    address_sql = """
        INSERT INTO addresses (
            company_id, address_type, street, building_no, apartment_no,
            postal_code, city, county, voivodeship, country_code, updated_at
        )
        VALUES (
            %(company_id)s, %(address_type)s, %(street)s, %(building_no)s, %(apartment_no)s,
            %(postal_code)s, %(city)s, %(county)s, %(voivodeship)s, %(country_code)s, CURRENT_TIMESTAMP
        )
        ON CONFLICT (company_id, address_type) DO UPDATE SET
            street = EXCLUDED.street,
            building_no = EXCLUDED.building_no,
            apartment_no = EXCLUDED.apartment_no,
            postal_code = EXCLUDED.postal_code,
            city = EXCLUDED.city,
            county = EXCLUDED.county,
            voivodeship = EXCLUDED.voivodeship,
            country_code = EXCLUDED.country_code,
            updated_at = CURRENT_TIMESTAMP;
    """
    for addr in payload.addresses:
        await cur.execute(
            address_sql,
            {
                "company_id": company_id,
                "address_type": addr.address_type,
                "street": addr.street,
                "building_no": addr.building_no,
                "apartment_no": addr.apartment_no,
                "postal_code": addr.postal_code,
                "city": addr.city,
                "county": addr.county,
                "voivodeship": addr.voivodeship,
                "country_code": addr.country_code,
            },
        )

    # 3. Upsert Industries (PKD)
    ind_sql = """
        INSERT INTO company_industries (company_id, code, is_main)
        VALUES (%(company_id)s, %(code)s, %(is_main)s)
        ON CONFLICT (company_id, code) DO UPDATE SET
            is_main = EXCLUDED.is_main;
    """
    for ind in payload.industries:
        await cur.execute(
            ind_sql,
            {
                "company_id": company_id,
                "code": ind.code,
                "is_main": ind.is_main,
            },
        )

    # 4. Upsert Contacts from raw_data if present
    raw = c.raw_data or {}
    contact_candidates: list[tuple[str, str, str]] = []
    if raw.get("email"):
        contact_candidates.append(("EMAIL", str(raw["email"]).strip(), "Główny e-mail"))
    if raw.get("phone") or raw.get("telefon"):
        ph = str(raw.get("phone") or raw.get("telefon")).strip()
        contact_candidates.append(("PHONE", ph, "Telefon rejestrowy"))
    if raw.get("website") or raw.get("stronaWww"):
        site = str(raw.get("website") or raw.get("stronaWww")).strip()
        if not is_aggregator_or_directory_domain(site):
            contact_candidates.append(("WEBSITE", site, "Strona WWW"))

    contact_sql = """
        INSERT INTO company_contacts (
            company_id, contact_type, value, label, source, is_verified, is_primary, is_custom_domain, confidence_score, updated_at
        )
        VALUES (
            %(company_id)s, %(contact_type)s, %(value)s, %(label)s, 'REGISTER', TRUE, TRUE, TRUE, 1.0, CURRENT_TIMESTAMP
        )
        ON CONFLICT (company_id, contact_type, value) DO UPDATE SET
            label = COALESCE(EXCLUDED.label, company_contacts.label),
            updated_at = CURRENT_TIMESTAMP;
    """
    for c_type, c_val, c_lbl in contact_candidates:
        if c_val:
            await cur.execute(
                contact_sql,
                {
                    "company_id": company_id,
                    "contact_type": c_type,
                    "value": c_val,
                    "label": c_lbl,
                },
            )

    # 5. Upsert VAT Enrichment if provided
    if vat_enrichment:
        vat_sql = """
            INSERT INTO company_vat_enrichment (
                company_id, nip, vat_status, is_vat_active, bank_accounts,
                has_virtual_accounts, registration_legal_date, removal_date,
                restoration_date, request_id, checked_at, raw_data, updated_at
            )
            VALUES (
                %(company_id)s, %(nip)s, %(vat_status)s, %(is_vat_active)s, %(bank_accounts)s,
                %(has_virtual_accounts)s, %(registration_legal_date)s, %(removal_date)s,
                %(restoration_date)s, %(request_id)s, CURRENT_TIMESTAMP, %(raw_data)s, CURRENT_TIMESTAMP
            )
            ON CONFLICT (company_id) DO UPDATE SET
                vat_status = EXCLUDED.vat_status,
                is_vat_active = EXCLUDED.is_vat_active,
                bank_accounts = EXCLUDED.bank_accounts,
                has_virtual_accounts = EXCLUDED.has_virtual_accounts,
                registration_legal_date = EXCLUDED.registration_legal_date,
                removal_date = EXCLUDED.removal_date,
                restoration_date = EXCLUDED.restoration_date,
                request_id = EXCLUDED.request_id,
                checked_at = EXCLUDED.checked_at,
                raw_data = EXCLUDED.raw_data,
                updated_at = CURRENT_TIMESTAMP;
        """
        await cur.execute(
            vat_sql,
            {
                "company_id": company_id,
                "nip": vat_enrichment.nip,
                "vat_status": vat_enrichment.vat_status,
                "is_vat_active": vat_enrichment.is_vat_active,
                "bank_accounts": vat_enrichment.bank_accounts,
                "has_virtual_accounts": vat_enrichment.has_virtual_accounts,
                "registration_legal_date": vat_enrichment.registration_legal_date,
                "removal_date": vat_enrichment.removal_date,
                "restoration_date": vat_enrichment.restoration_date,
                "request_id": vat_enrichment.request_id,
                "raw_data": json.dumps(vat_enrichment.raw_data),
            },
        )

    return company_id


def _detect_legal_form_from_name(name: str | None) -> str:
    if not name:
        return "OTHER"
    upper = name.upper()
    if any(x in upper for x in ["SPÓŁKA Z O.O.", "SP. Z O.O.", "SP Z O.O", "SPÓŁKA Z OGRANICZONĄ ODPOWIEDZIALNOŚCIĄ"]):
        return "LLC"
    if (
        any(x in upper for x in ["SPÓŁKA AKCYJNA", " S.A.", " S.A "])
        or upper.endswith(" S.A.")
        or upper.endswith(" SA")
    ):
        return "JOINT_STOCK"
    if any(
        x in upper for x in ["SPÓŁKA KOMANDYTOWA", "SP. K.", "SPÓŁKA JAWNA", "SP. J.", "SPÓŁKA PARTNERSKA", "SP. P."]
    ):
        return "PARTNERSHIP"
    if (
        any(x in upper for x in ["SPÓŁKA CYWILNA", " S.C.", " S.C "])
        or upper.endswith(" S.C.")
        or upper.endswith(" SC")
    ):
        return "CIVIL_PARTNERSHIP"
    return "OTHER"


async def lookup_and_persist_company_on_demand(identifier: str, db: AsyncConnection) -> bool:
    """
    Coordinates live query against CEIDG, KRS, and MF White List for an unrecognized entity.
    If found, normalizes and persists the entity into PostgreSQL, committing the transaction.
    Returns True if an entity was successfully discovered and persisted.
    """
    clean_id = identifier.replace("-", "").strip()
    if not clean_id:
        return False

    ceidg_client = None
    with contextlib.suppress(Exception):
        ceidg_client = CeidgClient()

    krs_client = KrsClient()
    vat_client = VatWhitelistClient()

    found_payload: ParsedCompanyPayload | None = None
    vat_enrichment: VatEnrichmentCreate | None = None
    tax_id_for_vat: str | None = None

    # Scenario A: 10-digit Polish NIP
    if len(clean_id) == 10 and clean_id.isdigit():
        tax_id_for_vat = clean_id

        # 1. Probe CEIDG
        if ceidg_client:
            try:
                ceidg_raw = await asyncio.to_thread(ceidg_client.get_company_by_nip, clean_id)
                if ceidg_raw:
                    found_payload = ceidg_raw.to_normalized_payload(ceidg_raw.model_dump())
            except Exception as e:
                print(f"⚠️ [On-Demand CEIDG Error]: {e}")

        # 2. Probe MF VAT White List (gives KRS & status if company is a legal entity)
        mf_subject = None
        req_id = None
        try:
            mf_subject, req_id = await asyncio.to_thread(vat_client.check_single_nip, clean_id)
        except Exception as e:
            print(f"⚠️ [On-Demand VAT Error]: {e}")

        if mf_subject and mf_subject.nip:
            vat_enrichment = mf_subject.to_normalized_vat(company_id="", request_id=req_id)

        # 3. If not found in CEIDG, check if KRS is present from MF White List or probe KRS
        if not found_payload and mf_subject and mf_subject.krs:
            clean_krs = str(mf_subject.krs).strip().zfill(10)
            try:
                krs_raw = await asyncio.to_thread(krs_client.get_company_by_krs, clean_krs)
                if krs_raw:
                    found_payload = krs_raw.to_normalized_payload(krs_raw.model_dump())
            except Exception as e:
                print(f"⚠️ [On-Demand KRS Error]: {e}")

        # 4. Fallback: If found on White List but not in CEIDG or KRS (e.g. civil partnership)
        if not found_payload and mf_subject and mf_subject.name:
            addr = mf_subject.workingAddress or mf_subject.residenceAddress or "Polska"
            detected_form = _detect_legal_form_from_name(mf_subject.name)
            found_payload = ParsedCompanyPayload(
                company=CompanyCreate(
                    country_code="PL",
                    source="MF_VAT",
                    source_id=clean_id,
                    legal_form=detected_form,
                    tax_id=clean_id,
                    vat_id=f"PL{clean_id}",
                    reg_id=mf_subject.regon,
                    court_id=mf_subject.krs,
                    name=mf_subject.name,
                    short_name=None,
                    status="ACTIVE" if mf_subject.statusVat == "Czynny" else "UNKNOWN",
                    registration_date=vat_enrichment.registration_legal_date if vat_enrichment else None,
                    start_date=vat_enrichment.registration_legal_date if vat_enrichment else None,
                    raw_data=mf_subject.model_dump(),
                ),
                addresses=[
                    AddressCreate(
                        address_type="MAIN",
                        street=None,
                        building_no=None,
                        apartment_no=None,
                        postal_code=None,
                        city=addr,
                        county=None,
                        voivodeship=None,
                        country_code="PL",
                    )
                ],
                industries=[],
            )

    # Scenario B: KRS Number (starts with 0000 or up to 10 digits without NIP prefix)
    elif (clean_id.startswith("0000") or len(clean_id) in (9, 10)) and clean_id.isdigit():
        clean_krs = clean_id.zfill(10)
        try:
            krs_raw = await asyncio.to_thread(krs_client.get_company_by_krs, clean_krs)
            if krs_raw:
                found_payload = krs_raw.to_normalized_payload(krs_raw.model_dump())
                tax_id_for_vat = found_payload.company.tax_id
                if tax_id_for_vat and not tax_id_for_vat.startswith("KRS_"):
                    mf_subject, req_id = await asyncio.to_thread(vat_client.check_single_nip, tax_id_for_vat)
                    if mf_subject and mf_subject.nip:
                        vat_enrichment = mf_subject.to_normalized_vat(company_id="", request_id=req_id)
        except Exception as e:
            print(f"⚠️ [On-Demand KRS Direct Error]: {e}")

    # If an entity was discovered in public registers, persist it in the database
    if found_payload:
        try:
            async with db.cursor() as cur:
                company_id = await _upsert_company_payload_async(cur, found_payload, vat_enrichment)
                await db.commit()
                print(
                    f"✨ [On-Demand Discovery] Successfully fetched and persisted company {company_id} ({found_payload.company.name})"
                )
                return True
        except Exception as e:
            await db.rollback()
            print(f"❌ [On-Demand Persistence Error]: {e}")
            return False

    return False
