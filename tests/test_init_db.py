"""
Unit tests for database initialization, schema integrity, and drop logic.
"""

import re
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from db.init_db import ALL_TABLES, SCHEMA_PATH, init_database


class TestInitDb(unittest.TestCase):
    """Verifies schema consistency, table lists, and drop execution."""

    def test_01_all_tables_matches_schema_sql(self):
        """Verifies ALL_TABLES contains every table defined in db/schema.sql with zero drift."""
        with open(SCHEMA_PATH, encoding="utf-8") as f:
            content = f.read()

        # Find all table names in CREATE TABLE IF NOT EXISTS <name>
        pattern = re.compile(r"CREATE\s+TABLE\s+IF\s+NOT\s+EXISTS\s+([a-zA-Z0-9_]+)", re.IGNORECASE)
        schema_tables = pattern.findall(content)

        self.assertGreaterEqual(len(schema_tables), 15)
        self.assertEqual(
            set(ALL_TABLES),
            set(schema_tables),
            f"Drift between ALL_TABLES and db/schema.sql: missing in ALL_TABLES: {set(schema_tables) - set(ALL_TABLES)}, extra: {set(ALL_TABLES) - set(schema_tables)}",
        )

    def test_02_root_schema_sql_is_removed(self):
        """Verifies obsolete root schema.sql does not exist to prevent split-brain schema divergence."""
        root_schema = Path(__file__).resolve().parent.parent / "schema.sql"
        self.assertFalse(
            root_schema.exists(),
            "Obsolete schema.sql in project root must not exist; db/schema.sql is the canonical schema.",
        )

    @patch("psycopg.connect")
    def test_03_init_database_drop_existing_executes_full_drop(self, mock_connect):
        """Verifies init_database(drop_existing=True) issues DROP TABLE IF EXISTS for all project tables."""
        mock_cursor = MagicMock()
        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__enter__.return_value = mock_cursor
        mock_connect.return_value.__enter__.return_value = mock_conn

        init_database(drop_existing=True, conn_str="mock_conn_str")

        # Must execute drop query first, then schema_sql
        self.assertGreaterEqual(mock_cursor.execute.call_count, 2)
        drop_call = mock_cursor.execute.call_args_list[0]
        drop_sql_obj = drop_call[0][0]

        # Render SQL object as string
        rendered_sql = drop_sql_obj.as_string() if hasattr(drop_sql_obj, "as_string") else str(drop_sql_obj)
        for table_name in ALL_TABLES:
            self.assertIn(table_name, rendered_sql)
        self.assertIn("CASCADE", rendered_sql)

    @patch("psycopg.connect")
    def test_04_init_database_without_drop(self, mock_connect):
        """Verifies init_database(drop_existing=False) does not drop tables."""
        mock_cursor = MagicMock()
        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__enter__.return_value = mock_cursor
        mock_connect.return_value.__enter__.return_value = mock_conn

        init_database(drop_existing=False, conn_str="mock_conn_str")

        self.assertEqual(mock_cursor.execute.call_count, 1)
        executed_sql = mock_cursor.execute.call_args_list[0][0][0]
        self.assertNotIn("DROP TABLE", executed_sql)


if __name__ == "__main__":
    unittest.main()
