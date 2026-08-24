import os
from pathlib import Path

import psycopg
from dotenv import load_dotenv

load_dotenv()

DB_HOST = os.getenv("DB_HOST", "localhost")
DB_PORT = int(os.getenv("DB_PORT", 5432))
DB_NAME = os.getenv("DB_NAME", "damdata")
DB_USER = os.getenv("DB_USER", "postgres")
DB_PASS = os.getenv("DB_PASS", "")

SCHEMA_PATH = Path(__file__).parent / "schema.sql"


def init_database(drop_existing: bool = False, conn_str: str = None):
    """Initializes the database schema from schema.sql."""
    if not conn_str:
        conn_str = f"host={DB_HOST} port={DB_PORT} dbname={DB_NAME} user={DB_USER} password={DB_PASS}"

    with open(SCHEMA_PATH, encoding="utf-8") as f:
        schema_sql = f.read()

    print(f"Connecting to database {DB_NAME} at {DB_HOST}:{DB_PORT}...")
    with psycopg.connect(conn_str) as conn, conn.cursor() as cur:
        if drop_existing:
            print("⚠️ Dropping old tables...")
            cur.execute("""
                    DROP TABLE IF EXISTS support_tickets CASCADE;
                    DROP TABLE IF EXISTS webhook_deliveries CASCADE;
                    DROP TABLE IF EXISTS webhooks CASCADE;
                    DROP TABLE IF EXISTS api_usage_logs CASCADE;
                    DROP TABLE IF EXISTS refresh_tokens CASCADE;
                    DROP TABLE IF EXISTS api_keys CASCADE;
                    DROP TABLE IF EXISTS users CASCADE;
                    DROP TABLE IF EXISTS company_vat_enrichment CASCADE;
                    DROP TABLE IF EXISTS company_industries CASCADE;
                    DROP TABLE IF EXISTS pkd_codes CASCADE;
                    DROP TABLE IF EXISTS addresses CASCADE;
                    DROP TABLE IF EXISTS companies CASCADE;
                    DROP TABLE IF EXISTS sync_logs CASCADE;
                """)

        print("Creating normalized tables, extensions, and indexes...")
        cur.execute(schema_sql)
        conn.commit()
        print("✅ Database schema initialized successfully!")


if __name__ == "__main__":
    import sys

    drop = "--drop" in sys.argv
    init_database(drop_existing=drop)
