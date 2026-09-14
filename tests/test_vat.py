"""
Unit tests for Ministry of Finance (MF) White List VAT models and client logic.
"""

import unittest
from datetime import date
from unittest.mock import MagicMock, patch

from clients.vat_client import MfRateLimitException, VatWhitelistClient
from models.vat import MfVatSubjectRaw

SAMPLE_MF_VAT_SUBJECT = {
    "name": "TESTOWA SPÓŁKA Z O.O.",
    "nip": "7393215125",
    "statusVat": "Czynny",
    "regon": "511357011",
    "krs": "0000001721",
    "residenceAddress": "UL. TRACKA 7B, 10-364 OLSZTYN",
    "workingAddress": "UL. TRACKA 7B, 10-364 OLSZTYN",
    "accountNumbers": ["27114011110000206349001001", "12102000000000123456789012"],
    "hasVirtualAccounts": False,
    "registrationLegalDate": "2001-03-01",
    "registrationDenialDate": None,
    "restorationDate": None,
    "removalDate": None,
}


class TestVatModelNormalization(unittest.TestCase):
    """Test MF White List VAT raw data parsing and normalization."""

    def test_parse_active_vat_subject(self):
        raw = MfVatSubjectRaw(**SAMPLE_MF_VAT_SUBJECT)
        company_id = "11111111-2222-3333-4444-555555555555"
        norm = raw.to_normalized_vat(company_id=company_id, request_id="REQ-12345")

        self.assertEqual(norm.company_id, company_id)
        self.assertEqual(norm.nip, "7393215125")
        self.assertEqual(norm.vat_status, "ACTIVE")
        self.assertTrue(norm.is_vat_active)
        self.assertEqual(len(norm.bank_accounts), 2)
        self.assertEqual(norm.bank_accounts[0], "27114011110000206349001001")
        self.assertFalse(norm.has_virtual_accounts)
        self.assertEqual(norm.registration_legal_date, date(2001, 3, 1))
        self.assertEqual(norm.request_id, "REQ-12345")

    def test_parse_exempt_vat_subject(self):
        data = {**SAMPLE_MF_VAT_SUBJECT, "statusVat": "Zwolniony"}
        raw = MfVatSubjectRaw(**data)
        norm = raw.to_normalized_vat(company_id="1111", request_id="REQ-1")

        self.assertEqual(norm.vat_status, "EXEMPT")
        self.assertFalse(norm.is_vat_active)

    def test_parse_not_registered_vat_subject(self):
        data = {**SAMPLE_MF_VAT_SUBJECT, "statusVat": "Niezarejestrowany"}
        raw = MfVatSubjectRaw(**data)
        norm = raw.to_normalized_vat(company_id="1111", request_id="REQ-2")

        self.assertEqual(norm.vat_status, "NOT_REGISTERED")
        self.assertFalse(norm.is_vat_active)


class TestVatWhitelistClient(unittest.TestCase):
    """Test MF White List HTTP client."""

    @patch("httpx.Client.get")
    def test_check_nips_batch_success(self, mock_get):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "result": {
                "requestId": "REQ-TEST-999",
                "subjects": [SAMPLE_MF_VAT_SUBJECT],
            }
        }
        mock_get.return_value = mock_resp

        client = VatWhitelistClient()
        nip_map, req_id = client.check_nips_batch(["7393215125", "1234567890"])

        self.assertEqual(req_id, "REQ-TEST-999")
        self.assertIn("7393215125", nip_map)
        self.assertEqual(nip_map["7393215125"].statusVat, "Czynny")

    @patch("httpx.Client.get")
    def test_check_nips_batch_rate_limit(self, mock_get):
        mock_resp = MagicMock()
        mock_resp.status_code = 429
        mock_get.return_value = mock_resp

        client = VatWhitelistClient()
        # Disable retry sleep during tests for instant execution
        client.check_nips_batch.retry.wait = lambda *args, **kwargs: 0

        with self.assertRaises(MfRateLimitException):
            client.check_nips_batch(["7393215125"])


class TestVatEnricher(unittest.TestCase):
    """Test VAT enrichment pipeline and error isolation."""

    @patch("pipelines.vat_enricher.capture_sync_item_warning")
    @patch("psycopg.connect")
    def test_run_enrichment_isolates_per_record_errors(self, mock_connect, mock_capture_warning):
        """Verifies that a database failure on one record is isolated via savepoints and does not fail the batch."""
        from pipelines.vat_enricher import VatEnricher

        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        mock_connect.return_value.__enter__.return_value = mock_conn

        enricher = VatEnricher()
        enricher.get_companies_to_verify = MagicMock(return_value=[("comp-1", "7393215125"), ("comp-2", "9999999999")])
        enricher.client.check_nips_batch = MagicMock(
            return_value=(
                {"7393215125": MfVatSubjectRaw(**SAMPLE_MF_VAT_SUBJECT)},
                "REQ-100",
            )
        )

        # comp-1 raises database error, comp-2 succeeds
        def fake_upsert(cur, norm_vat):
            if norm_vat.company_id == "comp-1":
                raise Exception("DataError: value too long for type character varying(50)")

        enricher.upsert_vat_enrichment = MagicMock(side_effect=fake_upsert)

        enricher.run_enrichment(delay_between_batches=0)

        # Both records were attempted
        self.assertEqual(enricher.upsert_vat_enrichment.call_count, 2)
        # Warning captured for failed record
        mock_capture_warning.assert_called_once_with(
            source="MF_VAT", item_id="7393215125", error=mock_capture_warning.call_args[1]["error"]
        )
        # Main transaction was still committed for remaining successful records
        mock_conn.commit.assert_called_once()


if __name__ == "__main__":
    unittest.main()
