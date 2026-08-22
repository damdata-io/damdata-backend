"""
Unit tests for data integrity and deduplication logic.
"""

import unittest
from unittest.mock import MagicMock

from db.deduplicate import DataIntegrityManager


class TestDataIntegrityManager(unittest.TestCase):
    """Test DataIntegrityManager merge and query routines."""

    def test_merge_companies_executes_correct_statements(self):
        manager = DataIntegrityManager("host=dummy")
        mock_cur = MagicMock()

        master_id = "11111111-1111-1111-1111-111111111111"
        duplicate_id = "22222222-2222-2222-2222-222222222222"

        manager.merge_companies(mock_cur, master_id, duplicate_id)

        # 4 statements: merge addresses, merge industries, merge vat, delete duplicate company
        self.assertEqual(mock_cur.execute.call_count, 4)


if __name__ == "__main__":
    unittest.main()
