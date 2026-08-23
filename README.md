# 🚀 DamData – CEE Company Intelligence & B2B Lead Platform

[![CI - Lint, Security & Tests](https://github.com/koloseki/damdata/actions/workflows/ci.yml/badge.svg)](https://github.com/koloseki/damdata/actions/workflows/ci.yml)
[![CD - Deploy to Production](https://github.com/koloseki/damdata/actions/workflows/deploy.yml/badge.svg)](https://github.com/koloseki/damdata/actions/workflows/deploy.yml)
[![Python Version](https://img.shields.io/badge/python-3.14%2B-blue.svg)](https://www.python.org/downloads/)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-18--alpine-336791.svg)](https://www.postgresql.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115%2B-009688.svg)](https://fastapi.tiangolo.com/)
[![Code Style: Ruff](https://img.shields.io/badge/code%20style-ruff-000000.svg)](https://github.com/astral-sh/ruff)
[![Security: Bandit](https://img.shields.io/badge/security-bandit-yellow.svg)](https://github.com/PyCQA/bandit)

**DamData** is an automated, enterprise-grade data ingestion, verification, and enrichment engine for Central and Eastern European (CEE) business registers (**Poland, Czechia, Slovakia, Romania, Hungary, and Croatia**). 

Built specifically for **B2B SaaS lead generation** (POS terminal distributors, accounting firms, leasing, and banking), it captures newly registered entities, extracts contact/industry/legal data, verifies VAT White List statuses, deduplicates records, and exposes high-performance REST APIs & real-time Webhooks.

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
│   ├── limiter.py           # In-Memory sliding-window rate limiter (<0.05ms)
│   ├── schemas/             # Pydantic Request/Response DTO models
│   │   ├── auth.py          # ApiKey schemas, PlanTier definitions & quotas
│   │   ├── company.py       # Company & Lead search/filter models
│   │   ├── webhook.py       # Webhook subscription & delivery models
│   │   └── health.py        # System health & liveness probe schemas
│   ├── services/            # Business logic & SQL query builders (psycopg.sql)
│   │   ├── company_service.py # Search, filtering, CDC feed, CSV streaming
│   │   └── webhook_service.py # HMAC-SHA256 signer & async dispatcher
│   └── routes/v1/           # API v1 Versioned Endpoints
│       ├── companies.py     # GET /companies, /companies/feed, /companies/{id}, /export
│       ├── leads.py         # GET /leads, /leads/feed, /leads/export (Sales Feed)
│       ├── webhooks.py      # POST, GET, DELETE /webhooks, /deliveries, /test
│       └── auth.py          # GET /auth/me (API key inspection)
│
├── clients/                 # HTTP API clients (CEIDG v3, KRS Hourly Bulletin, MF White List, Sentry)
├── pipelines/               # ETL pipelines with idempotent PostgreSQL upsert routines
├── models/                  # Pydantic schemas (raw register payloads & universal domain models)
├── db/                      # Database schema, init scripts, indexes, and deduplication engine
├── tests/                   # Automated unit, integration, and API test suite (42+ tests)
├── .github/workflows/       # CI/CD workflows (Ruff, Bandit, PostgreSQL E2E tests, SSH Auto-Deploy)
├── docker-compose.yml       # Production stack: PostgreSQL 18, FastAPI, Daily Backups, Scheduler
├── scheduler.py             # Resilient 24/7 background scheduler with Sentry Crons monitoring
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
# Supply your DB credentials, CEIDG token, and Sentry DSN in .env
```

### 3. Start Database & FastAPI Locally
```bash
# Start PostgreSQL container
docker compose up -d postgres

# Initialize database schema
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
| Plan Tier | API Access | Rate Limit | Target Market |
| :--- | :---: | :--- | :--- |
| **`TRIAL`** | ✅ | **10 req/min** (max 50 leads) | 7-day evaluation trial |
| **`BASIC`** | ❌ *(403)* | — | Web portal only (no API access) |
| **`PRO`** | ✅ | **120 req/min** (10k leads/mo) | POS distributors & sales teams |
| **`ENTERPRISE`** | ✅ | **600 req/min** (Unlimited) | Banks, large CRMs, call centers |
| **`PARTNER`** | ✅ | **1200 req/min** (Custom) | Regional CEE data feed partners |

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
- `GET /api/v1/companies/feed` – Incremental CDC feed using `?since=<ISO-timestamp>` cursor.
- `GET /api/v1/companies/export` – Direct CSV stream with UTF-8 BOM encoding for Microsoft Excel.
- `GET /api/v1/leads` & `GET /api/v1/leads/export` – Dedicated sales lead feed aliases.

### ⚡ Webhooks & Live Dispatch
- `POST /api/v1/webhooks` – Register customer callback URL (returns HMAC-SHA256 secret).
- `GET /api/v1/webhooks` – List registered webhooks.
- `DELETE /api/v1/webhooks/{id}` – Delete/deactivate a webhook.
- `GET /api/v1/webhooks/{id}/deliveries` – View delivery logs, HTTP status codes, and latency.
- `POST /api/v1/webhooks/{id}/test` – Trigger a live test event ping.

### 🩺 Health & Monitoring
- `GET /healthz` & `GET /health` – Kubernetes/Uptime probe checking PostgreSQL connectivity and ping latency.

---

## 🧪 Testing & Code Quality Protocol

Before every commit or deployment, the entire automated suite is executed:

```bash
# 1. Lint and Formatting Check
.venv/bin/ruff check .
.venv/bin/ruff format --check .

# 2. Static Security Analysis (SAST)
.venv/bin/bandit -r . -x ./tests,./.venv -ll

# 3. Complete Test Suite (Unit, Integration & API)
.venv/bin/python -m unittest discover -s tests -v
```

---

## 🚀 Production Deployment (Hetzner VPS)

Deployment is **100% automated** via GitHub Actions upon pushing to the `main` branch.

Manual inspection commands on server:
```bash
# Check running containers
docker compose ps

# View live FastAPI and Scheduler logs
docker compose logs -f api
docker compose logs -f scheduler
```

---

## 🛡️ Security & Idempotency Guarantee

- **100% Idempotency:** Every pipeline operation uses PostgreSQL `ON CONFLICT (country_code, tax_id) DO UPDATE` and `ON CONFLICT (company_id, code) DO NOTHING`. Re-running syncs never creates duplicate records.
- **SQL Injection Immune:** Zero dynamic SQL string concatenations. Strict usage of `psycopg.sql.SQL` and parameterized placeholders (`%(param)s`).
- **Cryptographic API Key Storage:** Only SHA-256 hashes are persisted in the database; raw secret keys are never stored or logged.
- **HMAC-SHA256 Webhook Verification:** All outgoing webhooks include `X-DamData-Signature` headers with replay-attack-resistant timestamps.
- **Network Isolation:** PostgreSQL port 5432 is strictly bound to `127.0.0.1` and protected by Hetzner Cloud Firewall and UFW.
- **Automated Backups:** Daily compressed SQL dumps (`.sql.gz`) with Grandfather-Father-Son retention (7 daily, 4 weekly, 6 monthly backups).

---

## 📄 License
Proprietary software. All rights reserved.
