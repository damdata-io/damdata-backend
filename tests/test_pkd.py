"""
Unit tests for GUS PKD 2007 classification dictionary and resolution logic.
"""

import unittest

from models.pkd_dict import PKD_DATA, PKD_DESCRIPTION_MAP, resolve_pkd_description


class TestPkdDictionary(unittest.TestCase):
    def test_pkd_dataset_size(self):
        """Verifies that the full official GUS PKD 2007 dataset contains all 1,753 entries."""
        self.assertEqual(len(PKD_DATA), 1753)
        self.assertEqual(len(PKD_DESCRIPTION_MAP), 1753)

    def test_resolve_user_reported_codes(self):
        """Verifies resolution of all codes reported by the user."""
        test_cases = {
            "19.20.Z": "Wytwarzanie i przetwarzanie produktów rafinacji ropy naftowej oraz produktów z paliw kopalnych",
            "06.10.Z": "Górnictwo ropy naftowej",
            "06.20.Z": "Górnictwo gazu ziemnego",
            "20.1": "Produkcja podstawowych chemikaliów, nawozów i związków azotowych, tworzyw sztucznych i kauczuku syntetycznego w formach podstawowych",
            "35.1": "Wytwarzanie, przesyłanie, dystrybucja energii elektrycznej, handel energią elektryczną",
            "35.2": "Wytwarzanie paliw gazowych oraz dystrybucja i handel paliwami gazowymi w systemie sieciowym",
            "46.8": "Pozostała sprzedaż hurtowa wyspecjalizowana",
            "47.25.Z": "Sprzedaż detaliczna napojów alkoholowych i bezalkoholowych",
            "47.30.Z": "Sprzedaż detaliczna paliw do pojazdów silnikowych",
            "52.1": "Magazynowanie i przechowywanie towarów",
        }

        for code, expected_substring in test_cases.items():
            desc = resolve_pkd_description(code)
            self.assertIn(
                expected_substring,
                desc,
                f"Code {code} expected to contain '{expected_substring}', got '{desc}'",
            )

    def test_resolve_fallback_and_edge_cases(self):
        """Verifies handling of unpadded suffixes, prefixes, and none/empty inputs."""
        self.assertEqual(resolve_pkd_description(None), "Działalność gospodarcza")
        self.assertEqual(resolve_pkd_description(""), "Działalność gospodarcza")
        self.assertEqual(resolve_pkd_description("   "), "Działalność gospodarcza")
        self.assertEqual(resolve_pkd_description("UNKNOWN_CODE_999"), "Działalność gospodarcza")

        # Strip .Z fallback
        self.assertIn("Górnictwo ropy naftowej", resolve_pkd_description("06.10"))
        # Add .Z fallback
        self.assertIn("Uprawa zbóż", resolve_pkd_description("01.11.Z"))
