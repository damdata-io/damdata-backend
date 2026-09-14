import os
from pathlib import Path

import psycopg
from dotenv import load_dotenv
from psycopg import sql

load_dotenv()

DB_HOST = os.getenv("DB_HOST", "localhost")
DB_PORT = int(os.getenv("DB_PORT", 5432))
DB_NAME = os.getenv("DB_NAME", "damdata")
DB_USER = os.getenv("DB_USER", "postgres")
DB_PASS = os.getenv("DB_PASS", "")

SCHEMA_PATH = Path(__file__).parent / "schema.sql"

ALL_TABLES: list[str] = [
    "user_lead_alerts",
    "company_enrichment_state",
    "company_socials",
    "company_contacts",
    "newsletter_subscribers",
    "support_tickets",
    "webhook_deliveries",
    "webhooks",
    "api_usage_logs",
    "refresh_tokens",
    "api_keys",
    "users",
    "company_vat_enrichment",
    "company_industries",
    "pkd_codes",
    "addresses",
    "companies",
    "sync_failed_items",
    "sync_logs",
]


def init_database(drop_existing: bool = False, conn_str: str | None = None):
    """Initializes the database schema from schema.sql."""
    if not conn_str:
        conn_str = f"host={DB_HOST} port={DB_PORT} dbname={DB_NAME} user={DB_USER} password={DB_PASS}"

    with open(SCHEMA_PATH, encoding="utf-8") as f:
        schema_sql = f.read()

    print(f"Connecting to database {DB_NAME} at {DB_HOST}:{DB_PORT}...")
    with psycopg.connect(conn_str) as conn, conn.cursor() as cur:
        if drop_existing:
            print(f"⚠️ Dropping all {len(ALL_TABLES)} tables...")
            drop_query = sql.SQL("DROP TABLE IF EXISTS {} CASCADE;").format(
                sql.SQL(", ").join([sql.Identifier(table_name) for table_name in ALL_TABLES])
            )
            cur.execute(drop_query)

        print("Creating normalized tables, extensions, and indexes...")
        cur.execute(schema_sql)
        conn.commit()
        print("✅ Database schema initialized successfully!")


if __name__ == "__main__":
    import sys

    drop = "--drop" in sys.argv
    init_database(drop_existing=drop)
