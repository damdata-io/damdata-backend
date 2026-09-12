"""
Unit Tests for EnrichmentExtractor (Phone, Email, Social, and HTML Extraction).
"""

import unittest
from unittest.mock import AsyncMock

from clients.enrichment_client import (
    EnrichmentExtractor,
    is_aggregator_or_directory_domain,
)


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

        # Junk / Assets / Placeholders / Package versions filtering
        self.assertIsNone(EnrichmentExtractor.clean_and_classify_email("image@2x.png"))
        self.assertIsNone(EnrichmentExtractor.clean_and_classify_email("test@example.com"))
        self.assertIsNone(EnrichmentExtractor.clean_and_classify_email("user@domain"))
        self.assertIsNone(EnrichmentExtractor.clean_and_classify_email("not-an-email"))
        self.assertIsNone(EnrichmentExtractor.clean_and_classify_email(""))
        self.assertIsNone(EnrichmentExtractor.clean_and_classify_email("cookieconsent@v2.8.8"))
        self.assertIsNone(EnrichmentExtractor.clean_and_classify_email("bootstrap@5.1.3"))
        self.assertIsNone(EnrichmentExtractor.clean_and_classify_email("package@1.0.0"))

    def test_04_extract_social_links(self):
        """Verifies social profile extraction from HTML content."""
        sample_html = """
        <html>
            <body>
                <a href="https://www.linkedin.com/company/novatech-solutions">LinkedIn Company</a>
                <a href="https://pl.linkedin.com/company/9bits-sp.-z-o.o.">Regional LinkedIn with dots</a>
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
        self.assertIn("FACEBOOK", platforms)
        self.assertEqual(platforms["FACEBOOK"], "https://facebook.com/novatech.polska")
        self.assertIn("INSTAGRAM", platforms)
        self.assertIn("TWITTER", platforms)
        self.assertIn("GITHUB", platforms)
        self.assertNotIn("https://facebook.com/sharer", [s[1] for s in socials])

        # Verify localized regional LinkedIn with dots in handle is supported
        linkedin_urls = [s[1] for s in socials if s[0] == "LINKEDIN"]
        self.assertIn("https://pl.linkedin.com/company/9bits-sp.-z-o.o.", linkedin_urls)
        linkedin_handles = [s[2] for s in socials if s[0] == "LINKEDIN"]
        self.assertIn("9bits-sp.-z-o.o.", linkedin_handles)

    async def test_05_crawl_website_for_contacts_mocked(self):
        """Verifies asynchronous website crawl and contact aggregation."""
        mock_html = """
        <html>
            <head>
                <title>NovaTech Sp. z o.o.</title>
                <link rel="stylesheet" href="https://cdn.jsdelivr.net/gh/orestbida/cookieconsent@v2.8.8/dist/cookieconsent.css">
            </head>
            <body>
                <h1>Kontakt do biura</h1>
                <p>Napisz do nas: <a href="mailto:biuro@novatech.pl">biuro@novatech.pl</a></p>
                <p>Rekrutacja: praca@novatech.pl</p>
                <p>Zadzwoń: +48 22 500 12 34 lub komórka +48 601 234 567</p>
                <p>REGON: 141733294</p>
                <a href="https://pl.linkedin.com/company/9bits-sp.-z-o.o.">LinkedIn</a>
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
        self.assertNotIn("cookieconsent@v2.8.8", email_values)

        phone_values = [p["value"] for p in result["phones"]]
        self.assertIn("+48225001234", phone_values)
        self.assertIn("+48601234567", phone_values)
        # Verify REGON was not captured as phone
        self.assertNotIn("+48141733294", phone_values)
        self.assertNotIn("141733294", phone_values)

        social_plats = [s["platform"] for s in result["socials"]]
        self.assertIn("LINKEDIN", social_plats)
        social_urls = [s["profile_url"] for s in result["socials"]]
        self.assertIn("https://pl.linkedin.com/company/9bits-sp.-z-o.o.", social_urls)

    def test_06_brand_cleaning_and_domain_candidates(self):
        """Verifies company legal suffix stripping and domain candidate generation."""
        comp1 = "PET PROJECT SPÓŁKA Z OGRANICZONĄ ODPOWIEDZIALNOŚCIĄ"
        brand1 = EnrichmentExtractor.clean_company_brand(comp1)
        self.assertEqual(brand1, "PET PROJECT")

        candidates = EnrichmentExtractor.generate_domain_candidates(comp1, "PL")
        self.assertIn("https://petproject.pl", candidates)
        self.assertIn("https://pet-project.pl", candidates)

        comp2 = "NOVATECH SP. Z O.O."
        self.assertEqual(EnrichmentExtractor.clean_company_brand(comp2), "NOVATECH")

    def test_07_decode_cloudflare_email_and_html_entities(self):
        """Verifies decoding Cloudflare email protection hex strings."""
        # cfemail for 'test@domain.com'
        # XOR key 0x5a: 't'(0x74^0x5a=0x2e), 'e'(0x65^0x5a=0x3f), 's'(0x73^0x5a=0x29), 't'(0x74^0x5a=0x2e), '@'(0x40^0x5a=0x1a), 'd'(0x64^0x5a=0x3e), 'o'(0x6f^0x5a=0x35), 'm'(0x6d^0x5a=0x37), 'a'(0x61^0x5a=0x3b), 'i'(0x69^0x5a=0x33), 'n'(0x6e^0x5a=0x34), '.'(0x2e^0x5a=0x74), 'c'(0x63^0x5a=0x39), 'o'(0x6f^0x5a=0x35), 'm'(0x6d^0x5a=0x37)
        cf_hex = "5a2e3f292e1a3e35373b333474393537"
        decoded = EnrichmentExtractor.decode_cloudflare_email(cf_hex)
        self.assertEqual(decoded, "test@domain.com")

    async def test_08_discover_website_for_company(self):
        """Verifies automatic domain candidate probing."""
        mock_client = AsyncMock()
        mock_resp = AsyncMock()
        mock_resp.status_code = 200
        mock_resp.url = "https://petproject.pl"
        mock_resp.text = "Witamy na oficjalnej stronie firmy Pet Project"
        mock_client.get.return_value = mock_resp

        discovered = await EnrichmentExtractor.discover_website_for_company(
            "PET PROJECT SPÓŁKA Z OGRANICZONĄ ODPOWIEDZIALNOŚCIĄ",
            client=mock_client,
        )
        self.assertEqual(discovered, "https://petproject.pl")

    def test_09_is_aggregator_or_directory_domain(self):
        """Verifies that SEO catalogs, registries, and aggregator portals are correctly flagged."""
        self.assertTrue(is_aggregator_or_directory_domain("https://warsaw.cataloxy.pl/firms/pretius.com.htm"))
        self.assertTrue(is_aggregator_or_directory_domain("cataloxy.pl"))
        self.assertTrue(is_aggregator_or_directory_domain("krakow.cataloxy.pl"))
        self.assertTrue(is_aggregator_or_directory_domain("https://krs-online.com.pl/firma-123"))
        self.assertTrue(is_aggregator_or_directory_domain("https://panoramafirm.pl/mazowieckie,warszawa"))
        self.assertTrue(is_aggregator_or_directory_domain("https://pkt.pl/firma/pretius"))
        self.assertTrue(is_aggregator_or_directory_domain("gowork.pl"))
        self.assertTrue(is_aggregator_or_directory_domain("rejestr.io"))
        self.assertTrue(is_aggregator_or_directory_domain("https://aleo.com/pl/firma/novatech"))
        self.assertTrue(is_aggregator_or_directory_domain("https://ekrs.ms.gov.pl"))

        # Real private company domains must NOT be flagged
        self.assertFalse(is_aggregator_or_directory_domain("https://pretius.com"))
        self.assertFalse(is_aggregator_or_directory_domain("pretius.com"))
        self.assertFalse(is_aggregator_or_directory_domain("https://novatech.pl"))
        self.assertFalse(is_aggregator_or_directory_domain("https://9bits.com"))
        self.assertFalse(is_aggregator_or_directory_domain(None))
        self.assertFalse(is_aggregator_or_directory_domain(""))

    def test_10_generate_domain_candidates_root_brand(self):
        """Verifies that generic company keywords (SOFTWARE, TECH, GROUP) are stripped to probe distinct root brand."""
        comp = "PRETIUS SOFTWARE SPÓŁKA Z OGRANICZONĄ ODPOWIEDZIALNOŚCIĄ"
        candidates = EnrichmentExtractor.generate_domain_candidates(comp, country_code="PL")

        # Must include root brand domains pretius.pl and pretius.com
        self.assertIn("https://pretius.pl", candidates)
        self.assertIn("https://pretius.com", candidates)
        # Must also include full brand candidates
        self.assertIn("https://pretiussoftware.pl", candidates)
        self.assertIn("https://pretiussoftware.com", candidates)
        self.assertIn("https://pretius-software.pl", candidates)

        # Priority check: pretius.com must appear before pretiussoftware.com.pl
        idx_root_com = candidates.index("https://pretius.com")
        idx_full_compl = candidates.index("https://pretiussoftware.com.pl")
        self.assertLess(idx_root_com, idx_full_compl)

    async def test_11_search_duckduckgo_skips_aggregators(self):
        """Verifies that DuckDuckGo search skips aggregator catalogs like cataloxy.pl and picks genuine website."""
        mock_html = """
        <html>
            <body>
                <a class="result__url" href="https://warsaw.cataloxy.pl/firms/pretius.com.htm">warsaw.cataloxy.pl</a>
                <a class="result__url" href="https://pretius.com/about-us">pretius.com/about-us</a>
                <a class="result__url" href="https://gowork.pl/pretius">gowork.pl</a>
            </body>
        </html>
        """
        mock_client = AsyncMock()
        mock_resp = AsyncMock()
        mock_resp.status_code = 200
        mock_resp.text = mock_html
        mock_client.get.return_value = mock_resp

        website = await EnrichmentExtractor.search_duckduckgo_for_website(
            "PRETIUS SOFTWARE SPÓŁKA Z OGRANICZONĄ ODPOWIEDZIALNOŚCIĄ",
            city="Warszawa",
            client=mock_client,
        )

        self.assertEqual(website, "https://pretius.com")

    def test_12_is_phone_in_identifier_context(self):
        """Verifies that DUNS, VATIN, REGON, KRS, and corporate numbers are recognized as non-phone identifiers."""
        test_cases = [
            ("DUNS: 230483254", True),
            ("DUNS 230483254", True),
            ("DUNS: 230 483 254", True),
            ("D-U-N-S: 230-483-254", True),
            ("D.U.N.S. No. 230483254", True),
            ("VAT ID: 464360883", True),
            ("VATIN: 464360883", True),
            ("VAT NO. 464360883", True),
            ("VAT: 464360883", True),
            ("REGON: 142980511", True),
            ("BDO: 000123456", True),
            ("230483254 (DUNS)", True),
            ("464360883 (VAT ID)", True),
            ("Fax: +48 22 123 45 67", True),
            # Genuine phone numbers must NOT be identified as corporate/tax identifiers
            ("Telefon: +48 22 500 12 34", False),
            ("Zadzwoń: +48 666 038 971", False),
            ("Komórka: 501 234 567", False),
            ("Kontakt: +48 601 234 567", False),
        ]
        import re

        cand_pattern = r"(?:\+48\s*|\(48\)\s*)?(?:\b\d{3}[\s.-]\d{3}[\s.-]\d{3}\b|\b\d{2}[\s.-]\d{3}[\s.-]\d{2}[\s.-]\d{2}\b|\b\d{9}\b)"
        for text, expected in test_cases:
            m = re.search(cand_pattern, text)
            self.assertIsNotNone(m, f"Failed to match candidate in {text}")
            actual = EnrichmentExtractor.is_phone_in_identifier_context(m.start(), m.end(), text)
            self.assertEqual(actual, expected, f"Failed for {text}: expected {expected}, got {actual}")

    async def test_13_crawl_website_filters_duns_and_vatin(self):
        """Verifies that crawler ignores DUNS and UK VAT numbers in footer and extracts only real phones."""
        mock_html = """
        <html>
            <body>
                <div class="bde-text">
                    Pretius Ltd.<br>
                    Ealing Cross, 1st Floor<br>
                    85 Uxbridge Road<br>
                    London W5 5TH<br>
                    United Kingdom
                </div>
                <div class="bde-text">
                    VAT ID: 464360883<br>
                    COMPANY NO.: 14755766<br>
                    DUNS: 230483254
                </div>
                <div class="contact-section">
                    <h2>Skontaktuj się z nami</h2>
                    <p>Zadzwoń do działu sprzedaży: +48 666 038 971</p>
                    <a href="mailto:hello@pretius.com">hello@pretius.com</a>
                </div>
            </body>
        </html>
        """
        mock_client = AsyncMock()
        mock_resp = AsyncMock()
        mock_resp.status_code = 200
        mock_resp.text = mock_html
        mock_client.get.return_value = mock_resp

        result = await EnrichmentExtractor.crawl_website_for_contacts(
            "https://pretius.com",
            country_code="PL",
            client=mock_client,
        )

        phone_values = [p["value"] for p in result["phones"]]
        self.assertIn("+48666038971", phone_values)
        self.assertNotIn("+48230483254", phone_values)
        self.assertNotIn("+48464360883", phone_values)
        self.assertNotIn("+4814755766", phone_values)

    def test_14_is_valid_phone_contact(self):
        """Verifies that is_valid_phone_contact rejects known identifiers and accepts genuine phone numbers."""
        self.assertFalse(EnrichmentExtractor.is_valid_phone_contact("+48230483254"))
        self.assertFalse(EnrichmentExtractor.is_valid_phone_contact("230483254"))
        self.assertFalse(EnrichmentExtractor.is_valid_phone_contact("+48464360883"))
        self.assertFalse(EnrichmentExtractor.is_valid_phone_contact("464360883"))
        self.assertFalse(EnrichmentExtractor.is_valid_phone_contact("DUNS: 230483254"))
        self.assertFalse(EnrichmentExtractor.is_valid_phone_contact("111111111"))
        self.assertFalse(EnrichmentExtractor.is_valid_phone_contact("202501010"))
        self.assertFalse(EnrichmentExtractor.is_valid_phone_contact(None))
        self.assertFalse(EnrichmentExtractor.is_valid_phone_contact(""))

        self.assertTrue(EnrichmentExtractor.is_valid_phone_contact("+48666038971"))
        self.assertTrue(EnrichmentExtractor.is_valid_phone_contact("+48225001234"))
        self.assertTrue(EnrichmentExtractor.is_valid_phone_contact("601234567"))

    def test_15_generate_domain_candidates_prevents_short_brand_collisions(self):
        """Verifies candidate generation avoids short stripped brand collisions like ELIS from ELIS.STUDIO."""
        candidates = EnrichmentExtractor.generate_domain_candidates("ELIS.STUDIO SP. Z O.O.", country_code="PL")
        # Full brand slugs must be present
        self.assertIn("https://elisstudio.pl", candidates)
        self.assertIn("https://elis-studio.pl", candidates)
        # Short stripped collision (elis.pl / elis.com) must NOT be generated
        self.assertNotIn("https://elis.pl", candidates)
        self.assertNotIn("https://elis.com", candidates)

        # But longer brands like PRETIUS (7 chars) from PRETIUS SOFTWARE should allow root slug
        pretius_cands = EnrichmentExtractor.generate_domain_candidates("PRETIUS SOFTWARE SP. Z O.O.", country_code="PL")
        self.assertIn("https://pretiussoftware.pl", pretius_cands)
        self.assertIn("https://pretius.pl", pretius_cands)
        self.assertIn("https://pretius.com", pretius_cands)

    def test_16_is_candidate_content_relevant_rejects_foreign_redirects_and_unrelated_multinationals(self):
        """Verifies candidate content relevance prevents assigning unrelated foreign websites."""
        # Case 1: Foreign redirect without Polish context (e.g. German laundry corporate site for Polish hair salon)
        self.assertFalse(
            EnrichmentExtractor.is_candidate_content_relevant(
                candidate_url="https://elis.com",
                final_url="https://de.elis.com/de",
                html_text="<html><body>Willkommen bei Elis Deutschland. Wäscheservice und Arbeitskleidung.</body></html>",
                company_name="ELIS.STUDIO SP. Z O.O.",
                city="Wrocław",
                country_code="PL",
            )
        )

        # Case 2: Matching full brand slug directly in domain
        self.assertTrue(
            EnrichmentExtractor.is_candidate_content_relevant(
                candidate_url="https://elisstudio.pl",
                final_url="https://elisstudio.pl",
                html_text="<html><body>Studio Urody Wrocław</body></html>",
                company_name="ELIS.STUDIO SP. Z O.O.",
                city="Wrocław",
                country_code="PL",
            )
        )

        # Case 3: Probing root brand where page content contains full brand phrase
        self.assertTrue(
            EnrichmentExtractor.is_candidate_content_relevant(
                candidate_url="https://pretius.com",
                final_url="https://pretius.com",
                html_text="<html><body>Pretius Software Sp. z o.o. IT Consulting in Warszawa</body></html>",
                company_name="PRETIUS SOFTWARE SP. Z O.O.",
                city="Warszawa",
                country_code="PL",
            )
        )

    def test_17_normalize_phone_and_is_valid_phone_reject_foreign_numbers_for_pl(self):
        """Verifies that foreign phone numbers (+971, +1, +44) are strictly rejected for Polish companies."""
        # Foreign UAE numbers (like the false positive from Dubai)
        self.assertIsNone(EnrichmentExtractor.normalize_phone("+971504226132", "PL"))
        self.assertIsNone(EnrichmentExtractor.normalize_phone("+971 50 422 6132", "PL"))
        self.assertFalse(EnrichmentExtractor.is_valid_phone_contact("+971504226132", "PL"))
        self.assertFalse(EnrichmentExtractor.is_valid_phone_contact("+971 50 422 6132", "PL"))

        # US and UK numbers
        self.assertIsNone(EnrichmentExtractor.normalize_phone("+1 202 555 0123", "PL"))
        self.assertIsNone(EnrichmentExtractor.normalize_phone("+44 20 7946 0912", "PL"))
        self.assertFalse(EnrichmentExtractor.is_valid_phone_contact("+12025550123", "PL"))
        self.assertFalse(EnrichmentExtractor.is_valid_phone_contact("+442079460912", "PL"))

        # Valid Polish numbers must pass
        self.assertEqual(EnrichmentExtractor.normalize_phone("+48 601 234 567", "PL"), ("+48601234567", "MOBILE"))
        self.assertTrue(EnrichmentExtractor.is_valid_phone_contact("+48601234567", "PL"))

    def test_18_is_candidate_content_relevant_rejects_foreign_domains_without_polish_grounding(self):
        """Verifies candidate content relevance rejects foreign .com domains mentioning Dubai/UAE/US without Polish signals."""
        dubai_html = """
        <html>
            <head><title>Elis Studio</title></head>
            <body>
                <h1>Elis Studio Interior Design</h1>
                <p>Welcome to our luxury design studio in Dubai, UAE.</p>
                <p>Contact: +971 50 422 6132 | info@elisstudio.com | Dubai, United Arab Emirates</p>
            </body>
        </html>
        """
        # Even though slug matches 'elisstudio', it MUST be rejected due to foreign indicators and zero Polish grounding
        self.assertFalse(
            EnrichmentExtractor.is_candidate_content_relevant(
                candidate_url="https://elisstudio.com",
                final_url="https://elisstudio.com",
                html_text=dubai_html,
                company_name="ELIS.STUDIO SP. Z O.O.",
                city="Wrocław",
                country_code="PL",
            )
        )

        # Non-grounded generic .com without Polish indicators
        generic_us_html = """
        <html>
            <head><title>Elis Studio</title></head>
            <body>
                <p>Photography studio based in New York, USA. Call us at +1 212 555 0199.</p>
            </body>
        </html>
        """
        self.assertFalse(
            EnrichmentExtractor.is_candidate_content_relevant(
                candidate_url="https://elisstudio.com",
                final_url="https://elisstudio.com",
                html_text=generic_us_html,
                company_name="ELIS.STUDIO SP. Z O.O.",
                city="Wrocław",
                country_code="PL",
            )
        )

    def test_19_is_candidate_content_relevant_accepts_grounded_com_domain(self):
        """Verifies candidate content relevance accepts a .com domain with Polish grounding (city, NIP, +48, Poland)."""
        grounded_html = """
        <html>
            <head><title>Pretius Software Sp. z o.o.</title></head>
            <body>
                <p>Pretius Software Sp. z o.o. - Software House in Poland.</p>
                <p>Warszawa, ul. Prosta 20. NIP: 5252525252. Tel: +48 22 123 45 67</p>
            </body>
        </html>
        """
        self.assertTrue(
            EnrichmentExtractor.is_candidate_content_relevant(
                candidate_url="https://pretius.com",
                final_url="https://pretius.com",
                html_text=grounded_html,
                company_name="PRETIUS SOFTWARE SP. Z O.O.",
                city="Warszawa",
                country_code="PL",
            )
        )

    def test_20_generate_social_candidates(self):
        """Verifies candidate handle generation for Instagram, Facebook, and LinkedIn."""
        cands = EnrichmentExtractor.generate_social_candidates("ELIS.STUDIO SP. Z O.O.", city="Wrocław")
        ig = cands["INSTAGRAM"]
        fb = cands["FACEBOOK"]
        li = cands["LINKEDIN"]

        # Must generate the exact winning handles
        self.assertIn("elis_studio_wro", ig)
        self.assertIn("elis.studio.wro", fb)
        self.assertIn("elis_studio_wroclaw", ig)
        self.assertIn("elisstudio", ig)
        self.assertIn("elis-studio", li)

    async def test_21_probe_social_profile_validation(self):
        """Verifies probe_social_profile parses OpenGraph tags and detects soft 404s."""
        ig_html = """
        <html>
            <head>
                <title>SALON KOSMETYCZNY WROCŁAW (@elis_studio_wro) • Instagram photos and videos</title>
                <meta property="og:description" content="774 Followers, 4 Following, 70 Posts - SALON KOSMETYCZNY WROCŁAW (@elis_studio_wro)" />
            </head>
            <body>Instagram</body>
        </html>
        """
        mock_resp = AsyncMock()
        mock_resp.status_code = 200
        mock_resp.text = ig_html

        mock_client = AsyncMock()
        mock_client.get.return_value = mock_resp

        res = await EnrichmentExtractor.probe_social_profile(
            platform="INSTAGRAM",
            handle="elis_studio_wro",
            company_name="ELIS.STUDIO SP. Z O.O.",
            city="Wrocław",
            client=mock_client,
        )
        self.assertIsNotNone(res)
        self.assertEqual(res["platform"], "INSTAGRAM")
        self.assertEqual(res["handle"], "@elis_studio_wro")
        self.assertIn("SALON KOSMETYCZNY", res["title"])

        # Verify soft 404 (non-existent account)
        mock_404_resp = AsyncMock()
        mock_404_resp.status_code = 200
        mock_404_resp.text = "<html><head><title>Instagram</title></head><body>Login</body></html>"
        mock_client.get.return_value = mock_404_resp

        res_404 = await EnrichmentExtractor.probe_social_profile(
            platform="INSTAGRAM",
            handle="nonexistent12345",
            company_name="ELIS.STUDIO SP. Z O.O.",
            city="Wrocław",
            client=mock_client,
        )
        self.assertIsNone(res_404)

    def test_22_psycopg_query_escaping_no_programming_error(self):
        """Verifies that literal % in enrichment_pipeline cleanup queries do not trigger psycopg ProgrammingError."""
        from psycopg._queries import PostgresQuery
        from psycopg.adapt import Transformer

        t = Transformer()
        q1 = PostgresQuery(t)
        sql1 = """
        DELETE FROM company_contacts
        WHERE company_id = %(company_id)s
          AND (
              source = 'WEBSITE_CRAWLER'
              OR value LIKE '+971%%'
              OR value ILIKE '%%elisstudio.com%%'
              OR value ILIKE '%%mohammadii%%'
          );
        """
        q1.convert(sql1.encode("utf-8"), {"company_id": "00000000-0000-0000-0000-000000000000"})
        q1.dump({"company_id": "00000000-0000-0000-0000-000000000000"})

        q2 = PostgresQuery(t)
        sql2 = """
        DELETE FROM company_contacts
        WHERE company_id = %(company_id)s
          AND (
              (source = 'WEBSITE_CRAWLER' AND (contact_type != 'WEBSITE' OR value != %(target_website)s))
              OR value IN ('+48230483254', '+48464360883', '230483254', '464360883')
              OR value LIKE '+971%%'
              OR value ILIKE '%%elisstudio.com%%'
              OR value ILIKE '%%mohammadii%%'
          );
        """
        q2.convert(
            sql2.encode("utf-8"),
            {"company_id": "00000000-0000-0000-0000-000000000000", "target_website": "https://example.com"},
        )
        q2.dump({"company_id": "00000000-0000-0000-0000-000000000000", "target_website": "https://example.com"})


if __name__ == "__main__":
    unittest.main()
