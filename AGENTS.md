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
- Use `ON CONFLICT (company_id, contact_type, value) DO UPDATE SET ...` for `company_contacts`.
- Use `ON CONFLICT (company_id, platform, profile_url) DO UPDATE SET ...` for `company_socials`.
- Use `ON CONFLICT (company_id) DO UPDATE SET ...` for `company_enrichment_state`.
- **Never insert duplicate records under any circumstance.**

### B. SQL Injection Prevention & Safe Query Construction
- **NEVER** use string formatting (`f"SELECT ... {var}"`) for SQL queries with variable parameters.
- **ALWAYS** use `psycopg.sql.SQL` for dynamic composable queries, and pass values via placeholders (`%(param_name)s`).

### C. FastAPI & Background Scheduler Connection Pooling Pattern
- **FastAPI Backend:** Use `psycopg_pool.AsyncConnectionPool` with startup pre-warming in `lifespan`. Never use ORMs (SQLAlchemy, Tortoise). Stick to raw, high-performance async psycopg 3. In endpoints, inject database via `db: AsyncConnection = Depends(get_db)`. For internal authorization dependencies, use `get_db_context()` to prevent checking out connections before API key validation.
- **Background Scheduler (`scheduler.py`):** Use a single shared `AsyncConnectionPool` managed by `SchedulerAsyncRunner` initialized once in `main()` via `init_scheduler_pool()`. All cyclic sub-tasks (`run_daily_lead_alerts`, `run_webhook_retries`, `run_trial_lifecycle_checks`, `run_full_sync_cycle`) must reuse this pre-warmed shared pool. **Never instantiate new pools or unpooled sync connections per task execution cycle.**

### D. Authentication, Security & Hybrid Rate Limiting Standard
- Authenticate via `X-API-Key: dam_live_<secret>`.
- Store only cryptographic SHA-256 hashes (`key_hash`) in the database.
- **Hybrid Rate Limiter Engine (`api/limiter.py`):**
  - **In-Memory (Default):** Ultra-low latency (<0.05ms) sliding window via `collections.deque` when `REDIS_URL` is omitted.
  - **Distributed Redis (Multi-Worker):** When `REDIS_URL` is configured, automatically switches to an atomic Lua script on Redis sorted sets (`ZSET`), eliminating TOCTOU race conditions across multi-worker Uvicorn configurations.
  - **Fail-Safe Fallback:** If Redis encounters errors, automatically falls back to in-memory mode without interrupting traffic (zero 500 errors).
- Return standard headers on every request:
  - `X-RateLimit-Limit`
  - `X-RateLimit-Remaining`
  - `X-RateLimit-Reset`
  - `Retry-After` on HTTP 429.
- Tier Access:
  - `TRIAL`: 10 req/min (max 50 lead exports, 7-day duration).
  - `BASIC`: HTTP 403 Forbidden for API (Web portal only, 1,000 exports, masked IBANs & crawler contacts).
  - `PRO`: 120 req/min (10,000 exports, unmasked IBANs, Live Web Crawler).
  - `ENTERPRISE`: 600 req/min (Unlimited exports, automated background enricher, HMAC webhooks).

### E. Webhook Standards & Cryptography
- Webhook signature header format: `X-DamData-Signature: t=<timestamp>,v1=<hmac_sha256_hex>`.
- Custom User-Agent: `DamData-Webhook-Dispatcher/1.0`.
- Outgoing webhooks must be delivered asynchronously with exponential backoff (3 attempts).
- Test webhooks (`/api/v1/user/webhook/test`) must include standard HMAC signatures matching the user's registered webhook secret or deterministic fallback.

### F. Digital Footprint & Live Web Enrichment Standard
1. **Domain Candidate Probing:** Remove legal suffixes (`SP. Z O.O.`, `S.A.`, etc.), strip diacritics, and probe `.pl`, `.com.pl`, `.eu`, `.com`.
2. **Search Engine Fallback:** Probe DuckDuckGo / SearXNG when candidate probing yields no match.
3. **De-obfuscation:** Always unescape HTML entities (`html.unescape`) and decode Cloudflare `data-cfemail` strings.
4. **Phone Normalization:** Enforce strict Polish mobile (`45`, `50`, `51`, `53`, `57`, `60`, `66`, `69`, `72`, `73`, `78`, `79`, `88`) and landline area codes; filter out timestamps, SVGs, and years.

