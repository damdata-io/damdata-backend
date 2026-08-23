# 🤖 AI Agent Guidelines & Project Context: DamData

> **This document provides structural, architectural, and operational rules for AI coding assistants (Antigravity, Cursor, Copilot, Claude, Gemini) working on the DamData repository.**

---

## 🎯 1. Project Mission & Domain Context

**DamData** is an enterprise data engine and B2B SaaS platform designed to capture, normalize, verify, enrich, and expose Central and Eastern European (CEE) business register data:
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

### B. SQL Injection Prevention & Safe Query Construction
- **NEVER** use string formatting (`f"SELECT ... {var}"`) for SQL queries with variable parameters.
- **ALWAYS** use `psycopg.sql.SQL` for dynamic composable queries, and pass values via placeholders (`%(param_name)s`).

### C. FastAPI & Database Connection Pooling Pattern
- Use `psycopg_pool.AsyncConnectionPool` with startup pre-warming.
- Never use ORMs (SQLAlchemy, Tortoise). Stick to raw, high-performance async psycopg 3.
- In endpoints, inject database via `db: AsyncConnection = Depends(get_db)`.
- For internal authorization dependencies, use `get_db_context()` to prevent checking out connections before API key validation.

### D. Authentication, Security & Rate Limiting Standard
- Authenticate via `X-API-Key: dam_live_<secret>`.
- Store only cryptographic SHA-256 hashes (`key_hash`) in the database.
- Enforce per-tier sliding window rate limiting via `api/limiter.py` (< 0.05ms latency).
- Return standard headers on every request:
  - `X-RateLimit-Limit`
  - `X-RateLimit-Remaining`
  - `X-RateLimit-Reset`
  - `Retry-After` on HTTP 429.
- Tier Access: `TRIAL` (10 req/min), `BASIC` (HTTP 403 Forbidden for API), `PRO` (120 req/min), `ENTERPRISE` (600 req/min).

### E. Webhook Standards & Cryptography
- Webhook signature header format: `X-DamData-Signature: t=<timestamp>,v1=<hmac_sha256_hex>`.
- Custom User-Agent: `DamData-Webhook-Dispatcher/1.0`.
- All outgoing webhooks must be delivered asynchronously with exponential backoff (3 attempts).

### F. Domain Normalization Standard
When adding new registers (e.g. ARES for CZ, RPO for SK, NAV for HU, Sudski for HR):
1. **Raw Models (`models/<source>.py`):** Define Pydantic models mapping exact JSON structure from upstream register.
2. **Normalizer Method (`to_normalized_payload()`):** Convert raw data into universal domain entities (`CompanyCreate`, `AddressCreate`, `IndustryCodeCreate`, `ParsedCompanyPayload` in `models/common.py`).
3. **Universal Legal Forms:** Map local legal forms to standard ENUM-like strings:
   - `SOLE_PROPRIETORSHIP` (JDG in PL, OSVČ in CZ/SK, Egyéni vállalkozó in HU, Obrt in HR)
   - `LLC` (Sp. z o.o. in PL, s.r.o. in CZ/SK, S.R.L. in RO, Kft. in HU, d.o.o. / j.d.o.o. in HR)
   - `JOINT_STOCK` (S.A. in PL/RO, a.s. in CZ/SK, Zrt./Nyrt. in HU, d.d. in HR)
   - `PARTNERSHIP` (Sp. j., Sp. k., v.o.s., k.s., Bt., Kkt., k.d., j.t.d.)
4. **Universal Industry Codes:** Normalize to European **NACE Rev. 2** (PKD in PL, CZ-NACE, SK-NACE, CAEN in RO, TEÁOR'08 in HU, NKD 2007 in HR).

---

## 📂 3. Directory Layout & Responsibilities

```text
damdata/
├── api/                     # High-performance FastAPI REST Backend
│   ├── main.py              # Application entrypoint, CORS, Sentry ASGI, Lifespan
│   ├── config.py            # Pydantic Settings reading .env environment variables
│   ├── database.py          # Asynchronous PostgreSQL pool (psycopg-pool) & health probe
│   ├── security.py          # API key generator & SHA-256 cryptographic hashing
│   ├── dependencies.py      # X-API-Key verification & tier-based access guard
│   ├── limiter.py           # In-Memory sliding-window rate limiter (<0.05ms)
│   ├── schemas/             # Pydantic Request/Response DTO models
│   ├── services/            # Business logic & SQL query builders (psycopg.sql)
│   └── routes/v1/           # API v1 Versioned Endpoints (companies, leads, webhooks, auth)
│
├── clients/                 # HTTP clients for external registers & monitoring
│   ├── ceidg_client.py      # CEIDG v3 client
│   ├── krs_client.py        # KRS API & Biuletyn Godzinowy client
│   ├── vat_client.py        # MF VAT White List batch client
│   └── monitoring.py        # Sentry & Error Tracking integration
│
├── pipelines/               # Ingestion pipelines & DB persistence logic
│   ├── ceidg_pipeline.py    # CEIDG ETL pipeline
│   ├── krs_pipeline.py      # KRS ETL pipeline
│   └── vat_enricher.py      # VAT enrichment pipeline
│
├── models/                  # Pydantic data schemas & normalization logic
├── db/                      # Database schemas, migrations, deduplication
│   ├── schema.sql           # Canonical PostgreSQL schema & indexes
│   ├── init_db.py           # Database schema initialization script
│   └── deduplicate.py       # Cross-register entity resolution & deduplication
│
├── tests/                   # Complete automated test suite (42+ tests)
├── .github/workflows/       # CI/CD Workflows (Lint, Security, DB Tests, CD Deploy)
├── scheduler.py             # 24/7 background scheduler with Sentry Crons heartbeats
├── manage_keys.py           # CLI tool for managing API keys (create, list, revoke)
└── docker-compose.yml       # PostgreSQL 18, FastAPI, Daily Backups, Background Scheduler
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

# 3. Complete Test Suite (Unit, Integration & API)
.venv/bin/python -m unittest discover -s tests -v
```

---

## 🔒 5. Security & Privacy Rules for AI Assistants
1. **Never read, output, or modify `.env` secrets in conversation transcripts.**
2. **Never expose database credentials, API tokens, or SSH keys.**
3. **Database port 5432 must always remain bound to `127.0.0.1:5432` in `docker-compose.yml`.**
