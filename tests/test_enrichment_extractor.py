"""
Unit Tests for EnrichmentExtractor (Phone, Email, Social, and HTML Extraction).
"""

import unittest
from unittest.mock import AsyncMock

from clients.enrichment_client import EnrichmentExtractor


class TestEnrichmentExtractor(unittest.IsolatedAsyncioTestCase):
    """Test suite for normalization, cleaning, and extraction logic."""

    def test_01_normalize_phone_pl_mobile_and_landline(self):
        """Verifies Polish mobile vs landline classification and E.164 normalization."""
        # Mobile cases (+48)
        self.assertEqual(EnrichmentExtractor.normalize_phone("601234567", "PL"), ("+48601234567", "MOBILE"))
        self.assertEqual(EnrichmentExtractor.normalize_phone("+48 501 234 567", "PL"), ("+48501234567", "MOBILE"))
        self.assertEqual(EnrichmentExtractor.normalize_phone("0048 791-234-567", "PL"), ("+48791234567", "MOBILE"))
        self.assertEqual(EnrichmentExtractor.normalize_phone("(+48) 888 123 456", "PL"), ("+48888123456", "MOBILE"))

        # Landline cases (Warszawa 22, Kraków 12, Katowice 32, Poznań 61)
        self.assertEqual(EnrichmentExtractor.normalize_phone("22 123 45 67", "PL"), ("+48221234567", "PHONE"))
        self.assertEqual(EnrichmentExtractor.normalize_phone("+48 (12) 345-67-89", "PL"), ("+48123456789", "PHONE"))
        self.assertEqual(EnrichmentExtractor.normalize_phone("32 987 65 43", "PL"), ("+48329876543", "PHONE"))

        # Invalid or empty
        self.assertIsNone(EnrichmentExtractor.normalize_phone("", "PL"))
        self.assertIsNone(EnrichmentExtractor.normalize_phone("123", "PL"))
        self.assertIsNone(EnrichmentExtractor.normalize_phone("abcdef", "PL"))

    def test_02_normalize_phone_czechia_and_slovakia(self):
        """Verifies Czech (+420) and Slovak (+421) phone normalization."""
        # Czechia
        self.assertEqual(EnrichmentExtractor.normalize_phone("601 234 567", "CZ"), ("+420601234567", "MOBILE"))
        self.assertEqual(EnrichmentExtractor.normalize_phone("+420 221 123 456", "CZ"), ("+420221123456", "PHONE"))

        # Slovakia
        self.assertEqual(EnrichmentExtractor.normalize_phone("0901 234 567", "SK"), ("+421901234567", "MOBILE"))
        self.assertEqual(EnrichmentExtractor.normalize_phone("+421 2 1234 5678", "SK"), ("+421212345678", "PHONE"))

    def test_03_clean_and_classify_email(self):
        """Verifies email cleaning, obfuscation parsing, and custom domain classification."""
        # Custom company domain (@novatech.pl)
        res1 = EnrichmentExtractor.clean_and_classify_email("biuro@novatech.pl")
        self.assertIsNotNone(res1)
        self.assertEqual(res1, ("biuro@novatech.pl", True))

        # Obfuscated emails ([at], (at), [dot])
        res2 = EnrichmentExtractor.clean_and_classify_email("kontakt[at]firma.com.pl")
        self.assertEqual(res2, ("kontakt@firma.com.pl", True))

        # Consumer / Free mailboxes (@gmail.com, @wp.pl, @onet.pl, @seznam.cz)
        res_gmail = EnrichmentExtractor.clean_and_classify_email("jan.kowalski@gmail.com")
        self.assertEqual(res_gmail, ("jan.kowalski@gmail.com", False))

        res_wp = EnrichmentExtractor.clean_and_classify_email("autoserwis.nowak@wp.pl")
        self.assertEqual(res_wp, ("autoserwis.nowak@wp.pl", False))

        res_seznam = EnrichmentExtractor.clean_and_classify_email("petr.novak@seznam.cz")
        self.assertEqual(res_seznam, ("petr.novak@seznam.cz", False))

        # Junk / Assets / Placeholders filtering
        self.assertIsNone(EnrichmentExtractor.clean_and_classify_email("image@2x.png"))
        self.assertIsNone(EnrichmentExtractor.clean_and_classify_email("test@example.com"))
        self.assertIsNone(EnrichmentExtractor.clean_and_classify_email("user@domain"))
        self.assertIsNone(EnrichmentExtractor.clean_and_classify_email("not-an-email"))
        self.assertIsNone(EnrichmentExtractor.clean_and_classify_email(""))

    def test_04_extract_social_links(self):
        """Verifies social profile extraction from HTML content."""
        sample_html = """
        <html>
            <body>
                <a href="https://www.linkedin.com/company/novatech-solutions">LinkedIn Company</a>
                <a href="https://facebook.com/novatech.polska">Facebook Page</a>
                <a href="https://instagram.com/novatech_tech">Instagram</a>
                <a href="https://twitter.com/novatech_hq">Twitter/X</a>
                <a href="https://github.com/novatech-io">GitHub Organization</a>
                <!-- Ignored sharers -->
                <a href="https://facebook.com/sharer/sharer.php?u=...">Share on FB</a>
            </body>
        </html>
        """
        socials = EnrichmentExtractor.extract_social_links(sample_html)
        platforms = {s[0]: s[1] for s in socials}

        self.assertIn("LINKEDIN", platforms)
        self.assertEqual(platforms["LINKEDIN"], "https://www.linkedin.com/company/novatech-solutions")
        self.assertIn("FACEBOOK", platforms)
        self.assertEqual(platforms["FACEBOOK"], "https://facebook.com/novatech.polska")
        self.assertIn("INSTAGRAM", platforms)
        self.assertIn("TWITTER", platforms)
        self.assertIn("GITHUB", platforms)
        self.assertNotIn("https://facebook.com/sharer", [s[1] for s in socials])

    async def test_05_crawl_website_for_contacts_mocked(self):
        """Verifies asynchronous website crawl and contact aggregation."""
        mock_html = """
        <html>
            <head><title>NovaTech Sp. z o.o.</title></head>
            <body>
                <h1>Kontakt do biura</h1>
                <p>Napisz do nas: <a href="mailto:biuro@novatech.pl">biuro@novatech.pl</a></p>
                <p>Rekrutacja: praca@novatech.pl</p>
                <p>Zadzwoń: +48 22 500 12 34 lub komórka +48 601 234 567</p>
                <a href="https://linkedin.com/company/novatech">LinkedIn</a>
            </body>
        </html>
        """

        mock_client = AsyncMock()
        mock_resp = AsyncMock()
        mock_resp.status_code = 200
        mock_resp.text = mock_html
        mock_client.get.return_value = mock_resp

        result = await EnrichmentExtractor.crawl_website_for_contacts(
            base_url="https://novatech.pl",
            country_code="PL",
            client=mock_client,
        )

        self.assertEqual(result["domain"], "novatech.pl")
        email_values = [e["value"] for e in result["emails"]]
        self.assertIn("biuro@novatech.pl", email_values)
        self.assertIn("praca@novatech.pl", email_values)

        phone_values = [p["value"] for p in result["phones"]]
        self.assertIn("+48225001234", phone_values)
        self.assertIn("+48601234567", phone_values)

        social_plats = [s["platform"] for s in result["socials"]]
        self.assertIn("LINKEDIN", social_plats)


if __name__ == "__main__":
    unittest.main()