### G. Domain Normalization Standard
When adding new registers (e.g. ARES for CZ, RPO for SK, NAV for HU, Sudski for HR):
1. **Raw Models (`models/<source>.py`):** Define Pydantic models mapping exact JSON structure from upstream register.
2. **Normalizer Method (`to_normalized_payload()`):** Convert raw data into universal domain entities (`CompanyCreate`, `AddressCreate`, `IndustryCodeCreate`, `ParsedCompanyPayload` in `models/common.py`).
3. **Universal Legal Forms:** Map local legal forms to standard ENUM-like strings:
   - `SOLE_PROPRIETORSHIP` (JDG in PL, OSVČ in CZ/SK, Egyéni vállalkozó in HU, Obrt in HR)
   - `LLC` (Sp. z o.o. in PL, s.r.o. in CZ/SK, S.R.L. in RO, Kft. in HU, d.o.o. / j.d.o.o. in HR)
   - `JOINT_STOCK` (S.A. in PL/RO, a.s. in CZ/SK, Zrt./Nyrt. in HU, d.d. in HR)
   - `PARTNERSHIP` (Sp. j., Sp. k., v.o.s., k.s., Bt., Kkt., k.d., j.t.d.)
4. **Universal Industry Codes:** Normalize to European **NACE Rev. 2** (PKD in PL, CZ-NACE, SK-NACE, CAEN in RO, TEÁOR'08 in HU, NKD 2007 in HR).

### H. Lead Alerts & Notification Frequency Standard
- Support two distinct dispatch cadences in [`scheduler.py`](file:///Users/koloseki/PycharmProjects/damdata/scheduler.py):
  - `DAILY`: Dispatched once per 24 hours (if >= 20h since last run), looking back 1 day with up to 5 lead previews.
  - `WEEKLY`: Dispatched **strictly on Mondays** (`weekday() == 0`) (if >= 6 days since last run), looking back 7 days with up to 10 lead previews.
- Dynamic email templates must adapt branding, subject, and copy depending on frequency (`send_daily_lead_alert_email(frequency="DAILY"|"WEEKLY")`).

### I. Concurrency & Anti-DoS Invariants
- **Row-Level Locking (`FOR UPDATE`):** When checking and updating usage quotas (e.g. `check_and_increment_export_quota`), always use `SELECT ... FOR UPDATE` to avoid concurrent TOCTOU race conditions.
- **Wildcard DoS Protection:** Always escape `LIKE` / `ILIKE` metacharacters (`\`, `%`, `_`) via `_escape_like()` for any user-provided string filter on large database tables.

### J. Reverse Proxy & Automatic HTTPS Standard (Caddy-Only)
- **STRICTLY Caddy 2 (Never Nginx, Apache, or manual Certbot):**
  - Use Caddy 2 as the host reverse proxy on Hetzner VPS (`/etc/caddy/Caddyfile` managed via [`scripts/Caddyfile`](file:///Users/koloseki/PycharmProjects/damdata/scripts/Caddyfile)).
  - **Never** install or configure Nginx or Certbot. Caddy handles automatic certificate provisioning and renewal via ACME (Let's Encrypt / ZeroSSL) with HTTP/3 & HTTP/2 enabled by default and zero renewal cron maintenance.
  - Reverse proxy routing:
    - `api.damdata.io` ➔ `127.0.0.1:8000` (Production FastAPI stack)
    - `dev-api.damdata.io` ➔ `127.0.0.1:8001` (Development / Staging FastAPI stack)

### K. Multi-Environment & DEV/PROD Isolation Standard
- **Two Separate Docker Stacks:**
  - **PROD:** [`docker-compose.yml`](file:///Users/koloseki/PycharmProjects/damdata/docker-compose.yml) (API on port `8000`, PostgreSQL on port `5432`, Redis on `6379`, volumes `pgdata`, `pgbackup`). Database name: `damdata`. Live Stripe keys (`sk_live_...`).
  - **DEV / Staging:** [`docker-compose.dev.yml`](file:///Users/koloseki/PycharmProjects/damdata/docker-compose.dev.yml) (API on port `8001`, PostgreSQL on port `5433`, Redis on `6380`, volume `pgdata_dev`). Database name: `damdata_dev`. Test Stripe keys (`sk_test_...`).
  - **Zero Data Leakage:** Development migrations, wipes, and crawler test runs MUST NEVER connect to the production PostgreSQL instance or volume.
  - **CI/CD Automated Deployment:**
    - Pushing to `main` deploys PROD stack via [`.github/workflows/deploy.yml`](file:///Users/koloseki/PycharmProjects/damdata/.github/workflows/deploy.yml) (`/root/damdata`).
    - Pushing to `dev` deploys DEV stack via [`.github/workflows/deploy-dev.yml`](file:///Users/koloseki/PycharmProjects/damdata/.github/workflows/deploy-dev.yml) (`/root/damdata-dev`).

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
│   ├── limiter.py           # Hybrid Sliding-Window Rate Limiter (In-Memory + Redis Lua)
│   ├── schemas/             # Pydantic Request/Response DTO models
│   ├── services/            # Business logic & SQL query builders (psycopg.sql)
│   │   ├── company_service.py # Search, filtering, CDC feed, CSV streaming, contacts
│   │   ├── webhook_service.py # HMAC-SHA256 signer, async dispatcher & retry worker
│   │   ├── support_service.py # AI support chat & ticket processing
│   │   ├── email_service.py   # Resend transactional & lifecycle email engine
│   │   ├── alert_service.py   # Saved search lead alerts & digest generator
│   │   └── user_service.py    # User profile, API keys & export quota manager (row-locked)
│   └── routes/v1/           # API v1 Versioned Endpoints (companies, leads, webhooks, auth, user, billing, support, newsletter)
│
├── clients/                 # HTTP clients for external registers, crawlers & monitoring
│   ├── ceidg_client.py      # CEIDG v3 client (Sole Proprietorships)
│   ├── krs_client.py        # KRS API & Hourly Bulletin client (Commercial Companies)
│   ├── vat_client.py        # MF VAT White List batch verification client
│   ├── enrichment_client.py # Live Web Crawler, Domain Discovery, Cloudflare & Contact extractor
│   ├── email_client.py      # Resend API transactional emails & HTML templates
│   └── monitoring.py        # Sentry & Error Tracking integration
│
├── pipelines/               # Ingestion pipelines & DB persistence logic
│   ├── ceidg_pipeline.py    # CEIDG ETL pipeline
│   ├── krs_pipeline.py      # KRS ETL pipeline
│   ├── vat_enricher.py      # VAT enrichment pipeline
│   └── enrichment_pipeline.py # Digital footprint & live web crawler persistence
│
├── models/                  # Pydantic data schemas & normalization logic
├── db/                      # Database schemas, migrations, deduplication
│   ├── schema.sql           # Canonical PostgreSQL schema & indexes (18 normalized tables)
│   ├── init_db.py           # Database schema initialization script
│   └── deduplicate.py       # Cross-register entity resolution & deduplication
│
├── tests/                   # Complete automated test suite (190 tests)
├── scripts/                 # CI/CD & Deployment automations (Slack deploy notifier, Caddyfile)
├── .github/workflows/       # CI/CD Workflows (Lint, Security, DB Tests, CD Deploy Prod & Dev)
├── scheduler.py             # 24/7 background scheduler with shared async connection pool
├── manage_keys.py           # CLI tool for managing API keys (create, list, revoke)
├── docker-compose.yml       # Production stack: PostgreSQL 18, Redis 7, FastAPI (2 workers), Backups, Scheduler
└── docker-compose.dev.yml   # Development stack: PostgreSQL 18, Redis 7, FastAPI (1 worker), Scheduler (isolated)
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

# 3. Complete Test Suite (Unit, Integration & API - 190 tests)
.venv/bin/python -m unittest discover -s tests -v
```

---

## 🔒 5. Security & Privacy Rules for AI Assistants
1. **Never read, output, or modify `.env` secrets in conversation transcripts.**
2. **Never expose database credentials, API tokens, or SSH keys.**
3. **Database port 5432 and Redis port 6379 must always remain bound to `127.0.0.1` in `docker-compose.yml`.**
