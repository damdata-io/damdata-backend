"""
Unit tests for CEIDG parser and data normalization.
"""

import unittest
from datetime import date
from unittest.mock import MagicMock

from tenacity import wait_exponential

from clients.ceidg_client import CeidgClient
from models.ceidg import CeidgRawCompany

SAMPLE_CEIDG_JSON = {
    "id": "11111111-2222-3333-4444-555555555555",
    "nazwa": "JAN KOWALSKI USŁUGI IT",
    "status": "AKTYWNY",
    "wlasciciel": {"imie": "JAN", "nazwisko": "KOWALSKI", "nip": "1234567890", "regon": "123456789"},
    "adresDzialalnosci": {
        "ulica": "MARSZAŁKOWSKA",
        "budynek": "10",
        "lokal": "5",
        "miasto": "WARSZAWA",
        "kod": "00-001",
        "powiat": "M.ST. WARSZAWA",
        "wojewodztwo": "MAZOWIECKIE",
        "kraj": "PL",
    },
    "adresKorespondencyjny": {
        "ulica": "PROSTA",
        "budynek": "1",
        "miasto": "WARSZAWA",
        "kod": "00-850",
        "wojewodztwo": "MAZOWIECKIE",
    },
    "pkdGlowny": "62.01.Z",
    "pkd": ["62.01.Z", "62.02.Z", "63.11.Z"],
    "dataRozpoczecia": "2026-01-15",
    "dataWpisuDoRejestru": "2026-01-10",
}


class TestCeidgNormalization(unittest.TestCase):
    """Test CEIDG raw data validation and normalization."""

    def test_parse_ceidg_company(self):
        raw = CeidgRawCompany(**SAMPLE_CEIDG_JSON)
        payload = raw.to_normalized_payload(SAMPLE_CEIDG_JSON)

        c = payload.company
        self.assertEqual(c.country_code, "PL")
        self.assertEqual(c.source, "CEIDG")
        self.assertEqual(c.legal_form, "SOLE_PROPRIETORSHIP")
        self.assertEqual(c.tax_id, "1234567890")
        self.assertEqual(c.vat_id, "PL1234567890")
        self.assertEqual(c.reg_id, "123456789")
        self.assertEqual(c.name, "JAN KOWALSKI USŁUGI IT")
        self.assertEqual(c.short_name, "JAN KOWALSKI")
        self.assertEqual(c.status, "ACTIVE")
        self.assertEqual(c.registration_date, date(2026, 1, 10))
        self.assertEqual(c.start_date, date(2026, 1, 15))

        # Addresses
        self.assertEqual(len(payload.addresses), 2)
        main_addr = payload.addresses[0]
        self.assertEqual(main_addr.address_type, "MAIN")
        self.assertEqual(main_addr.street, "MARSZAŁKOWSKA")
        self.assertEqual(main_addr.building_no, "10")
        self.assertEqual(main_addr.apartment_no, "5")
        self.assertEqual(main_addr.city, "WARSZAWA")
        self.assertEqual(main_addr.voivodeship, "MAZOWIECKIE")

        corr_addr = payload.addresses[1]
        self.assertEqual(corr_addr.address_type, "CORRESPONDENCE")
        self.assertEqual(corr_addr.street, "PROSTA")

        # Industries
        self.assertEqual(len(payload.industries), 3)
        self.assertEqual(payload.industries[0].code, "62.01.Z")
        self.assertTrue(payload.industries[0].is_main)
        self.assertEqual(payload.industries[1].code, "62.02.Z")
        self.assertFalse(payload.industries[1].is_main)
        self.assertEqual(payload.industries[2].code, "63.11.Z")
        self.assertFalse(payload.industries[2].is_main)

    def test_company_with_old_registration_and_recent_update(self):
        """DAM-9: Verifies that a company created 5 years ago and updated 2 weeks ago retains its 5yo registration date."""
        payload_json = {
            "id": "22222222-3333-4444-5555-666666666666",
            "nazwa": "STARA FIRMA XYZ JANUSZ BIZNESU",
            "status": "AKTYWNY",
            "wlasciciel": {"imie": "JANUSZ", "nazwisko": "BIZNESU", "nip": "9876543210"},
            "dataZalozenia": "2021-03-01",
            "dataRozpoczecia": "2021-03-15",
            "dataWpisuDoRejestru": "2026-08-20",  # Administrative update 2 weeks ago
        }
        raw = CeidgRawCompany(**payload_json)
        payload = raw.to_normalized_payload(payload_json)

        c = payload.company
        # Must retain original 2021 registration date, NOT 2026 update date!
        self.assertEqual(c.registration_date, date(2021, 3, 1))
        self.assertEqual(c.start_date, date(2021, 3, 15))
        self.assertEqual(c.raw_data.get("registry_update_date"), "2026-08-20")


