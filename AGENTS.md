# 🤖 AI Agent Guidelines & Project Context: DamData

> **This document provides structural, architectural, and operational rules for AI coding assistants (Antigravity, Cursor, Copilot, Claude, Gemini) working on the DamData repository.**

---

## 🎯 1. Project Mission & Domain Context

**DamData** is an enterprise data engine and B2B SaaS platform designed to capture, normalize, verify, and enrich business register data across the Central and Eastern European (CEE) region:
- 🇵🇱 **Poland:** CEIDG (Sole Proprietorships), KRS (Commercial Companies / Sp. z o.o.), MF White List (VAT status & IBANs).
- 🇨🇿 **Czechia (Upcoming):** ARES (Administrativní registr ekonomických subjektů).
- 🇸🇰 **Slovakia (Upcoming):** RPO (Register právnických osôb).
- 🇷🇴 **Romania (Upcoming):** ONRC (Oficiul Național al Registrului Comerțului).
- 🇭🇺 **Hungary (Upcoming):** E-Cégjegyzék / NAV (National Tax & Customs Administration).
- 🇭🇷 **Croatia (Upcoming):** Sudski & Obrtni Registar (Ministry of Justice & Economy).

**Target Market:** B2B Sales Teams selling POS payment terminals, accounting software, leasing, and banking services who need real-time, verified newly registered company leads.

---

## 🏛️ 2. Core Architectural Rules & Invariants

### A. Strict Database Idempotency (Non-Negotiable)
- All ingestion pipelines MUST be 100% idempotent.
- Every company record is uniquely identified by `(country_code, tax_id)`.
- Use `ON CONFLICT (country_code, tax_id) DO UPDATE SET ...` for `companies`.
- Use `ON CONFLICT (company_id, address_type) DO UPDATE SET ...` for `addresses`.
- Use `ON CONFLICT (company_id, code) DO NOTHING` for `company_industries`.
- Use `ON CONFLICT (company_id) DO UPDATE SET ...` for `company_vat_enrichment`.
- **Never insert duplicate records under any circumstance.**

### B. SQL Injection Prevention
- **NEVER** use string formatting (`f"SELECT ... {var}"`) for SQL queries.
- **ALWAYS** use parameterized queries with `psycopg` placeholders (`%s` or `%(param_name)s`).

### C. Domain Normalization Standard
When adding new registers (e.g. ARES for CZ, RPO for SK, NAV for HU, Sudski for HR):
1. **Raw Models (`models/<source>.py`):** Define Pydantic models mapping exact JSON structure from upstream register.
2. **Normalizer Method (`to_normalized_payload()`):** Convert raw data into universal domain entities (`CompanyCreate`, `AddressCreate`, `IndustryCodeCreate`, `ParsedCompanyPayload` in `models/common.py`).
3. **Universal Legal Forms:** Map local legal forms to standard ENUM-like strings:
   - `SOLE_PROPRIETORSHIP` (JDG in PL, OSVČ in CZ/SK, Egyéni vállalkozó in HU, Obrt in HR)
   - `LLC` (Sp. z o.o. in PL, s.r.o. in CZ/SK, S.R.L. in RO, Kft. in HU, d.o.o. / j.d.o.o. in HR)
   - `JOINT_STOCK` (S.A. in PL/RO, a.s. in CZ/SK, Zrt./Nyrt. in HU, d.d. in HR)
   - `PARTNERSHIP` (Sp. j., Sp. k., v.o.s., k.s., Bt., Kkt., k.d., j.t.d.)
4. **Universal Industry Codes:** Normalize to European **NACE Rev. 2** (PKD in PL, CZ-NACE, SK-NACE, CAEN in RO, TEÁOR'08 in HU, NKD 2007 in HR).

### D. Upstream API Resilience
- Use `tenacity` retry loops with exponential backoff on network errors (`httpx.NetworkError`, `httpx.TimeoutException`) and Rate Limits (`429 Too Many Requests`).
- Log execution progress and errors into `sync_logs` table.

---

## 📂 3. Directory Layout & Responsibilities

```text
damdata/
├── clients/              # HTTP clients for external registers & monitoring
│   ├── ceidg_client.py   # CEIDG v3 client
│   ├── krs_client.py     # KRS API & Biuletyn Godzinowy client
│   ├── vat_client.py     # MF VAT White List batch client
│   └── monitoring.py     # Sentry & Error Tracking integration
│
├── pipelines/            # Ingestion pipelines & DB persistence logic
│   ├── ceidg_pipeline.py # CEIDG ETL pipeline
│   ├── krs_pipeline.py   # KRS ETL pipeline
│   └── vat_enricher.py   # VAT enrichment pipeline
│
├── models/               # Pydantic data schemas & normalization logic
│   ├── common.py         # Universal domain models (Company, Address, Industry)
│   ├── ceidg.py          # CEIDG raw schemas & converter
│   ├── krs.py            # KRS raw schemas & converter
│   └── vat.py            # MF VAT raw schemas & converter
│
├── db/                   # Database schemas, migrations, deduplication
│   ├── schema.sql        # Canonical PostgreSQL schema & indexes
│   ├── init_db.py        # Database schema initialization script
│   └── deduplicate.py    # Cross-register entity resolution & deduplication
│
├── tests/                # Test suites (Unit, Integration, Idempotency)
│   ├── test_ceidg.py
│   ├── test_krs.py
│   ├── test_vat.py
│   ├── test_deduplicate.py
│   └── test_integration_db.py
│
├── .github/workflows/    # CI/CD Workflows
│   ├── ci.yml            # Lint (Ruff), Security (Bandit), Tests (PostgreSQL)
│   └── deploy.yml        # Automated zero-touch CD deploy to Hetzner VPS
│
├── scheduler.py          # 24/7 background scheduler with Sentry Crons heartbeats
└── docker-compose.yml    # PostgreSQL 18, Daily Backups, Background Scheduler
```

---

## 🧪 4. Testing & Code Quality Protocol

Before committing or concluding any AI task, **ALL of the following checks must pass with 0 errors**:

```bash
# 1. Lint and auto-formatting
.venv/bin/ruff check .
.venv/bin/ruff format --check .

# 2. Static Application Security Testing (SAST)
.venv/bin/bandit -r . -x ./tests,./.venv -ll

# 3. Complete Test Suite (Unit & End-to-End Database Integration)
.venv/bin/python -m unittest discover -s tests -v
```

---

## 🔒 5. Security & Privacy Rules for AI Assistants
1. **Never read, output, or modify `.env` secrets in conversation transcripts.**
2. **Never expose database credentials, API tokens, or SSH keys.**
3. **Database port 5432 must always remain bound to `127.0.0.1:5432` in `docker-compose.yml`.**
