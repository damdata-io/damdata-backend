# 🚀 DamData – CEE Company Intelligence & B2B Lead Platform

[![CI - Lint, Security & Tests](https://github.com/koloseki/damdata/actions/workflows/ci.yml/badge.svg)](https://github.com/koloseki/damdata/actions/workflows/ci.yml)
[![CD - Deploy to Production](https://github.com/koloseki/damdata/actions/workflows/deploy.yml/badge.svg)](https://github.com/koloseki/damdata/actions/workflows/deploy.yml)
[![Python Version](https://img.shields.io/badge/python-3.14%2B-blue.svg)](https://www.python.org/downloads/)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-18--alpine-336791.svg)](https://www.postgresql.org/)
[![Redis](https://img.shields.io/badge/Redis-7--alpine-DC382D.svg)](https://redis.io/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115%2B-009688.svg)](https://fastapi.tiangolo.com/)
[![Tests](https://img.shields.io/badge/tests-175%20passed-success.svg)](https://github.com/koloseki/damdata)
[![Code Style: Ruff](https://img.shields.io/badge/code%20style-ruff-000000.svg)](https://github.com/astral-sh/ruff)
[![Security: Bandit](https://img.shields.io/badge/security-bandit-yellow.svg)](https://github.com/PyCQA/bandit)

**DamData** is an automated, enterprise-grade data ingestion, verification, and enrichment engine for Central and Eastern European (CEE) business registers (**Poland, Czechia, Slovakia, Romania, Hungary, and Croatia**). 

Built specifically for **B2B SaaS lead generation** (POS terminal distributors, accounting firms, leasing, banking, and software agencies), it captures newly registered entities in real-time, extracts direct contacts and digital footprints, verifies VAT White List statuses and bank accounts, deduplicates records, and exposes high-performance REST APIs & sub-60s Webhooks.

---

## 🏗️ Architecture & Tech Stack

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
│   │   ├── auth.py          # ApiKey schemas, PlanTier definitions & quotas
│   │   ├── company.py       # Company, Lead & Contact search/filter models
│   │   ├── webhook.py       # Webhook subscription & delivery models
│   │   ├── support.py       # AI Support chat & Helpdesk ticketing models
│   │   └── health.py        # System health & liveness probe schemas
│   ├── services/            # Business logic & SQL query builders (psycopg.sql)
│   │   ├── company_service.py # Search, filtering, CDC feed, CSV streaming, contacts
│   │   ├── webhook_service.py # HMAC-SHA256 signer, async dispatcher & retry worker
│   │   ├── support_service.py # AI support chat & ticket processing
│   │   ├── email_service.py   # Resend transactional & lifecycle email engine
│   │   ├── alert_service.py   # Saved search lead alerts & digest generator
│   │   └── user_service.py    # User profile, API keys & export quota manager (row-locked)
│   └── routes/v1/           # API v1 Versioned Endpoints
│       ├── companies.py     # GET /companies, /feed, /{id}, /export, POST /{id}/enrich
│       ├── leads.py         # GET /leads, /leads/feed, /leads/export (Sales Feed)
│       ├── webhooks.py      # POST, GET, DELETE /webhooks, /deliveries, /test
│       ├── auth.py          # GET /auth/me, POST /refresh, /forgot-password, /reset-password
│       ├── user.py          # GET, PATCH /user/profile, /alerts, /export-quota
│       ├── billing.py       # POST /billing/checkout, GET /portal, /simulate, POST /webhook
│       ├── support.py       # POST /support/chat, /tickets
│       └── newsletter.py    # POST /newsletter/subscribe, /unsubscribe
│
├── clients/                 # HTTP clients & data extractors
│   ├── ceidg_client.py      # CEIDG v3 client (Sole Proprietorships)
│   ├── krs_client.py        # KRS API & Hourly Bulletin client (Commercial Companies)
│   ├── vat_client.py        # MF VAT White List batch verification client
│   ├── enrichment_client.py # Live Web Crawler, Domain Discovery, Cloudflare & Contact extractor
│   ├── email_client.py      # Resend API transactional emails & HTML templates
│   └── monitoring.py        # Sentry & Error Tracking integration
│
├── pipelines/               # ETL pipelines with idempotent PostgreSQL upsert routines
│   ├── ceidg_pipeline.py    # CEIDG ETL pipeline
│   ├── krs_pipeline.py      # KRS ETL pipeline
│   ├── vat_enricher.py      # VAT White List enrichment pipeline
│   └── enrichment_pipeline.py # Digital footprint & live web enrichment pipeline
│
├── models/                  # Pydantic schemas (raw register payloads & universal domain models)
├── db/                      # Database schema, init scripts, indexes, and deduplication engine
│   ├── schema.sql           # Canonical PostgreSQL schema & indexes (18 normalized tables)
│   ├── init_db.py           # Database schema initialization script
│   └── deduplicate.py       # Cross-register entity resolution & deduplication
│
├── tests/                   # Automated unit, integration, and API test suite (175 tests)
├── scripts/                 # CI/CD & Deployment automations
│   └── deploy_notify.py     # Slack deployment notifications (Backend ⚙️ vs Frontend 🌐)
├── .github/workflows/       # CI/CD workflows (Ruff, Bandit, PostgreSQL E2E tests, SSH Auto-Deploy)
├── docker-compose.yml       # Production stack: PostgreSQL 18, Redis 7, FastAPI (2 workers), Backups, Scheduler
├── scheduler.py             # Resilient 24/7 background scheduler with shared async connection pool
├── manage_keys.py           # CLI tool for generating, listing, and revoking API keys
├── fetch_ceidg.py           # CLI entrypoint for CEIDG sole proprietorship sync
├── fetch_krs.py             # CLI entrypoint for KRS companies (Sp. z o.o., S.A., etc.)
└── enrich_vat.py            # CLI entrypoint for Ministry of Finance VAT White List verification
```

---

## ⚡ Quick Start (Local Development)

### 1. Clone & Setup Virtual Environment
```bash
git clone https://github.com/koloseki/damdata.git
cd damdata
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 2. Configure Environment Variables
```bash
cp .env.example .env
# Supply your DB credentials, CEIDG token, Resend API key, and Sentry DSN in .env
```

### 3. Start Database & FastAPI Locally
```bash
# Start PostgreSQL & Redis containers
docker compose up -d postgres redis

# Initialize database schema (18 normalized tables)
python -m db.init_db

# Start FastAPI server with hot-reloading
uvicorn api.main:app --reload --port 8000
```

### 4. Interactive OpenAPI / Swagger UI
Open your browser and navigate to:
- 👉 **Swagger UI:** `http://127.0.0.1:8000/docs`
- 👉 **ReDoc:** `http://127.0.0.1:8000/redoc`
- 👉 **Health Probe:** `http://127.0.0.1:8000/healthz`

---

## 🔑 API Key Management & SaaS Subscription Tiers

All API v1 endpoints (except health probes) require authentication via `X-API-Key: dam_live_<secret>`.

### Subscription Tiers:
| Plan Tier | Price (Monthly / Yearly) | API Access | Rate Limit | Features & Lead Quota |
| :--- | :---: | :---: | :--- | :--- |
| **`TRIAL`** | 0 PLN (7 dni) | ✅ | **10 req/min** | 7-day trial, max 50 lead exports, full web access |
| **`BASIC`** | 179 zł / 149 zł | ❌ *(403)* | — | Web portal, 1,000 exports, masked IBANs & crawler contacts |
| **`PRO`** | 499 zł / 399 zł | ✅ | **120 req/min** | 10,000 exports, unmasked IBANs, Live Web Crawler |
| **`ENTERPRISE`** | Wycena indywidualna / Custom | ✅ | **600 req/min** | Unlimited exports, automated crawler, sub-60s webhooks |
| **`PARTNER`** | Custom | ✅ | **1200 req/min** | Custom CEE feed pipelines & dedicated database replica |

### CLI Management (`manage_keys.py`):
```bash
# Create a new PRO API key:
python manage_keys.py create --name "POS Client Warsaw" --tier PRO

# Create a 7-day TRIAL key:
python manage_keys.py create --name "Test Trial" --tier TRIAL --expires-days 7

# List all active keys:
python manage_keys.py list

# Revoke a key:
python manage_keys.py revoke dam_live_8f9a2b7c
```

---

## 📡 REST API v1 Endpoints Summary

### 🏢 Companies & B2B Leads Feed
- `GET /api/v1/companies` – Multi-filter search (date range, PKD codes, voivodeships, cities, legal form, VAT status, pagination).
- `GET /api/v1/companies/{tax_id}` – Full company profile lookup by NIP, REGON, or KRS with addresses, industries, and bank accounts.
- `GET /api/v1/companies/{tax_id}/contacts` – List verified email, mobile phone, and web contacts.
- `GET /api/v1/companies/{tax_id}/socials` – List verified social media channels (LinkedIn, Facebook, Instagram, etc.).
- `POST /api/v1/companies/{tax_id}/enrich` – Trigger on-demand live digital footprint crawler (PRO/Enterprise).
- `GET /api/v1/companies/feed` – Incremental CDC feed using `?since=<ISO-timestamp>` cursor.
- `GET /api/v1/companies/export` – Direct CSV stream with UTF-8 BOM encoding for Microsoft Excel.
- `GET /api/v1/leads` & `GET /api/v1/leads/export` – Dedicated sales lead feed aliases.

### ⚡ Webhooks & Live Dispatch
- `POST /api/v1/webhooks` – Register customer callback URL (returns HMAC-SHA256 secret).
- `GET /api/v1/webhooks` – List registered webhooks.
- `DELETE /api/v1/webhooks/{id}` – Delete/deactivate a webhook.
- `GET /api/v1/webhooks/{id}/deliveries` – View delivery logs, HTTP status codes, and latency.
- `POST /api/v1/webhooks/{id}/test` – Trigger a live test event ping signed with `X-DamData-Signature`.

### 👤 User Account, Quotas & Lead Alerts
- `GET /api/v1/user/profile` & `PATCH /api/v1/user/profile` – Manage user preferences and company details.
- `GET /api/v1/user/export-quota` – Check remaining monthly lead export balance.
- `GET, POST /api/v1/user/alerts` – Manage saved search lead alerts (`DAILY` vs `WEEKLY` frequency).
- `POST /api/v1/user/alerts/{id}/test` – Dispatch a test alert email digest immediately.
- `POST /api/v1/user/webhook/test` – Direct browser-triggered webhook test ping.

### 💳 Subscriptions & Stripe Billing
- `POST /api/v1/billing/checkout` – Create Stripe Checkout session for subscription upgrade.
- `GET /api/v1/billing/portal` – Generate Stripe Customer Portal session link for invoice & payment method management.
- `POST /api/v1/billing/webhook` – Stripe webhook handler for subscription lifecycle events.

### 🔐 Authentication & Session Tokens
- `GET /api/v1/auth/me` – Retrieve current authenticated user profile and subscription tier.
- `POST /api/v1/auth/refresh` – Rotate refresh token and issue new 15-minute access token.
- `POST /api/v1/auth/forgot-password` – Issue single-use password reset token via email.
- `POST /api/v1/auth/reset-password` – Reset password using validated JWT token.

### 💬 AI Support & Newsletter
- `POST /api/v1/support/chat` – AI assistant (Google Gemini 2.0 Flash) for onboarding & registry intelligence with prompt injection defense.
- `POST /api/v1/support/tickets` – Create support tickets with automatic AI draft replies.
- `POST /api/v1/newsletter/subscribe` & `/unsubscribe` – Newsletter lifecycle management.

### 🩺 Health & Monitoring
- `GET /healthz` & `GET /health` – Kubernetes/Uptime probe checking PostgreSQL pool connectivity, latency, and system status.

---

## 🧪 Testing & Code Quality Protocol

Before every commit or deployment, the entire automated suite must pass with 0 errors:

```bash
# 1. Lint and Formatting Check
.venv/bin/ruff check .
.venv/bin/ruff format --check .

# 2. Static Security Analysis (SAST)
.venv/bin/bandit -r . -x ./tests,./.venv -ll

# 3. Complete Test Suite (Unit, Integration & API - 175 tests)
.venv/bin/python -m unittest discover -s tests -v
```

---

## 🛡️ Security & Idempotency Guarantee

- **100% Idempotency:** Every pipeline operation uses PostgreSQL `ON CONFLICT (country_code, tax_id) DO UPDATE` and `ON CONFLICT (company_id, code) DO NOTHING`. Re-running syncs never creates duplicate records.
- **SQL Injection Immune:** Zero dynamic SQL string concatenations. Strict usage of `psycopg.sql.SQL` and parameterized placeholders (`%(param)s`).
- **Slow Query DoS Protection:** Automated escaping of `LIKE` / `ILIKE` wildcard metacharacters (`%`, `_`, `\`) in text search filters.
- **TOCTOU Race Condition Prevention:** Row-level locking (`SELECT ... FOR UPDATE`) when validating and incrementing monthly export quotas.
- **Hybrid Distributed Rate Limiting:** Enforces quotas with <0.05ms in-memory sliding window by default, and atomic Redis Lua scripts on `ZSET` across multi-worker Uvicorn configurations, with automatic fail-safe fallback.
- **Cryptographic API Key Storage:** Only SHA-256 hashes are persisted in the database; raw secret keys are never stored or logged.
- **HMAC-SHA256 Webhook Verification:** All outgoing webhooks include `X-DamData-Signature: t=<timestamp>,v1=<hash>` headers with replay-attack-resistant timestamps.
- **Network Isolation:** PostgreSQL port 5432 and Redis port 6379 are strictly bound to `127.0.0.1` and protected by Hetzner Cloud Firewall and UFW.
- **Automated Backups:** Daily compressed SQL dumps (`.sql.gz`) with Grandfather-Father-Son retention (7 daily, 4 weekly, 6 monthly backups).

---

## 📡 Monitoring & CI/CD Observability

- **Sentry Error Tracking & Performance:** Intelligent sampling with `/health` and documentation exclusion (`traces_sampler = 0.0`) to protect Free Tier quotas.
- **Sentry Crons:** Real-time heartbeat check-ins for the 24/7 ingestion scheduler (`damdata-scheduler`).
- **Slack Deployment Notifications:** Automated zero-touch CI/CD deployment notifications to Slack channels (`#deploys-prod`, `#deploys-dev`) with distinct icons (`⚙️` Backend vs `🌐` Frontend).
- **PostgreSQL Latency Monitoring:** Continuous connection pool latency probing via `/health`.

---

## 📄 License
Proprietary software. Copyright (c) 2026 DamData. All rights reserved.