class TestCeidgClient(unittest.TestCase):
    """Test CeidgClient network and HTTP status handling."""

    def test_fetch_page_204_no_content(self):
        """Verifies that HTTP 204 No Content gracefully returns empty list without json decode error."""
        client = CeidgClient(token="mock-token")
        mock_http = MagicMock()
        mock_resp = MagicMock()
        mock_resp.status_code = 204
        mock_resp.content = b""
        mock_http.get.return_value = mock_resp

        result = client._fetch_page(mock_http, {"page": 1})
        self.assertEqual(result, {"firmy": []})

    def test_fetch_page_empty_body(self):
        """Verifies that empty response content returns empty list."""
        client = CeidgClient(token="mock-token")
        mock_http = MagicMock()
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.content = b""
        mock_http.get.return_value = mock_resp

        result = client._fetch_page(mock_http, {"page": 1})
        self.assertEqual(result, {"firmy": []})

    def test_get_company_detail_204(self):
        """Verifies that detail lookup on 204 returns None."""
        client = CeidgClient(token="mock-token")
        mock_http = MagicMock()
        mock_resp = MagicMock()
        mock_resp.status_code = 204
        mock_resp.content = b""
        mock_http.get.return_value = mock_resp

        result = client.get_company_detail(mock_http, "non-existent-id")
        self.assertIsNone(result)

    def test_get_company_detail_retry_on_429(self):
        """Verifies that get_company_detail retries on 429 rate limit."""
        client = CeidgClient(token="mock-token")
        mock_http = MagicMock()

        resp_429 = MagicMock()
        resp_429.status_code = 429

        resp_200 = MagicMock()
        resp_200.status_code = 200
        resp_200.content = b'{"firma": [{"id": "123", "nazwa": "TEST"}]}'
        resp_200.json.return_value = {"firma": [{"id": "123", "nazwa": "TEST"}]}

        mock_http.get.side_effect = [resp_429, resp_200]

        # Test using retry logic with fast backoff
        retry_fn = client.get_company_detail.retry_with(wait=wait_exponential(multiplier=0.01, min=0.01, max=0.05))
        result = retry_fn(client, mock_http, "123")
        self.assertEqual(result, {"id": "123", "nazwa": "TEST"})
        self.assertEqual(mock_http.get.call_count, 2)

    def test_ceidg_nip_with_dashes_normalized(self):
        """Verifies that NIP with dashes (e.g. 123-456-78-90) is stripped and vat_id is set."""
        payload_json = {
            "id": "33333333-4444-5555-6666-777777777777",
            "nazwa": "FIRMA Z MYŚLNIKAMI JAN KOWALSKI",
            "status": "AKTYWNY",
            "wlasciciel": {"imie": "JAN", "nazwisko": "KOWALSKI", "nip": "123-456-78-90", "regon": "123-456-789"},
            "dataRozpoczecia": "2026-01-15",
            "dataWpisuDoRejestru": "2026-01-10",
        }
        raw = CeidgRawCompany(**payload_json)
        payload = raw.to_normalized_payload(payload_json)

        c = payload.company
        self.assertEqual(c.tax_id, "1234567890")
        self.assertEqual(c.vat_id, "PL1234567890")


if __name__ == "__main__":
    unittest.main()
