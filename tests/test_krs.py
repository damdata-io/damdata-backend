"""
Unit and integration tests for KRS (National Court Register) API integration.
"""

import unittest
from datetime import date
from unittest.mock import MagicMock, patch

from clients.krs_client import KrsClient
from models.krs import (
    KRS_LEGAL_FORM_MAPPING,
    KrsRawOdpis,
    KrsRawPrzedmiotDzialalnosciItem,
)
from pipelines.krs_pipeline import KrsPipeline

SAMPLE_SP_Z_OO_JSON = {
    "rodzaj": "Aktualny",
    "naglowekA": {
        "rejestr": "RejP",
        "numerKRS": "0000001721",
        "dataRejestracjiWKRS": "01.03.2001",
        "stanZDnia": "20.08.2026",
        "stanPozycji": 1,
        "numerOstatniegoWpisu": 52,
        "dataOstatniegoWpisu": "20.08.2026",
    },
    "dane": {
        "dzial1": {
            "danePodmiotu": {
                "formaPrawna": "SPÓŁKA Z OGRANICZONĄ ODPOWIEDZIALNOŚCIĄ",
                "nazwa": "GALINDIA SPÓŁKA Z OGRANICZONĄ ODPOWIEDZIALNOŚCIĄ",
                "identyfikatory": {"nip": "7393215125", "regon": "511357011"},
            },
            "siedzibaIAdres": {
                "siedziba": {
                    "kraj": "POLSKA",
                    "wojewodztwo": "WARMIŃSKO-MAZURSKIE",
                    "powiat": "OLSZTYN",
                    "gmina": "OLSZTYN",
                    "miejscowosc": "OLSZTYN",
                },
                "adres": {
                    "ulica": "UL. TRACKA",
                    "nrDomu": "7 B",
                    "nrLokalu": "12",
                    "kodPocztowy": "10-364",
                    "miejscowosc": "OLSZTYN",
                    "poczta": "OLSZTYN",
                    "kraj": "POLSKA",
                },
            },
        },
        "dzial3": {
            "przedmiotDzialalnosci": {
                "przedmiotPrzewazajacejDzialalnosci": [
                    {
                        "opis": "DZIAŁALNOŚĆ W ZAKRESIE PROGRAMOWANIA GIER KOMPUTEROWYCH",
                        "kodDzial": "62",
                        "kodKlasa": "01",
                        "kodPodklasa": "Z",
                    }
                ],
                "przedmiotPozostalejDzialalnosci": [
                    {"opis": "DZIAŁALNOŚĆ WYDAWNICZA", "kodDzial": "58", "kodKlasa": "21", "kodPodklasa": "Z"},
                    {"opis": "DZIAŁALNOŚĆ BEZ PODKLASY", "kodDzial": "70", "kodKlasa": "22", "kodPodklasa": None},
                ],
            }
        },
        "dzial6": {},
    },
}


