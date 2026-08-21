import os
import psycopg
from dotenv import load_dotenv

load_dotenv()

DB_HOST = os.getenv("DB_HOST", "localhost")
DB_PORT = int(os.getenv("DB_PORT", 5432))
DB_NAME = os.getenv("DB_NAME", "damdata")
DB_USER = os.getenv("DB_USER", "postgres")
DB_PASS = os.getenv("DB_PASS", "")

def init_database(drop_existing: bool = False):
    """Initializes the database schema from schema.sql."""
    conn_str = f"host={DB_HOST} port={DB_PORT} dbname={DB_NAME} user={DB_USER} password={DB_PASS}"
    
    with open("schema.sql", "r", encoding="utf-8") as f:
        schema_sql = f.read()

    print(f"Connecting to database {DB_NAME} at {DB_HOST}:{DB_PORT}...")
    with psycopg.connect(conn_str) as conn:
        with conn.cursor() as cur:
            if drop_existing:
                print("⚠️ Dropping old tables...")
                cur.execute("""
                    DROP TABLE IF EXISTS company_vat_enrichment CASCADE;
                    DROP TABLE IF EXISTS company_industries CASCADE;
                    DROP TABLE IF EXISTS pkd_codes CASCADE;
                    DROP TABLE IF EXISTS addresses CASCADE;
                    DROP TABLE IF EXISTS companies CASCADE;
                    DROP TABLE IF EXISTS sync_logs CASCADE;
                """)
            
            print("Creating normalized tables and indexes...")
            cur.execute(schema_sql)
            conn.commit()
            print("✅ Database schema initialized successfully!")

if __name__ == "__main__":
    import sys
    # Optional flag --drop to clear old schema
    drop = "--drop" in sys.argv
    init_database(drop_existing=drop)
