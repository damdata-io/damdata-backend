import os
import json
from datetime import datetime
import httpx
import psycopg
from dotenv import load_dotenv

load_dotenv()

# Config
CEIDG_API_TOKEN = os.getenv("CEIDG_API_TOKEN")
CEIDG_API_URL = "https://dane.biznes.gov.pl/api/ceidg/v3/firmy"

DB_HOST = os.getenv("DB_HOST")
DB_PORT = int(os.getenv("DB_PORT", 5432))
DB_NAME = os.getenv("DB_NAME")
DB_USER = os.getenv("DB_USER")
DB_PASS = os.getenv("DB_PASS")

# CEIDG status mapping to unified English statuses
STATUS_MAP = {
    "AKTYWNY": "ACTIVE",
    "ZAWIESZONY": "SUSPENDED",
    "WYKREŚLONY": "INACTIVE",
    "ZAPRZESTANO": "INACTIVE"
}


def parse_ceidg_company(item: dict) -> dict:
    """Maps the raw JSON structure from CEIDG to the DamData database schema."""
    owner = item.get("wlasciciel") or {}
    address = item.get("adresDzialalnosci") or item.get("adresKorespondencyjny") or {}

    # NIP (tax_id) and REGON (reg_id) are nested inside the 'owner' object
    tax_id = str(owner.get("nip") or item.get("nip") or "").strip()
    reg_id = str(owner.get("regon") or item.get("regon") or "").strip()

    # If the entry has no tax ID, use the unique CEIDG entry ID
    if not tax_id:
        ceidg_id = item.get("id") or "UNKNOWN"
        tax_id = f"CEIDG_{ceidg_id}"

    # Name and first/last name
    name = item.get("nazwa") or f"{owner.get('imie', '')} {owner.get('nazwisko', '')}".strip()
    short_name = f"{owner.get('imie', '')} {owner.get('nazwisko', '')}".strip() or None

    # PKD codes (might be empty in list view, will be populated during enrichment)
    main_pkd = item.get("pkdGlowny") or ""
    main_industry = main_pkd[:5] if main_pkd else None
    all_industries = [main_pkd] if main_pkd else []

    # Registration / start date
    start_date = item.get("dataRozpoczecia") or datetime.today().strftime("%Y-%m-%d")

    # Building and apartment number
    building = str(address.get("budynek") or "")
    apartment = str(address.get("lokal") or "")
    if apartment and apartment != "0":
        building = f"{building}/{apartment}"

    # Map status to standardized uppercase English values
    raw_status = item.get("status", "").upper()
    status = STATUS_MAP.get(raw_status, "ACTIVE")

    return {
        "country_code": "PL",
        "tax_id": tax_id,
        "reg_id": reg_id or None,
        "name": name,
        "short_name": short_name,
        "legal_form": "SOLE_PROPRIETORSHIP",
        "status": status,
        "registration_date": start_date,
        "street": address.get("ulica"),
        "building_no": building or None,
        "postal_code": address.get("kod"),
        "city": address.get("miasto") or "Nieznane",
        "voivodeship": address.get("wojewodztwo"),
        "county": address.get("powiat"),
        "main_industry_code": main_industry,
        "all_industry_codes": all_industries,
        "source": "CEIDG",
        "raw_attributes": item
    }


def fetch_and_save_new_companies(limit: int = 25):
    """Fetches the latest registrations and performs an UPSERT in PostgreSQL."""
    if not CEIDG_API_TOKEN:
        raise ValueError("Missing CEIDG_API_TOKEN in the .env file!")

    headers = {
        "Authorization": f"Bearer {CEIDG_API_TOKEN}",
        "Accept": "application/json"
    }

    params = {
        "limit": limit,
        "status": "AKTYWNY"
    }

    print("📡 Querying CEIDG API...")
    with httpx.Client(timeout=30.0) as client:
        response = client.get(CEIDG_API_URL, headers=headers, params=params)

        if response.status_code != 200:
            print(f"❌ CEIDG API Error [{response.status_code}]: {response.text}")
            return

        data = response.json()
        companies = data.get("firmy", [])
        print(f"📥 Fetched {len(companies)} records from CEIDG.")

        if not companies:
            print("No records to process.")
            return

    conn_str = f"host={DB_HOST} port={DB_PORT} dbname={DB_NAME} user={DB_USER} password={DB_PASS}"


    upsert_sql = """
                 INSERT INTO companies (country_code, tax_id, reg_id, name, short_name, legal_form, status, \
                                        registration_date, street, building_no, postal_code, city, \
                                        voivodeship, county, main_industry_code, all_industry_codes, \
                                        raw_attributes, source) \
                 VALUES (%(country_code)s, %(tax_id)s, %(reg_id)s, %(name)s, %(short_name)s, %(legal_form)s, %(status)s, \
                         %(registration_date)s, %(street)s, %(building_no)s, %(postal_code)s, %(city)s, \
                         %(voivodeship)s, %(county)s, %(main_industry_code)s, %(all_industry_codes)s, \
                         %(raw_attributes)s, %(source)s)
                 ON CONFLICT (country_code, tax_id) DO UPDATE SET name           = EXCLUDED.name,
                                                                  status         = EXCLUDED.status,
                                                                  raw_attributes = EXCLUDED.raw_attributes,
                                                                  updated_at     = CURRENT_TIMESTAMP
                 RETURNING id, name, city, tax_id; \
                 """

    with psycopg.connect(conn_str) as conn:
        with conn.cursor() as cur:
            inserted_count = 0
            for raw_company in companies:
                parsed = parse_ceidg_company(raw_company)

                cur.execute(upsert_sql, {
                    **parsed,
                    "raw_attributes": json.dumps(parsed["raw_attributes"])
                })
                result = cur.fetchone()
                inserted_count += 1
                print(f"  💾 Saved: {result[1]} | Tax ID: {result[3]} | City: {result[2]}")

            conn.commit()
            print(f"\n🎉 Successfully saved {inserted_count} companies in the DamData database!")


if __name__ == "__main__":
    fetch_and_save_new_companies(limit=25)