class TestKrsModelNormalization(unittest.TestCase):
    """Test validation and normalization of KRS models."""

    def test_parse_sample_sp_z_oo(self):
        raw_odpis = KrsRawOdpis(**SAMPLE_SP_Z_OO_JSON)
        payload = raw_odpis.to_normalized_payload(SAMPLE_SP_Z_OO_JSON)

        # Company details
        c = payload.company
        self.assertEqual(c.country_code, "PL")
        self.assertEqual(c.source, "KRS")
        self.assertEqual(c.legal_form, "LLC")
        self.assertEqual(c.tax_id, "7393215125")
        self.assertEqual(c.vat_id, "PL7393215125")
        self.assertEqual(c.reg_id, "511357011")
        self.assertEqual(c.court_id, "0000001721")
        self.assertEqual(c.name, "GALINDIA SPÓŁKA Z OGRANICZONĄ ODPOWIEDZIALNOŚCIĄ")
        self.assertEqual(c.status, "ACTIVE")
        self.assertEqual(c.registration_date, date(2001, 3, 1))
        self.assertEqual(c.raw_data.get("registry_update_date"), "2026-08-20")
        self.assertEqual(c.raw_data.get("registry_entry_number"), 52)

        # Address details
        self.assertEqual(len(payload.addresses), 1)
        addr = payload.addresses[0]
        self.assertEqual(addr.address_type, "MAIN")
        self.assertEqual(addr.street, "UL. TRACKA")
        self.assertEqual(addr.building_no, "7 B")
        self.assertEqual(addr.apartment_no, "12")
        self.assertEqual(addr.postal_code, "10-364")
        self.assertEqual(addr.city, "OLSZTYN")
        self.assertEqual(addr.county, "OLSZTYN")
        self.assertEqual(addr.voivodeship, "WARMIŃSKO-MAZURSKIE")

        # Industry PKD codes
        self.assertEqual(len(payload.industries), 3)
        self.assertEqual(payload.industries[0].code, "62.01.Z")
        self.assertTrue(payload.industries[0].is_main)
        self.assertEqual(payload.industries[1].code, "58.21.Z")
        self.assertFalse(payload.industries[1].is_main)
        self.assertEqual(payload.industries[2].code, "70.22")
        self.assertFalse(payload.industries[2].is_main)

    def test_future_registration_date_anomaly_falls_back_to_statute(self):
        """Verifies that an erroneous future registration date (e.g. 2099-09-25) in KRS falls back to statute date."""
        import copy

        sample = copy.deepcopy(SAMPLE_SP_Z_OO_JSON)
        sample["naglowekA"]["dataRejestracjiWKRS"] = "25.09.2099"
        sample["dane"]["dzial1"]["umowaStatut"] = {
            "informacjaOZawarciuZmianieUmowyStatutu": [{"zawarcieZmianaUmowyStatutu": "24.04.2024"}]
        }
        odpis = KrsRawOdpis(**sample)
        payload = odpis.to_normalized_payload(sample)
        self.assertEqual(payload.company.registration_date, date(2024, 4, 24))

    def test_parse_sample_sp_z_oo_without_raw_dict(self):
        """Verifies to_normalized_payload defaults raw_dict to model_dump() when omitted."""
        odpis = KrsRawOdpis(**SAMPLE_SP_Z_OO_JSON)
        payload = odpis.to_normalized_payload()
        self.assertEqual(payload.company.legal_form, "LLC")
        self.assertEqual(payload.company.tax_id, "7393215125")
        self.assertEqual(payload.company.court_id, "0000001721")
        self.assertEqual(len(payload.industries), 3)

    def test_pkd_code_formatting(self):
        item1 = KrsRawPrzedmiotDzialalnosciItem(kodDzial="62", kodKlasa="01", kodPodklasa="Z")
        self.assertEqual(item1.to_pkd_code(), "62.01.Z")

        item2 = KrsRawPrzedmiotDzialalnosciItem(kodDzial="62", kodKlasa="01", kodPodklasa=None)
        self.assertEqual(item2.to_pkd_code(), "62.01")

        item_empty = KrsRawPrzedmiotDzialalnosciItem(kodDzial=None, kodKlasa=None)
        self.assertIsNone(item_empty.to_pkd_code())

    def test_status_mapping(self):
        # Liquidated
        data_liq = {
            "naglowekA": {"numerKRS": "0000123456", "stanPozycji": 1},
            "dane": {
                "dzial1": {"danePodmiotu": {"formaPrawna": "SPÓŁKA Z OGRANICZONĄ ODPOWIEDZIALNOŚCIĄ", "nazwa": "TEST"}},
                "dzial6": {"likwidacja": [{"otwarcieLikwidacji": "UCHWAŁA..."}]},
            },
        }
        odpis_liq = KrsRawOdpis(**data_liq)
        p_liq = odpis_liq.to_normalized_payload(data_liq)
        self.assertEqual(p_liq.company.status, "LIQUIDATED")

        # Suspended
        data_susp = {
            "naglowekA": {"numerKRS": "0000123456", "stanPozycji": 1},
            "dane": {
                "dzial1": {"danePodmiotu": {"formaPrawna": "SPÓŁKA Z OGRANICZONĄ ODPOWIEDZIALNOŚCIĄ", "nazwa": "TEST"}},
                "dzial6": {"zawieszenieWznowienie": [{"opis": "ZAWIESZENIE"}]},
            },
        }
        odpis_susp = KrsRawOdpis(**data_susp)
        p_susp = odpis_susp.to_normalized_payload(data_susp)
        self.assertEqual(p_susp.company.status, "SUSPENDED")

        # Inactive / deleted
        data_inact = {
            "naglowekA": {"numerKRS": "0000123456", "stanPozycji": 2},
            "dane": {
                "dzial1": {"danePodmiotu": {"formaPrawna": "SPÓŁKA Z OGRANICZONĄ ODPOWIEDZIALNOŚCIĄ", "nazwa": "TEST"}}
            },
        }
        odpis_inact = KrsRawOdpis(**data_inact)
        p_inact = odpis_inact.to_normalized_payload(data_inact)
        self.assertEqual(p_inact.company.status, "INACTIVE")

    def test_legal_form_mapping(self):
        self.assertEqual(KRS_LEGAL_FORM_MAPPING["SPÓŁKA Z OGRANICZONĄ ODPOWIEDZIALNOŚCIĄ"], "LLC")
        self.assertEqual(KRS_LEGAL_FORM_MAPPING["SPÓŁKA AKCYJNA"], "JOINT_STOCK")
        self.assertEqual(KRS_LEGAL_FORM_MAPPING["PROSTA SPÓŁKA AKCYJNA"], "SIMPLE_JOINT_STOCK")
        self.assertEqual(KRS_LEGAL_FORM_MAPPING["SPÓŁKA KOMANDYTOWA"], "LIMITED_PARTNERSHIP")


