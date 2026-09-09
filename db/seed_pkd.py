"""
Official GUS PKD 2007 (NACE Rev. 2) Polish Classification of Activities Seeder.
Seeds all 1,753 official classifications: sections, divisions, groups, classes, and subclasses.
"""

import asyncio

from api.database import close_db_pool, get_db_context, init_db_pool
from models.pkd_dict import PKD_DATA

PKD_DICTIONARY = PKD_DATA


async def seed_pkd_dictionary():
    """Seeds all 1,753 official GUS PKD 2007 classification codes into PostgreSQL."""
    print("🌱 [PKD Seeder] Connecting to database...")
    await init_db_pool()

    async with get_db_context() as db, db.cursor() as cur:
        await cur.execute("""
            CREATE TABLE IF NOT EXISTS pkd_codes (
                code VARCHAR(50) PRIMARY KEY,
                description TEXT NOT NULL,
                section VARCHAR(10),
                section_name TEXT,
                created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
            );
            CREATE INDEX IF NOT EXISTS idx_pkd_codes_code ON pkd_codes(code);
        """)

        insert_query = """
            INSERT INTO pkd_codes (code, description, section, section_name)
            VALUES (%(code)s, %(description)s, %(section)s, %(section_name)s)
            ON CONFLICT (code) DO UPDATE SET
                description = EXCLUDED.description,
                section = EXCLUDED.section,
                section_name = EXCLUDED.section_name;
        """

        params_list = [
            {
                "code": item[0],
                "description": item[1],
                "section": item[2],
                "section_name": item[3],
            }
            for item in PKD_DICTIONARY
        ]

        await cur.executemany(insert_query, params_list)
        await db.commit()

        await cur.execute("SELECT COUNT(*) FROM pkd_codes;")
        count_row = await cur.fetchone()
        count = count_row[0] if count_row else 0
        print(f"✅ [PKD Seeder] Successfully seeded {count} standard PKD classification codes!")

    await close_db_pool()


if __name__ == "__main__":
    asyncio.run(seed_pkd_dictionary())
