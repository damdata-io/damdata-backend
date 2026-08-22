# 🚀 DamData – CEE Company Intelligence & B2B Lead Platform

[![CI - Lint, Security & Tests](https://github.com/koloseki/damdata/actions/workflows/ci.yml/badge.svg)](https://github.com/koloseki/damdata/actions/workflows/ci.yml)
[![CD - Deploy to Production](https://github.com/koloseki/damdata/actions/workflows/deploy.yml/badge.svg)](https://github.com/koloseki/damdata/actions/workflows/deploy.yml)
[![Python Version](https://img.shields.io/badge/python-3.12%2B-blue.svg)](https://www.python.org/downloads/)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-18--alpine-336791.svg)](https://www.postgresql.org/)
[![Code Style: Ruff](https://img.shields.io/badge/code%20style-ruff-000000.svg)](https://github.com/astral-sh/ruff)
[![Security: Bandit](https://img.shields.io/badge/security-bandit-yellow.svg)](https://github.com/PyCQA/bandit)

**DamData** is an automated, enterprise-grade data ingestion, verification, and enrichment engine for Central and Eastern European (CEE) business registers (**Poland, Czechia, Slovakia, Romania, Hungary, and Croatia**). 

Built specifically for **B2B SaaS lead generation** (POS terminal distributors, accounting firms, leasing, and banking), it captures newly registered entities, extracts contact/industry/legal data, verifies VAT White List statuses, and deduplicates records across public registers.

---

## 🏗️ Architecture & Tech Stack

```text
damdata/
├── clients/                 # HTTP API clients (CEIDG v3, KRS Hourly Bulletin, MF White List, Sentry)
├── pipelines/               # ETL pipelines with idempotent PostgreSQL upsert routines
├── models/                  # Pydantic schemas (raw register payloads & universal domain models)
├── db/                      # Database schema, init scripts, indexes, and deduplication engine
├── tests/                   # Automated unit, integration, and idempotency test suite
├── .github/workflows/       # CI/CD workflows (Ruff, Bandit, PostgreSQL E2E tests, SSH Auto-Deploy)
├── docker-compose.yml       # Production stack: PostgreSQL 18, Daily Backups, Background Scheduler
├── scheduler.py             # Resilient 24/7 background scheduler with Sentry Crons monitoring
├── fetch_ceidg.py           # CLI entrypoint for CEIDG sole proprietorship sync
├── fetch_krs.py             # CLI entrypoint for KRS companies (Sp. z o.o., S.A., etc.)
└── enrich_vat.py            # CLI entrypoint for Ministry of Finance VAT White List verification
```

- **Backend:** Python 3.12+, `httpx`, `pydantic v2`, `psycopg 3`, `tenacity`
- **Database:** PostgreSQL 18 on Hetzner persistent block volume (`/mnt/HC_Volume_.../pgdata`)
- **Search & Indexing:** PostgreSQL `pg_trgm` (trigram fuzzy search) & Composite SaaS Lead indexes
- **Monitoring:** Sentry (Error Tracking, Performance Tracing, Application Metrics, Sentry Crons Heartbeats)
- **Security & Quality:** `ruff` (linter & formatter), `bandit` (SAST security analysis), UFW Firewall, Fail2ban
- **CI/CD:** Zero-touch deployment via GitHub Actions over SSH with post-deployment healthcheck smoke tests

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
# Edit .env and supply your CEIDG API token, DB credentials, etc.
```

### 3. Start Local Database & Services via Docker
```bash
docker compose up -d postgres
```

### 4. Run Automated Test Suite
```bash
python -m unittest discover -s tests -v
```

---

## 🖥️ Command Line Interface (CLI) Usage

### 🏢 Fetch CEIDG (Sole Proprietorships)
```bash
# Fetch last 2 days of registrations
python fetch_ceidg.py --days 2

# Fetch specific number of API pages
python fetch_ceidg.py --pages 5 --page-size 25

# Run full historical sync
python fetch_ceidg.py --full
```

### 🏛️ Fetch KRS (Commercial Companies - Sp. z o.o., S.A.)
```bash
# Fetch a single company by KRS number
python fetch_krs.py 0000001721

# Fetch changes from hourly bulletin for past 2 days
python fetch_krs.py --days 2

# Fetch for a specific date
python fetch_krs.py --date 2026-08-20 --limit 100
```

### 💳 Verify VAT Status on Ministry of Finance White List
```bash
# Verify a single NIP directly
python enrich_vat.py --nip 7393215125

# Run batch verification on unverified/stale companies in database
python enrich_vat.py --limit 100 --batch-size 30 --days-stale 30
```

### 🔍 Run Deduplication & Integrity Audit
```bash
# Scan database for duplicate clusters (KRS, REGON, fallback IDs)
python -m db.deduplicate --scan

# Automatically resolve and merge temporary duplicate clusters
python -m db.deduplicate --fix
```

---

## 🚀 Production Deployment (Hetzner VPS)

Deployment is **100% automated** via GitHub Actions upon push to `main` branch.

To run or inspect manually on the server:
```bash
# Start all background containers (PostgreSQL, Backups, 24/7 Scheduler)
docker compose up -d --build

# Check status of running containers
docker compose ps

# View live scheduler logs
docker compose logs -f scheduler

# Run on-demand CLI tasks inside containerized environment
docker compose run --rm krs-sync
docker compose run --rm ceidg-sync
docker compose run --rm vat-enrich
```

---

## 🛡️ Security & Idempotency Guarantee

- **100% Idempotency:** Every pipeline operation uses PostgreSQL `ON CONFLICT (country_code, tax_id) DO UPDATE` and `ON CONFLICT (company_id, code) DO NOTHING`. Re-running syncs never creates duplicate records.
- **Network Isolation:** PostgreSQL port 5432 is strictly bound to `127.0.0.1` and protected by Hetzner Cloud Firewall and UFW.
- **Automated Backups:** Daily compressed SQL dumps (`.sql.gz`) with Grandfather-Father-Son retention (7 daily, 4 weekly, 6 monthly backups).

---

## 📄 License
Proprietary software. All rights reserved.