class TestKrsClient(unittest.TestCase):
    """Test KRS client API calls and resilience."""

    @patch("httpx.Client.get")
    def test_get_odpis_aktualny_success(self, mock_get):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.content = b'{"odpis": {}}'
        mock_resp.json.return_value = {"odpis": SAMPLE_SP_Z_OO_JSON}
        mock_get.return_value = mock_resp

        client = KrsClient()
        odpis = client.get_odpis_aktualny("1721")

        self.assertIsNotNone(odpis)
        self.assertEqual(odpis.naglowekA.numerKRS, "0000001721")

    @patch("httpx.Client.get")
    def test_get_odpis_aktualny_404(self, mock_get):
        mock_resp = MagicMock()
        mock_resp.status_code = 404
        mock_resp.content = b""
        mock_get.return_value = mock_resp

        client = KrsClient()
        odpis = client.get_odpis_aktualny("9999999999")
        self.assertIsNone(odpis)

    @patch("httpx.Client.get")
    def test_get_bulletin_changed_krs(self, mock_get):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.content = b'["1721", "9446", "1721", "18227"]'
        mock_resp.json.return_value = ["1721", "9446", "1721", "18227"]
        mock_get.return_value = mock_resp

        client = KrsClient()
        krs_list = client.get_bulletin_changed_krs(date(2026, 8, 20))

        self.assertEqual(len(krs_list), 3)
        self.assertEqual(krs_list, ["0000001721", "0000009446", "0000018227"])

    @patch("clients.krs_client.capture_sync_item_warning")
    @patch.object(KrsClient, "get_odpis_aktualny")
    @patch.object(KrsClient, "get_bulletin_changed_krs")
    def test_get_changed_companies_captures_failure_and_invokes_callback(
        self, mock_bulletin, mock_odpis, mock_capture_warning
    ):
        """Verifies that failures in get_changed_companies log Sentry warnings, append to failed_krs, and trigger on_error."""
        mock_bulletin.return_value = ["0000001721"]
        mock_odpis.side_effect = Exception("500 KRS Gateway Timeout")

        client = KrsClient()
        callback_mock = MagicMock()

        batches = list(
            client.get_changed_companies(
                date_from=date(2026, 8, 20),
                date_to=date(2026, 8, 20),
                delay_between_requests=0,
                on_error=callback_mock,
            )
        )

        self.assertEqual(batches, [])
        self.assertEqual(len(client.failed_krs), 1)
        self.assertEqual(client.failed_krs[0][0], "0000001721")
        self.assertIn("500 KRS Gateway Timeout", client.failed_krs[0][1])

        mock_capture_warning.assert_called_once()
        self.assertEqual(mock_capture_warning.call_args[1]["source"], "KRS")
        self.assertEqual(mock_capture_warning.call_args[1]["item_id"], "0000001721")

        callback_mock.assert_called_once()
        self.assertEqual(callback_mock.call_args[0][0], "0000001721")


class TestKrsPipeline(unittest.TestCase):
    """Test KRS pipeline upsert logic."""

    def test_upsert_company_executes_queries(self):
        pipeline = KrsPipeline()
        mock_cur = MagicMock()
        # 1st fetchone: Day-0 temp check (None), 2nd fetchone: upsert returning id
        mock_cur.fetchone.side_effect = [None, ["33333333-3333-3333-3333-333333333333"]]

        raw_odpis = KrsRawOdpis(**SAMPLE_SP_Z_OO_JSON)
        payload = raw_odpis.to_normalized_payload(SAMPLE_SP_Z_OO_JSON)

        comp_id = pipeline.upsert_company(mock_cur, payload)

        self.assertEqual(comp_id, "33333333-3333-3333-3333-333333333333")
        # 1 check for temp duplicate + 1 for company + 1 for address + 3 for industries = 6 calls
        self.assertEqual(mock_cur.execute.call_count, 6)

    def test_record_failed_item_executes_query(self):
        pipeline = KrsPipeline()
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur

        pipeline.record_failed_item(mock_conn, "1721", "HTTP 502 Bad Gateway")

        self.assertEqual(mock_cur.execute.call_count, 1)
        sql_text = mock_cur.execute.call_args[0][0]
        params = mock_cur.execute.call_args[0][1]
        self.assertIn("INSERT INTO sync_failed_items", sql_text)
        self.assertEqual(params["item_id"], "0000001721")
        self.assertIn("HTTP 502", params["error_message"])
        mock_conn.commit.assert_called_once()

    def test_resolve_failed_item_executes_query(self):
        pipeline = KrsPipeline()
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur

        pipeline.resolve_failed_item(mock_conn, "1721")

        self.assertEqual(mock_cur.execute.call_count, 1)
        sql_text = mock_cur.execute.call_args[0][0]
        params = mock_cur.execute.call_args[0][1]
        self.assertIn("UPDATE sync_failed_items", sql_text)
        self.assertEqual(params["item_id"], "0000001721")
        mock_conn.commit.assert_called_once()

    @patch.object(KrsPipeline, "upsert_company")
    @patch("pipelines.krs_pipeline.dispatch_company_events_sync")
    def test_retry_failed_items_processes_and_resolves(self, mock_dispatch, mock_upsert):
        pipeline = KrsPipeline()
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        mock_cur.fetchall.return_value = [["0000001721"]]

        raw_odpis = KrsRawOdpis(**SAMPLE_SP_Z_OO_JSON)
        pipeline.client.get_company_by_krs = MagicMock(return_value=raw_odpis)
        mock_upsert.return_value = "comp-uuid-123"

        succ, fail = pipeline.retry_failed_items(mock_conn, limit=10)

        self.assertEqual(succ, 1)
        self.assertEqual(fail, 0)
        pipeline.client.get_company_by_krs.assert_called_once_with("0000001721")
        mock_upsert.assert_called_once()
        mock_dispatch.assert_called_once()


if __name__ == "__main__":
    unittest.main()
