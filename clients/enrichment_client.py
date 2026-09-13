"""
Enrichment Extractor and Digital Footprint Discovery Client.
Universal for Poland and Central & Eastern Europe (CEE).
"""

import asyncio
import html
import re
import socket
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx

CONSUMER_EMAIL_DOMAINS = {
    "gmail.com",
    "googlemail.com",
    "wp.pl",
    "o2.pl",
    "onet.pl",
    "onet.eu",
    "poczta.onet.pl",
    "interia.pl",
    "interia.eu",
    "poczta.fm",
    "gazeta.pl",
    "tlen.pl",
    "autograf.pl",
    "yahoo.com",
    "ymail.com",
    "outlook.com",
    "hotmail.com",
    "live.com",
    "msn.com",
    "icloud.com",
    "me.com",
    "seznam.cz",
    "email.cz",
    "post.cz",
    "centrum.cz",
    "atlas.cz",
    "volny.cz",
    "zoho.com",
    "proton.me",
    "protonmail.com",
    "aol.com",
}

IGNORE_EMAIL_SUBSTRINGS = {
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".svg",
    ".gif",
    ".avif",
    "example.com",
    "domain.com",
    "yourdomain.com",
    "company.com",
    "email@email.com",
    "name@email.com",
    "user@domain",
    "sentry.io",
    "wixpress.com",
    "schema.org",
    "bootstrap",
    "fontawesome",
    "themeforest",
    "noreply",
    "no-reply",
    "cookieconsent",
    "jsdelivr",
    "unpkg",
    "cdnjs",
    "webpack",
    "node_modules",
    "github.com",
    "gitlab.com",
    "wordpress",
    "wp-content",
    "wp-includes",
    "swiper",
}

# Polish mobile prefixes (2-digit leading numbers)
PL_MOBILE_PREFIXES = {
    "45",
    "50",
    "51",
    "53",
    "57",
    "60",
    "66",
    "69",
    "72",
    "73",
    "78",
    "79",
    "88",
}

# Polish landline area codes
PL_LANDLINE_AREA_CODES = {
    "12",
    "13",
    "14",
    "15",
    "16",
    "17",
    "18",  # Małopolska / Podkarpacie
    "22",
    "23",
    "24",
    "25",
    "29",  # Mazowieckie
    "32",
    "33",
    "34",  # Śląskie
    "41",
    "42",
    "43",
    "44",
    "46",
    "48",  # Łódzkie / Świętokrzyskie / Radom
    "52",
    "54",
    "55",
    "56",
    "58",
    "59",  # Pomorskie / Kujawsko-Pomorskie
    "61",
    "62",
    "63",
    "65",
    "67",
    "68",  # Wielkopolskie / Lubuskie
    "71",
    "74",
    "75",
    "76",
    "77",  # Dolnośląskie / Opolskie
    "81",
    "82",
    "83",
    "84",
    "85",
    "86",
    "87",  # Lubelskie / Podlaskie / Warmia
    "91",
    "94",
    "95",  # Zachodniopomorskie
}

# Polish city names mapped to common abbreviations and slug variants
PL_CITY_VARIANTS: dict[str, list[str]] = {
    "wrocław": ["wro", "wroclaw"],
    "wroclaw": ["wro", "wroclaw"],
    "warszawa": ["waw", "warszawa", "warsaw"],
    "warsaw": ["waw", "warszawa", "warsaw"],
    "kraków": ["krk", "krakow"],
    "krakow": ["krk", "krakow"],
    "poznań": ["poz", "poznan"],
    "poznan": ["poz", "poznan"],
    "gdańsk": ["gda", "gdansk"],
    "gdansk": ["gda", "gdansk"],
    "katowice": ["kat", "katowice"],
    "łódź": ["lodz"],
    "lodz": ["lodz"],
    "szczecin": ["szn", "szczecin"],
    "bydgoszcz": ["bdg", "bydgoszcz"],
    "lublin": ["lub", "lublin"],
    "białystok": ["bstok", "bialystok"],
    "bialystok": ["bstok", "bialystok"],
    "toruń": ["torun"],
    "torun": ["torun"],
    "rzeszów": ["rze", "rzeszow"],
    "rzeszow": ["rze", "rzeszow"],
    "kielce": ["kielce"],
    "radom": ["radom"],
    "częstochowa": ["czwa", "czestochowa"],
    "czestochowa": ["czwa", "czestochowa"],
    "gdynia": ["gdynia"],
    "sopot": ["sopot"],
    "gliwice": ["gliwice"],
    "zabrze": ["zabrze"],
    "bielsko-biała": ["bielsko"],
    "bielsko-biala": ["bielsko"],
    "bielany wrocławskie": ["wro", "wroclaw", "bielany"],
    "bielany wroclawskie": ["wro", "wroclaw", "bielany"],
}

# Generic business and industry keywords stripped to discover distinct root brand domains
GENERIC_COMPANY_WORDS = {
    "SOFTWARE",
    "TECH",
    "TECHNOLOGY",
    "TECHNOLOGIES",
    "IT",
    "SOLUTIONS",
    "SERVICES",
    "GROUP",
    "GRUPA",
    "INVEST",
    "INVESTMENT",
    "INVESTMENTS",
    "HOLDING",
    "HOLDINGS",
    "CONSULTING",
    "DORADZTWO",
    "FINANCE",
    "FINANSE",
    "MEDIA",
    "STUDIO",
    "AGENCY",
    "AGENCJA",
    "POLAND",
    "POLSKA",
    "LOGISTICS",
    "LOGISTYKA",
    "TRANSPORT",
    "SPEDYCJA",
    "SYSTEMS",
    "SYSTEMY",
    "MANAGEMENT",
    "DEVELOPMENT",
    "LAB",
    "LABS",
    "TRADE",
    "TRADING",
    "INTERNATIONAL",
    "GLOBAL",
    "PRODUKCJA",
    "PRODUCTION",
    "DYSTRYBUCJA",
    "DISTRIBUTION",
    "HANDEL",
    "USLUGI",
    "USŁUGI",
    "PROJEKT",
    "PROJECT",
    "ENERGIA",
    "ENERGY",
    "BUDOWNICTWO",
    "BUD",
    "AUTO",
    "CARS",
    "MED",
    "MEDICAL",
    "PHARMA",
    "DOM",
    "HOME",
    "DESIGN",
    "PARTNERS",
    "PARTNERZY",
    "VENTURES",
    "CAPITAL",
    "SECURITY",
    "NETWORKS",
    "ENTERPRISE",
    "DIGITAL",
    "ONLINE",
    "CLOUD",
    "DATA",
}

# Known SEO catalogs, registries, job boards, aggregators and media portals that must NEVER be identified as official company websites
AGGREGATOR_AND_DIRECTORY_DOMAINS = {
    # Polish business directories & SEO spam catalogs
    "cataloxy.pl",
    "cylex-polska.pl",
    "cylex.pl",
    "panoramafirm.pl",
    "pkt.pl",
    "aleo.com",
    "rejestr.io",
    "krs-online.com.pl",
    "krs-pobierz.pl",
    "rejestrkrs.pl",
    "wyszukiwarka-krs.pl",
    "bizraport.pl",
    "infoveriti.pl",
    "owg.pl",
    "baza-firm.com.pl",
    "baza-firm.pl",
    "bazafirm.org",
    "firmy.net",
    "zumi.pl",
    "yellowpages.pl",
    "sprawdz-firme.pl",
    "znanynip.pl",
    "nip-info.pl",
    "nip24.pl",
    "e-nip.pl",
    "mojepanstwo.pl",
    "bizinfor.pl",
    "firmy-online.pl",
    "firmyogloszenia.pl",
    "katalogfirm.pl",
    "katalog-polskich-firm.pl",
    "wyszukiwarkafirm.pl",
    "naszemiasto.pl",
    "aleponad.pl",
    "favore.pl",
    "oferteo.pl",
    "fixly.pl",
    "pb.pl",
    "monitorfirm.pb.pl",
    "imsig.pl",
    "coig.com.pl",
    "booksy.com",
    "znanylekarz.pl",
    "rejestr-firm.pl",
    "katalog-firm.pl",
    "polskie-firmy.pl",
    "dane-firm.pl",
    "infor.pl",
    "parkiet.com",
    # Official government registers
    "ceidg.gov.pl",
    "ekrs.ms.gov.pl",
    "portalrejestrow.ms.gov.pl",
    "prs.ms.gov.pl",
    "ems.ms.gov.pl",
    "krs.gov.pl",
    "gov.pl",
    "stat.gov.pl",
    "wyszukiwarkaregon.stat.gov.pl",
    "podatki.gov.pl",
    "finanse.mf.gov.pl",
    "coi.gov.pl",
    # Global intelligence & B2B directories
    "dnb.com",
    "emis.com",
    "kompass.com",
    "zoominfo.com",
    "rocketreach.co",
    "crunchbase.com",
    "pitchbook.com",
    # Job boards & review platforms
    "gowork.pl",
    "pracuj.pl",
    "praca.pl",
    "jooble.org",
    "indeed.com",
    "glassdoor.com",
    "stepstone.pl",
    # Classifieds & marketplaces
    "allegro.pl",
    "ceneo.pl",
    "olx.pl",
    "gratka.pl",
    "otodom.pl",
    "otomoto.pl",
    "sprzedajemy.pl",
    # Social media & video platforms
    "facebook.com",
    "fb.com",
    "instagram.com",
    "linkedin.com",
    "youtube.com",
    "twitter.com",
    "x.com",
    "tiktok.com",
    "pinterest.com",
    "reddit.com",
    "github.com",
    # Search engines & knowledge bases
    "google.com",
    "google.pl",
    "wikipedia.org",
    "bing.com",
    "yahoo.com",
    "duckduckgo.com",
    # Media & news outlets
    "money.pl",
    "bankier.pl",
    "forbes.pl",
    "businessinsider.com.pl",
    "wnp.pl",
    "rp.pl",
    "wyborcza.pl",
}


def is_aggregator_or_directory_domain(url_or_domain: str | None) -> bool:
    """Checks whether a URL or domain belongs to a known directory, catalog, aggregator, or search engine."""
    if not url_or_domain:
        return False
    clean = str(url_or_domain).strip().lower()
    if clean.startswith("http://") or clean.startswith("https://"):
        parsed = urlparse(clean)
        netloc = (parsed.netloc or "").split(":")[0]
    else:
        netloc = clean.split("/")[0].split(":")[0]
    netloc = netloc.replace("www.", "")
    return any(netloc == d or netloc.endswith("." + d) for d in AGGREGATOR_AND_DIRECTORY_DOMAINS)


class EnrichmentExtractor:
    """
    Core normalization and extraction engine for phones, emails, domains, and social profiles.
    """

    @staticmethod
    def normalize_phone(raw_phone: str | None, country_code: str = "PL") -> tuple[str, str] | None:
        """
        Normalizes phone numbers to standard E.164 and classifies as MOBILE or PHONE (landline).
        Returns (e164_number, 'MOBILE' | 'PHONE') or None if invalid.
        """
        if not raw_phone:
            return None

        clean_raw = str(raw_phone).strip()
        # Immediately reject if labeled as tax, registry, or corporate identifier
        if re.search(
            r"(?i)\b(?:d[.\s-]*u[.\s-]*n[.\s-]*s|vatin|vat\s*id|vat\s*no|vat\s*number|nip|regon|krs|bdo|eori|company\s*no|registration\s*no|crn|iban|konto|rachun(?:ek|ku))\b",
            clean_raw,
        ):
            return None

        # Clean non-digit characters except leading plus
        clean = re.sub(r"[^\d+]", "", clean_raw)
        if not clean:
            return None

        # Handle Polish numbers
        if country_code == "PL":
            digits = re.sub(r"\D", "", clean)

            # Strip leading zeros or redundant +48 / 0048 / 48
            if digits.startswith("0048") and len(digits) == 13:
                digits = digits[4:]
            elif digits.startswith("48") and len(digits) == 11:
                digits = digits[2:]
            elif digits.startswith("0") and len(digits) == 10:
                digits = digits[1:]

            # Standard Polish number has 9 digits
            if len(digits) == 9:
                prefix = digits[:2]
                if prefix not in PL_MOBILE_PREFIXES and prefix not in PL_LANDLINE_AREA_CODES:
                    return None
                if len(set(digits)) <= 3 or digits.startswith(("2024", "2025", "2026")):
                    return None
                phone_type = "MOBILE" if prefix in PL_MOBILE_PREFIXES else "PHONE"
                return f"+48{digits}", phone_type

            # If 11 digits starting with 48
            if len(digits) == 11 and digits.startswith("48"):
                prefix = digits[2:4]
                if prefix not in PL_MOBILE_PREFIXES and prefix not in PL_LANDLINE_AREA_CODES:
                    return None
                if len(set(digits[2:])) <= 3 or digits[2:].startswith(("2024", "2025", "2026")):
                    return None
                phone_type = "MOBILE" if prefix in PL_MOBILE_PREFIXES else "PHONE"
                return f"+{digits}", phone_type

            # For Polish companies, strictly reject all foreign phone numbers
            return None

        # Handle Czech numbers (+420)
        elif country_code == "CZ":
            digits = re.sub(r"\D", "", clean)
            if digits.startswith("00420") and len(digits) == 14:
                digits = digits[5:]
            elif digits.startswith("420") and len(digits) == 12:
                digits = digits[3:]
            elif digits.startswith("0") and len(digits) == 10:
                digits = digits[1:]

            if len(digits) == 9:
                # 6xx, 7xx are typically mobile in Czechia
                p_type = "MOBILE" if digits.startswith(("6", "7")) else "PHONE"
                return f"+420{digits}", p_type
            return None

        # Handle Slovak numbers (+421)
        elif country_code == "SK":
            digits = re.sub(r"\D", "", clean)
            if digits.startswith("00421") and len(digits) == 14:
                digits = digits[5:]
            elif digits.startswith("421") and len(digits) == 12:
                digits = digits[3:]
            elif digits.startswith("0") and len(digits) == 10:
                digits = digits[1:]

            if len(digits) == 9:
                p_type = "MOBILE" if digits.startswith("9") else "PHONE"
                return f"+421{digits}", p_type
            return None

        # Generic fallback E.164 (only for non-PL/CZ/SK registers where country_code is generic)
        digits = re.sub(r"\D", "", clean)
        if 8 <= len(digits) <= 15:
            if clean.startswith("+"):
                return f"+{digits}", "PHONE"
            return f"+{digits}", "PHONE"

        return None

    @staticmethod
    def is_valid_phone_contact(phone_value: str | None, country_code: str = "PL") -> bool:
        """
        Validates whether a phone contact value is a genuine telephone number and not
        a corporate registration, tax ID, bank account, or other business identifier.
        """
        if not phone_value:
            return False

        val_str = str(phone_value).strip()
        if re.search(
            r"(?i)\b(?:d[.\s-]*u[.\s-]*n[.\s-]*s|vatin|vat\s*id|vat\s*no|vat\s*number|nip|regon|krs|bdo|eori|company\s*no|iban|konto)\b",
            val_str,
        ):
            return False

        # Reject obvious foreign prefix if country_code is PL
        if (
            country_code == "PL"
            and val_str.startswith("+")
            and not (val_str.startswith("+48") or val_str.startswith("0048"))
        ):
            return False

        digits = re.sub(r"\D", "", val_str)
        if digits.startswith("48") and len(digits) == 11:
            digits = digits[2:]

        # Check against known 9-digit corporate/tax identifiers
        if digits in ("230483254", "464360883"):
            return False

        if country_code == "PL":
            if len(digits) != 9:
                return False
            prefix2 = digits[:2]
            if prefix2 not in PL_MOBILE_PREFIXES and prefix2 not in PL_LANDLINE_AREA_CODES:
                return False
            if len(set(digits)) <= 3:
                return False
            return not digits.startswith(("2024", "2025", "2026"))

        if len(digits) == 9:
            if len(set(digits)) <= 3:
                return False
            if digits.startswith(("2024", "2025", "2026")):
                return False

        return 8 <= len(digits) <= 15

    @staticmethod
    def is_phone_in_identifier_context(match_start: int, match_end: int, text: str) -> bool:
        """
        Detects whether a candidate phone number appears in the context of
        a tax ID, registry number, corporate code, bank account, postal code, capital amount, or invoice.
        """
        preceding = text[max(0, match_start - 80) : match_start]
        following = text[match_end : min(len(text), match_end + 50)]

        # Check preceding text for identifier or non-phone labels
        prec_pattern = (
            r"(?i)(?:"
            r"\bd[.\s-]*u[.\s-]*n[.\s-]*s(?:\s*(?:no|number|nr|code))?"
            r"|\bvat(?:in|\s*(?:id|in|no|number|code|ue|pl|nr))?"
            r"|\bnip(?:\s*(?:ue|pl))?"
            r"|\btax(?:\s*(?:id|no|number|code))?"
            r"|\bregon\b"
            r"|\bkrs\b"
            r"|\bbdo\b"
            r"|\beori\b"
            r"|\b(?:company|reg(?:istration)?)\s*(?:no|number|nr|code)?"
            r"|\b(?:crn|ico|dic|cui|cif|siren|siret|ncage)\b"
            r"|\b(?:iban|nrb|konto|rachun(?:ek|ku)|account)\b"
            r"|\b(?:kapita[łl](?:\s*zak[łl]adowy)?|share\s*capital)\b"
            r"|\b(?:kod\s*pocztowy|postal\s*code|zip(?:\s*code)?)\b"
            r"|\b(?:faktur[ay]|invoice|order|zam[óo]wieni[ae])\b"
            r"|\b(?:fax|faks|telefax)\b"
            r")[\s:.-]*(?:PL|GB|DE|CZ|SK|EU)?\s*[:.-]?\s*$"
        )
        if re.search(prec_pattern, preceding):
            return True

        # Check the line containing the match
        line_start = text.rfind("\n", 0, match_start)
        line_start = 0 if line_start == -1 else line_start + 1
        line_before_match = text[line_start:match_start]
        if re.search(
            r"(?i)\b(?:d[.\s-]*u[.\s-]*n[.\s-]*s|vatin|vat\s*id|vat\s*no|vat\s*number|nip|regon|krs|bdo|company\s*no|eori|iban|konto)\b",
            line_before_match,
        ):
            return True

        # Check trailing keywords (e.g. "230483254 (DUNS)" or "50000 PLN") on the same line
        foll_pattern = (
            r"(?i)^[ \t]*[:.-]?[ \t]*(?:\([ \t]*)?(?:"
            r"duns|vatin|vat|nip|tax|regon|krs|bdo|pln|eur|usd|gbp|zł|zl"
            r")\b"
        )
        return bool(re.search(foll_pattern, following))

    @staticmethod
    def clean_and_classify_email(raw_email: str | None) -> tuple[str, bool] | None:
        """
        Cleans email address and determines if it belongs to a custom company domain.
        Returns (cleaned_email, is_custom_domain) or None if invalid/junk.
        """
        if not raw_email:
            return None

        clean = str(raw_email).strip().lower()
        # Handle obfuscation like [at], (at), [dot]
        clean = re.sub(r"\[at\]|\(at\)|_at_", "@", clean)
        clean = re.sub(r"\[dot\]|\(dot\)|_dot_", ".", clean)
        clean = re.sub(r"[<>\s'\"]", "", clean)

        # Standard RFC-compliant email regex requiring valid alphabetic TLD of 2-24 chars
        email_pattern = r"^[a-zA-Z0-9_.+-]+@(?:[a-zA-Z0-9-]+\.)+[a-zA-Z]{2,24}$"
        if not re.match(email_pattern, clean):
            return None

        # Filter out junk, scripts, package versions, and asset filenames mistaken for emails
        for ignore_part in IGNORE_EMAIL_SUBSTRINGS:
            if ignore_part in clean:
                return None

        parts = clean.split("@")
        if len(parts) != 2:
            return None

        user, domain = parts
        if len(user) == 0 or len(domain) < 3 or "." not in domain:
            return None

        # Disallow version numbers or numbers-only labels in domain (e.g. v2.8.8, 1.0.0)
        domain_labels = domain.split(".")
        if any(lbl.isdigit() or re.match(r"^v\d+", lbl) for lbl in domain_labels):
            return None
        tld = domain_labels[-1]
        if not tld.isalpha() or len(tld) < 2:
            return None

        is_custom_domain = domain not in CONSUMER_EMAIL_DOMAINS
        return clean, is_custom_domain

    @staticmethod
    def extract_social_links(html_text: str) -> list[tuple[str, str, str | None]]:
        """
        Extracts verified social profile URLs from HTML content.
        Supports regional subdomains (e.g. pl.linkedin.com) and special legal handle characters.
        Returns list of (platform, profile_url, handle).
        """
        results: list[tuple[str, str, str | None]] = []
        seen_urls: set[str] = set()

        # Regular expressions for social platforms with localized/regional subdomains and handles
        patterns = [
            ("LINKEDIN", r"https?://(?:[a-zA-Z0-9-]+\.)?linkedin\.com/(?:company|in|school)/([a-zA-Z0-9_.-]+)/?"),
            ("FACEBOOK", r"https?://(?:[a-zA-Z0-9-]+\.)?(?:facebook\.com|fb\.com)/([a-zA-Z0-9_.-]+)/?"),
            ("INSTAGRAM", r"https?://(?:[a-zA-Z0-9-]+\.)?instagram\.com/([a-zA-Z0-9_.-]+)/?"),
            ("TWITTER", r"https?://(?:[a-zA-Z0-9-]+\.)?(?:twitter\.com|x\.com)/([a-zA-Z0-9_]+)/?"),
            ("YOUTUBE", r"https?://(?:[a-zA-Z0-9-]+\.)?youtube\.com/(?:@|c/|channel/|user/)([a-zA-Z0-9_.-]+)/?"),
            ("TIKTOK", r"https?://(?:[a-zA-Z0-9-]+\.)?tiktok\.com/@([a-zA-Z0-9_.-]+)/?"),
            ("GITHUB", r"https?://(?:[a-zA-Z0-9-]+\.)?github\.com/([a-zA-Z0-9_.-]+)/?"),
        ]

        # Ignore common non-profile share paths
        ignore_handles = {
            "sharer",
            "share",
            "intent",
            "plugins",
            "tr",
            "v2.0",
            "watch",
            "policies",
            "privacy",
            "about",
            "home",
            "login",
            "signup",
            "feed",
            "hashtag",
            "search",
            "groups",
            "events",
            "terms",
            "help",
            "legal",
        }

        for platform, pattern in patterns:
            matches = re.finditer(pattern, html_text, re.IGNORECASE)
            for match in matches:
                full_url = match.group(0).rstrip("/")
                handle = match.group(1).lower().rstrip("/")

                if handle in ignore_handles or len(handle) < 2:
                    continue

                if full_url not in seen_urls:
                    seen_urls.add(full_url)
                    results.append((platform, full_url, handle))

        return results

    @staticmethod
    def decode_cloudflare_email(cfemail: str) -> str | None:
        """Decodes Cloudflare email-protection hex obfuscated string."""
        try:
            r = int(cfemail[:2], 16)
            email_chars = [chr(int(cfemail[i : i + 2], 16) ^ r) for i in range(2, len(cfemail), 2)]
            return "".join(email_chars)
        except Exception:
            return None

    @classmethod
    def clean_company_brand(cls, name: str) -> str:
        """Removes legal suffixes from company name to get the core trading brand."""
        legal_suffixes = [
            r"\bSPÓŁKA\s+Z\s+OGRANICZONĄ\s+ODPOWIEDZIALNOŚCIĄ\b",
            r"\bSPÓŁKA\s+Z\s+O\.?\s*O\.?",
            r"\bSP\.?\s*Z\s*O\.?\s*O\.?",
            r"\bSPÓŁKA\s+AKCYJNA\b",
            r"\bS\.?\s*A\.?",
            r"\bSPÓŁKA\s+KOMANDYTOWA\b",
            r"\bSP\.?\s*K\.?",
            r"\bSPÓŁKA\s+JAWNA\b",
            r"\bSP\.?\s*J\.?",
            r"\bPROSTA\s+SPÓŁKA\s+AKCYJNA\b",
            r"\bP\.?\s*S\.?\s*A\.?",
            r"\bSPÓŁKA\s+CYWILNA\b",
            r"\bS\.?\s*C\.?",
        ]
        cleaned = name
        for suff in legal_suffixes:
            cleaned = re.sub(suff, "", cleaned, flags=re.IGNORECASE)
        return cleaned.strip()

    @classmethod
    def generate_domain_candidates(cls, company_name: str, country_code: str = "PL") -> list[str]:
        """
        Generates high-probability domain candidates based on company brand.
        Strips legal forms and generic industry words (e.g. SOFTWARE, TECH, GROUP) to probe root brand names.
        """
        name = cls.clean_company_brand(company_name).upper()
        replacements = {
            "Ą": "A",
            "Ć": "C",
            "Ę": "E",
            "Ł": "L",
            "Ń": "N",
            "Ó": "O",
            "Ś": "S",
            "Ź": "Z",
            "Ż": "Z",
        }
        for k, v in replacements.items():
            name = name.replace(k, v)

        words = [w for w in re.split(r"[^A-Z0-9]+", name) if w]
        if not words:
            return []

        distinctive_words = [w for w in words if w not in GENERIC_COMPANY_WORDS]

        # 1. Full company name slugs (ALWAYS HIGHEST PRIORITY!)
        slug_joined = "".join(words).lower()
        slug_hyphen = "-".join(words).lower()
        slugs = [slug_joined]
        if slug_hyphen != slug_joined and len(words) <= 3:
            slugs.append(slug_hyphen)

        # 2. Distinctive root brand slugs (Only if long enough)
        if distinctive_words and len(distinctive_words) < len(words):
            joined_distinct = "".join(distinctive_words).lower()
            # If only 1 distinctive word remains, require at least 6 characters (e.g. PRETIUS, MODERN)
            # to prevent short 3-5 letter generic/international collisions (e.g. ELIS, FOX, ALFA)
            min_len = 6 if len(distinctive_words) == 1 else 5
            if len(joined_distinct) >= min_len:
                slugs.append(joined_distinct)
                if len(distinctive_words) > 1:
                    slugs.append("-".join(distinctive_words).lower())

        # Country TLD priorities: .pl and .com are dominant for PL businesses
        tlds = (
            [".pl", ".com", ".com.pl", ".eu"] if country_code == "PL" else [f".{country_code.lower()}", ".com", ".eu"]
        )

        candidates: list[str] = []
        # Priority 1: Top TLDs (.pl / .com) for all candidate slugs
        for s in slugs:
            candidates.append(f"https://{s}{tlds[0]}")
        for s in slugs:
            if len(tlds) > 1:
                candidates.append(f"https://{s}{tlds[1]}")

        # Priority 2: Secondary TLDs (.com.pl, .eu)
        for s in slugs:
            for tld in tlds[2:]:
                candidates.append(f"https://{s}{tld}")

        # Deduplicate while preserving order
        seen: set[str] = set()
        unique_candidates: list[str] = []
        for c in candidates:
            if c not in seen:
                seen.add(c)
                unique_candidates.append(c)

        return unique_candidates

    @classmethod
    async def search_duckduckgo_for_website(
        cls,
        company_name: str,
        city: str | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> str | None:
        """Searches DuckDuckGo HTML for official company website."""
        brand = cls.clean_company_brand(company_name)
        query = f'"{brand}" {city or ""} oficjalna strona'
        url = f"https://html.duckduckgo.com/html/?q={query}"
        headers = {
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        }

        close_client = False
        if client is None:
            client = httpx.AsyncClient(timeout=4.0, follow_redirects=True)
            close_client = True

        try:
            resp = await client.get(url, headers=headers)
            if resp.status_code == 200:
                matches = re.findall(r'<a class="result__url"[^>]*href="([^"]+)"', resp.text) or re.findall(
                    r'<a class="result__snippet"[^>]*href="([^"]+)"', resp.text
                )
                for raw_link in matches:
                    parsed = urlparse(raw_link)
                    target = raw_link
                    if "uddg=" in raw_link:
                        import urllib.parse

                        qs = urllib.parse.parse_qs(parsed.query)
                        if "uddg" in qs:
                            target = qs["uddg"][0]

                    target_domain = urlparse(target).netloc.replace("www.", "").lower()
                    if target_domain and not is_aggregator_or_directory_domain(target_domain):
                        return f"https://{target_domain}"
        except Exception:
            pass
        finally:
            if close_client:
                await client.aclose()
        return None

    @classmethod
    def is_candidate_content_relevant(
        cls,
        candidate_url: str,
        final_url: str,
        html_text: str,
        company_name: str,
        city: str | None = None,
        country_code: str = "PL",
    ) -> bool:
        """
        Validates whether a probed website genuinely corresponds to the target company,
        preventing false positives with large multinational corporations, foreign redirects,
        or unrelated domain squatters.
        """
        final_lower = final_url.lower()
        text_lower = (html_text[:25000] if html_text else "").lower()

        # Parse netloc
        parsed_final = urlparse(final_lower)
        netloc = parsed_final.netloc.replace("www.", "")
        is_native_pl = netloc.endswith(".pl")

        # Country-specific semantic grounding checks
        if country_code == "PL":
            # 1. Reject foreign regional redirects for PL companies (e.g. de.elis.com/de, fr.company.fr)
            regional_indicators = ("de.", "fr.", "it.", "es.", "nl.", "cz.", "sk.", ".de/", ".fr/", "/de/", "/fr/")
            for ind in regional_indicators:
                if ind in final_lower and "polska" not in text_lower and "poland" not in text_lower:
                    return False

            # 2. Check for Polish grounding signals
            polish_grounding_terms = (
                "polska",
                "poland",
                "polish",
                "polski",
                "polskie",
                "polsku",
                "+48",
                "(48)",
                "0048",
                "nip",
                "regon",
                "krs",
                "sp. z o.o.",
                "spółka",
                "spolka",
                "kapitał zakładowy",
                "sąd rejonowy",
                "bdo",
                "ceidg",
                "kontakt",
                "o nas",
                "usługi",
                "cennik",
                "regulamin",
                "polityka prywatności",
                "dostawa",
                "koszyk",
                "zamówienie",
                "zapraszamy",
                "godziny otwarcia",
                "poniedziałek",
                "piątek",
                "zł",
                "pln",
            )
            has_polish_grounding = any(term in text_lower for term in polish_grounding_terms)
            if not has_polish_grounding and re.search(r"\b\d{2}-\d{3}\b", text_lower):
                has_polish_grounding = True

            if city:
                city_clean = cls.clean_company_brand(city).lower()
                for k, v in {
                    "ą": "a",
                    "ć": "c",
                    "ę": "e",
                    "ł": "l",
                    "ń": "n",
                    "ó": "o",
                    "ś": "s",
                    "ź": "z",
                    "ż": "z",
                }.items():
                    city_clean = city_clean.replace(k, v)
                if city_clean and (city.lower() in text_lower or city_clean in text_lower):
                    has_polish_grounding = True

            # 3. Check for foreign keywords & foreign country phone prefixes
            foreign_keywords = (
                "dubai",
                "uae",
                "united arab emirates",
                "abu dhabi",
                "saudi",
                "qatar",
                "kuwait",
                "doha",
                "london",
                "united kingdom",
                "great britain",
                "usa",
                "united states",
                "new york",
                "california",
                "florida",
                "texas",
                "canada",
                "australia",
                "deutschland",
                "germany",
                "berlin",
                "münchen",
                "munich",
                "france",
                "paris",
                "italy",
                "italia",
                "roma",
                "rome",
                "milano",
                "milan",
                "spain",
                "espana",
                "madrid",
                "barcelona",
                "singapore",
                "china",
                "india",
            )
            foreign_phone_indicators = ("+971", "+1 ", "+1-", "+1(", "+44", "+49", "+33", "+39", "+34", "+91", "+86")
            has_foreign_keywords = any(fk in text_lower for fk in foreign_keywords)
            has_foreign_phones = any(fp in text_lower for fp in foreign_phone_indicators)

            # If page mentions foreign locations/phones and has NO Polish grounding -> strictly reject!
            if (has_foreign_keywords or has_foreign_phones) and not has_polish_grounding:
                return False

            # If domain is NOT native Polish (.pl / .com.pl), e.g. .com, .net, .org, .eu, .io, .studio
            # It MUST have at least one Polish grounding signal to be attributed to a Polish entity!
            if not is_native_pl and not has_polish_grounding:
                return False

        # Clean company name
        name_clean = cls.clean_company_brand(company_name).upper()
        for k, v in {
            "Ą": "A",
            "Ć": "C",
            "Ę": "E",
            "Ł": "L",
            "Ń": "N",
            "Ó": "O",
            "Ś": "S",
            "Ź": "Z",
            "Ż": "Z",
        }.items():
            name_clean = name_clean.replace(k, v)
        words = [w.lower() for w in re.split(r"[^A-Z0-9]+", name_clean) if len(w) >= 3]

        if not words:
            return True

        full_slug = "".join(words)
        full_hyphen = "-".join(words)
        # If the domain itself directly matches the full company name (e.g. elisstudio.pl, pretiussoftware.pl)
        if full_slug in final_lower or full_hyphen in final_lower:
            return True

        # If domain is shortened/stripped (e.g. elis.com vs ELIS STUDIO):
        # Webpage content MUST contain the full brand phrase or at least 2 brand words
        if len(words) >= 2:
            full_brand_phrase = " ".join(words)
            if full_brand_phrase in text_lower or full_hyphen in text_lower or ".".join(words) in text_lower:
                return True
            matched_words = [w for w in words if w in text_lower]
            if len(matched_words) >= 2:
                return True
            # If city matches and primary word matches
            return bool(city and city.lower() in text_lower and words[0] in text_lower)

        # Single word company: must appear in body/title
        return words[0] in text_lower

    @classmethod
    async def discover_website_for_company(
        cls,
        company_name: str,
        tax_id: str | None = None,
        city: str | None = None,
        country_code: str = "PL",
        client: httpx.AsyncClient | None = None,
    ) -> str | None:
        """
        Discovers company official website via domain candidate probing and search engine fallback.
        """
        close_client = False
        if client is None:
            client = httpx.AsyncClient(timeout=3.0, follow_redirects=True)
            close_client = True

        try:
            # 1. Direct domain candidate probing (concurrent probing of top 5 candidates)
            candidates = cls.generate_domain_candidates(company_name, country_code=country_code)

            async def probe_cand(cand: str) -> str | None:
                try:
                    r = await client.get(cand, headers={"User-Agent": "Mozilla/5.0"})
                    if r.status_code < 400 and not is_aggregator_or_directory_domain(str(r.url)):
                        body_sample = r.text[:25000].lower()
                        is_parked = any(
                            park in body_sample
                            for park in (
                                "kup tę domenę",
                                "domena na sprzedaż",
                                "domain is for sale",
                                "sedoparking",
                                "afternic",
                                "dan.com",
                            )
                        )
                        if not is_parked and cls.is_candidate_content_relevant(
                            candidate_url=cand,
                            final_url=str(r.url),
                            html_text=r.text,
                            company_name=company_name,
                            city=city,
                            country_code=country_code,
                        ):
                            return str(r.url).rstrip("/")
                except Exception:
                    pass
                return None

            cand_results = await asyncio.gather(*(probe_cand(c) for c in candidates[:5]))
            for site in cand_results:
                if site:
                    return site

            # 2. Search engine discovery fallback
            ddg = await cls.search_duckduckgo_for_website(company_name, city=city, client=client)
            if ddg and not is_aggregator_or_directory_domain(ddg):
                try:
                    r = await client.get(ddg, headers={"User-Agent": "Mozilla/5.0"})
                    if r.status_code < 400 and cls.is_candidate_content_relevant(
                        candidate_url=ddg,
                        final_url=str(r.url),
                        html_text=r.text,
                        company_name=company_name,
                        city=city,
                        country_code=country_code,
                    ):
                        return str(r.url).rstrip("/")
                except Exception:
                    pass
        finally:
            if close_client:
                await client.aclose()
        return None

    @classmethod
    def generate_social_candidates(
        cls,
        company_name: str,
        city: str | None = None,
    ) -> dict[str, list[str]]:
        """
        Generates candidate handles for major social platforms (Instagram, Facebook, LinkedIn)
        based on company brand name and city variants.
        """
        name_clean = cls.clean_company_brand(company_name).upper()
        for k, v in {
            "Ą": "A",
            "Ć": "C",
            "Ę": "E",
            "Ł": "L",
            "Ń": "N",
            "Ó": "O",
            "Ś": "S",
            "Ź": "Z",
            "Ż": "Z",
        }.items():
            name_clean = name_clean.replace(k, v)

        words = [w.lower() for w in re.split(r"[^A-Z0-9]+", name_clean) if len(w) >= 2]
        if not words:
            return {"INSTAGRAM": [], "FACEBOOK": [], "LINKEDIN": []}

        slug_joined = "".join(words)
        slug_underscore = "_".join(words)
        slug_dot = ".".join(words)
        slug_hyphen = "-".join(words)

        city_variants: list[str] = []
        if city:
            c_clean = cls.clean_company_brand(city).lower()
            for k, v in {
                "ą": "a",
                "ć": "c",
                "ę": "e",
                "ł": "l",
                "ń": "n",
                "ó": "o",
                "ś": "s",
                "ź": "z",
                "ż": "z",
            }.items():
                c_clean = c_clean.replace(k, v)

            lookup_key = city.lower()
            city_variants = list(PL_CITY_VARIANTS.get(lookup_key, []))
            if not city_variants:
                city_variants = list(PL_CITY_VARIANTS.get(c_clean, []))
            if c_clean and c_clean not in city_variants:
                city_variants.append(c_clean)

        ig_handles: list[str] = []
        fb_handles: list[str] = []
        li_handles: list[str] = []

        # Instagram candidates: city abbreviations first
        for cv in city_variants:
            ig_handles.append(f"{slug_underscore}_{cv}")
            ig_handles.append(f"{slug_dot}.{cv}")
            ig_handles.append(f"{slug_joined}_{cv}")
            ig_handles.append(f"{slug_joined}{cv}")

        ig_handles.append(slug_underscore)
        ig_handles.append(slug_dot)
        ig_handles.append(slug_joined)

        # Facebook candidates
        for cv in city_variants:
            fb_handles.append(f"{slug_dot}.{cv}")
            fb_handles.append(f"{slug_hyphen}-{cv}")
            fb_handles.append(f"{slug_joined}.{cv}")
            fb_handles.append(f"{slug_joined}{cv}")

        fb_handles.append(slug_dot)
        fb_handles.append(slug_hyphen)
        fb_handles.append(slug_joined)

        # LinkedIn candidates
        li_handles.append(slug_hyphen)
        li_handles.append(slug_joined)
        for cv in city_variants:
            li_handles.append(f"{slug_hyphen}-{cv}")

        def dedupe_handles(handles: list[str]) -> list[str]:
            seen: set[str] = set()
            res: list[str] = []
            for h in handles:
                h_norm = h.strip().lower()
                if h_norm and h_norm not in seen and len(h_norm) <= 30:
                    seen.add(h_norm)
                    res.append(h_norm)
            return res

        return {
            "INSTAGRAM": dedupe_handles(ig_handles),
            "FACEBOOK": dedupe_handles(fb_handles),
            "LINKEDIN": dedupe_handles(li_handles),
        }

    @classmethod
    async def probe_social_profile(
        cls,
        platform: str,
        handle: str,
        company_name: str,
        city: str | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> dict[str, Any] | None:
        """
        Probes an individual social profile handle with bot User-Agent to inspect
        OpenGraph metadata (og:title, og:description) and verify account existence and brand correlation.
        """
        close_client = False
        if client is None:
            client = httpx.AsyncClient(timeout=3.5, follow_redirects=True)
            close_client = True

        clean_handle = handle.lstrip("@").strip().rstrip("/")
        url = ""
        if platform == "INSTAGRAM":
            url = f"https://www.instagram.com/{clean_handle}/"
        elif platform == "FACEBOOK":
            url = f"https://www.facebook.com/{clean_handle}/"
        elif platform == "LINKEDIN":
            url = f"https://www.linkedin.com/company/{clean_handle}/"
        else:
            return None

        headers = {
            "User-Agent": "facebookexternalhit/1.1 (+http://www.facebook.com/externalhit_uatext.php)",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "pl-PL,pl;q=0.9,en-US;q=0.8,en;q=0.7",
        }

        try:
            resp = await client.get(url, headers=headers)
            if resp.status_code >= 400:
                return None

            html_text = resp.text[:50000]
            m_title = re.search(r"<title>(.*?)</title>", html_text, re.IGNORECASE)
            title = html.unescape(m_title.group(1).strip()) if m_title else ""

            # Extract meta description
            desc: str | None = None
            patterns = [
                r"<meta\s+[^>]*?(?:property|name)=[\"'](?:og:)?description[\"'][^>]*?content=[\"']([^\"']+)[\"']",
                r"<meta\s+[^>]*?content=[\"']([^\"']+)[\"'][^>]*?(?:property|name)=[\"'](?:og:)?description[\"']",
            ]
            for p in patterns:
                m_desc = re.search(p, html_text, re.IGNORECASE)
                if m_desc:
                    desc = html.unescape(m_desc.group(1).strip())
                    break

            name_clean = cls.clean_company_brand(company_name).upper()
            for k, v in {
                "Ą": "A",
                "Ć": "C",
                "Ę": "E",
                "Ł": "L",
                "Ń": "N",
                "Ó": "O",
                "Ś": "S",
                "Ź": "Z",
                "Ż": "Z",
            }.items():
                name_clean = name_clean.replace(k, v)
            brand_words = [w.lower() for w in re.split(r"[^A-Z0-9]+", name_clean) if len(w) >= 3]

            city_clean = cls.clean_company_brand(city or "").lower()
            combined_context = f"{clean_handle} {title} {desc or ''}".lower()

            if platform == "INSTAGRAM":
                if title.lower() == "instagram" and not desc:
                    return None
                matches_brand = any(bw in combined_context for bw in brand_words)
                matches_city = bool(city_clean and city_clean in combined_context)
                if not (matches_brand or matches_city):
                    return None

                return {
                    "platform": "INSTAGRAM",
                    "profile_url": url,
                    "handle": f"@{clean_handle}",
                    "title": title,
                    "description": desc,
                }

            elif platform == "FACEBOOK":
                if (
                    title.lower() in ("facebook", "log in or sign up to view", "zaloguj się lub zarejestruj")
                    and not desc
                ):
                    return None
                matches_brand = any(bw in combined_context for bw in brand_words)
                matches_city = bool(city_clean and city_clean in combined_context)
                if not (matches_brand or matches_city):
                    return None

                return {
                    "platform": "FACEBOOK",
                    "profile_url": url,
                    "handle": clean_handle,
                    "title": title,
                    "description": desc,
                }

            elif platform == "LINKEDIN":
                if "linkedin" not in title.lower() or resp.status_code == 404:
                    return None
                matches_brand = any(bw in combined_context for bw in brand_words)
                if not matches_brand:
                    return None

                return {
                    "platform": "LINKEDIN",
                    "profile_url": url,
                    "handle": clean_handle,
                    "title": title,
                    "description": desc,
                }

        except Exception:
            return None
        finally:
            if close_client:
                await client.aclose()
        return None

    @classmethod
    async def discover_social_profiles_for_company(
        cls,
        company_name: str,
        city: str | None = None,
        country_code: str = "PL",
        client: httpx.AsyncClient | None = None,
    ) -> list[dict[str, Any]]:
        """
        Discovers and validates active social media profiles for a company across Instagram, Facebook, and LinkedIn.
        Runs concurrent candidate probing and cross-pollinates handles between platforms.
        """
        close_client = False
        if client is None:
            client = httpx.AsyncClient(timeout=4.0, follow_redirects=True)
            close_client = True

        try:
            candidates_by_platform = cls.generate_social_candidates(company_name, city=city)
            tasks = []

            # Prioritize top 6 candidates per platform
            for platform in ("INSTAGRAM", "FACEBOOK", "LINKEDIN"):
                for handle in candidates_by_platform.get(platform, [])[:6]:
                    tasks.append(
                        cls.probe_social_profile(
                            platform=platform,
                            handle=handle,
                            company_name=company_name,
                            city=city,
                            client=client,
                        )
                    )

            results = await asyncio.gather(*tasks, return_exceptions=True)

            discovered: list[dict[str, Any]] = []
            seen_platforms: set[str] = set()
            found_handles: dict[str, str] = {}

            for res in results:
                if isinstance(res, dict) and res.get("profile_url"):
                    plat = res["platform"]
                    if plat not in seen_platforms:
                        seen_platforms.add(plat)
                        discovered.append(res)
                        found_handles[plat] = res.get("handle", "").lstrip("@")

            # Cross-pollination between platforms:
            if "INSTAGRAM" in found_handles and "FACEBOOK" not in seen_platforms:
                ig_h = found_handles["INSTAGRAM"]
                fb_h = ig_h.replace("_", ".")
                res_fb = await cls.probe_social_profile("FACEBOOK", fb_h, company_name, city=city, client=client)
                if res_fb and res_fb.get("profile_url"):
                    seen_platforms.add("FACEBOOK")
                    discovered.append(res_fb)

            if "FACEBOOK" in found_handles and "INSTAGRAM" not in seen_platforms:
                fb_h = found_handles["FACEBOOK"]
                ig_h = fb_h.replace(".", "_")
                res_ig = await cls.probe_social_profile("INSTAGRAM", ig_h, company_name, city=city, client=client)
                if res_ig and res_ig.get("profile_url"):
                    seen_platforms.add("INSTAGRAM")
                    discovered.append(res_ig)

            return discovered
        finally:
            if close_client:
                await client.aclose()

    @staticmethod
    async def verify_domain_mx(domain: str) -> bool:
        """
        Asynchronously checks whether domain exists and resolves DNS records.
        """
        if not domain or "." not in domain:
            return False

        loop = asyncio.get_running_loop()
        try:
            await loop.getaddrinfo(domain, 80, proto=socket.IPPROTO_TCP)
            return True
        except (socket.gaierror, OSError):
            return False

    @classmethod
    async def crawl_website_for_contacts(
        cls,
        base_url: str,
        country_code: str = "PL",
        client: httpx.AsyncClient | None = None,
    ) -> dict[str, Any]:
        """
        Asynchronously crawls website homepage and key contact/legal pages to extract contacts.
        """
        import html

        parsed_base = urlparse(base_url)
        if not parsed_base.scheme:
            base_url = f"https://{base_url}"
            parsed_base = urlparse(base_url)

        domain = parsed_base.netloc.replace("www.", "")

        # Initial candidate subpaths
        subpaths: list[str] = [
            "",
            "/kontakt",
            "/kontakt/",
            "/contact",
            "/contact/",
            "/o-nas",
            "/o-nas/",
            "/o-mnie",
            "/o-mnie/",
            "/about",
            "/about/",
            "/polityka-prywatnosci",
            "/privacy-policy",
            "/regulamin",
            "/terms",
        ]

        if country_code in ("CZ", "SK"):
            subpaths.extend(["/o-nas", "/obchodni-podminky", "/ochrana-osobnich-udaju"])

        headers = {
            "User-Agent": "Mozilla/5.0 (compatible; DamData-EnrichmentBot/1.0; +https://damdata.io)",
            "Accept": "text/html,application/xhtml+xml",
        }

        emails: dict[str, dict[str, Any]] = {}
        phones: dict[str, dict[str, Any]] = {}
        socials: list[dict[str, Any]] = []
        seen_socials: set[str] = set()
        crawled_urls: set[str] = set()

        close_client = False
        if client is None:
            client = httpx.AsyncClient(timeout=4.0, follow_redirects=True, verify=True)
            close_client = True

        try:
            for path in subpaths[:8]:  # Limit crawl depth to top pages
                target_url = urljoin(base_url, path)
                if target_url in crawled_urls:
                    continue
                crawled_urls.add(target_url)

                try:
                    resp = await client.get(target_url, headers=headers)
                    if resp.status_code >= 400:
                        continue

                    # Unescape HTML entities (e.g. biuro&#064;petproject.pl -> biuro@petproject.pl)
                    html_text = html.unescape(resp.text)

                    # Cloudflare email protection de-obfuscation
                    cf_matches = re.findall(r'data-cfemail=["\']([a-fA-F0-9]+)["\']', html_text)
                    for cf in cf_matches:
                        dec = cls.decode_cloudflare_email(cf)
                        if dec:
                            res = cls.clean_and_classify_email(dec)
                            if res:
                                em, is_cust = res
                                if em not in emails:
                                    emails[em] = {
                                        "type": "EMAIL",
                                        "value": em,
                                        "label": "Główny / Biuro",
                                        "source": "WEBSITE_CRAWLER",
                                        "is_verified": is_cust,
                                        "is_primary": True,
                                        "is_custom_domain": is_cust,
                                        "confidence_score": 0.95 if is_cust else 0.80,
                                    }

                    # Mailto link extraction
                    mailto_matches = re.findall(r'href=["\']mailto:([^\s"\'?>]+)', html_text, re.IGNORECASE)
                    for raw_em in mailto_matches:
                        res = cls.clean_and_classify_email(raw_em)
                        if res:
                            em, is_cust = res
                            if em not in emails:
                                emails[em] = {
                                    "type": "EMAIL",
                                    "value": em,
                                    "label": "Główny / Biuro",
                                    "source": "WEBSITE_CRAWLER",
                                    "is_verified": is_cust,
                                    "is_primary": len(emails) == 0,
                                    "is_custom_domain": is_cust,
                                    "confidence_score": 0.95 if is_cust else 0.80,
                                }

                    # Strip script, style, svg, and comment tags
                    clean_text_html = re.sub(
                        r"<(script|style|svg|noscript)[^>]*>.*?</\1>", " ", html_text, flags=re.DOTALL | re.IGNORECASE
                    )
                    clean_text_html = re.sub(r"<!--.*?-->", " ", clean_text_html, flags=re.DOTALL)

                    # Convert HTML block boundaries into line breaks and strip tags for clean text analysis
                    plain_text = re.sub(
                        r"<(?:br\s*/?|/p|/div|/tr|/li|/h\d|/section|/article)>",
                        "\n",
                        clean_text_html,
                        flags=re.IGNORECASE,
                    )
                    plain_text = re.sub(r"<[^>]+>", " ", plain_text)
                    plain_text = html.unescape(plain_text)
                    plain_text = re.sub(r"[ \t]+", " ", plain_text)

                    # 1. Extract Emails from readable text & data attributes
                    email_matches = re.findall(
                        r"[a-zA-Z0-9_.+-]+@(?:[a-zA-Z0-9-]+\.)+[a-zA-Z]{2,24}",
                        plain_text,
                    )
                    attr_emails = re.findall(r'data-(?:email|contact)=["\']([^"\'\s>]+)', html_text, re.IGNORECASE)
                    for raw_em in email_matches + attr_emails:
                        res = cls.clean_and_classify_email(raw_em)
                        if res:
                            em, is_cust = res
                            if em not in emails:
                                if "biuro" in em or "office" in em or "kontakt" in em or "contact" in em:
                                    lbl = "Główny / Biuro"
                                elif "zarzad" in em or "prezes" in em or "ceo" in em or "founder" in em:
                                    lbl = "Zarząd / Właściciel"
                                elif "sprzedaz" in em or "sales" in em or "handlowy" in em:
                                    lbl = "Sprzedaż"
                                elif "praca" in em or "kariera" in em or "rekrutacja" in em:
                                    lbl = "Rekrutacja"
                                else:
                                    lbl = "Kontakt"

                                is_pri = (lbl == "Główny / Biuro") or len(emails) == 0
                                emails[em] = {
                                    "type": "EMAIL",
                                    "value": em,
                                    "label": lbl,
                                    "source": "WEBSITE_CRAWLER",
                                    "is_verified": is_cust,
                                    "is_primary": is_pri,
                                    "is_custom_domain": is_cust,
                                    "confidence_score": 0.95 if is_cust else 0.80,
                                }

                    # 2. Extract Direct Tel Links
                    tel_matches = re.findall(r'href=["\']tel:([^\s"\'?>]+)', clean_text_html, re.IGNORECASE)
                    for raw_ph in tel_matches:
                        res = cls.normalize_phone(raw_ph, country_code=country_code)
                        if res:
                            norm_ph, ph_type = res
                            if norm_ph not in phones:
                                phones[norm_ph] = {
                                    "type": ph_type,
                                    "value": norm_ph,
                                    "label": "Komórkowy / Sprzedaż" if ph_type == "MOBILE" else "Centrala stacjonarna",
                                    "source": "WEBSITE_CRAWLER",
                                    "is_verified": True,
                                    "is_primary": len(phones) == 0,
                                    "is_custom_domain": True,
                                    "confidence_score": 0.95,
                                }

                    # 3. Extract Phone Numbers from readable text
                    phone_matches = re.finditer(
                        r"(?:\+48\s*|\(48\)\s*)?(?:\b\d{3}[\s.-]\d{3}[\s.-]\d{3}\b|\b\d{2}[\s.-]\d{3}[\s.-]\d{2}[\s.-]\d{2}\b|\b\d{9}\b)",
                        plain_text,
                    )
                    for m in phone_matches:
                        if cls.is_phone_in_identifier_context(m.start(), m.end(), plain_text):
                            continue

                        raw_ph = m.group()
                        digits = re.sub(r"\D", "", raw_ph)
                        if digits.startswith("48") and len(digits) == 11:
                            digits = digits[2:]
                        if len(digits) == 9:
                            prefix2 = digits[:2]
                            if (
                                (prefix2 in PL_MOBILE_PREFIXES or prefix2 in PL_LANDLINE_AREA_CODES)
                                and len(set(digits)) > 3
                                and not digits.startswith(("2024", "2025", "2026"))
                            ):
                                res = cls.normalize_phone(digits, country_code=country_code)
                                if res:
                                    norm_ph, ph_type = res
                                    if norm_ph not in phones:
                                        phones[norm_ph] = {
                                            "type": ph_type,
                                            "value": norm_ph,
                                            "label": "Komórkowy / Sprzedaż"
                                            if ph_type == "MOBILE"
                                            else "Centrala stacjonarna",
                                            "source": "WEBSITE_CRAWLER",
                                            "is_verified": True,
                                            "is_primary": len(phones) == 0,
                                            "is_custom_domain": True,
                                            "confidence_score": 0.90,
                                        }

                    # 4. Extract Socials
                    extracted_socials = cls.extract_social_links(clean_text_html)
                    for plat, prof_url, hndl in extracted_socials:
                        if prof_url not in seen_socials:
                            seen_socials.add(prof_url)
                            socials.append(
                                {
                                    "platform": plat,
                                    "profile_url": prof_url,
                                    "handle": hndl,
                                }
                            )

                    # 5. Discover internal contact links from homepage
                    if path == "":
                        internal_links = re.findall(
                            r'href=["\'](?:https?://' + re.escape(domain) + r')?(/[^"\'#?]+)["\']', html_text
                        )
                        for il in internal_links:
                            lower_il = il.lower()
                            if (
                                any(k in lower_il for k in ("kontakt", "contact", "o-nas", "o-mnie", "about"))
                                and il not in subpaths
                            ):
                                subpaths.append(il)

                except (TimeoutError, httpx.HTTPError, Exception):
                    continue

        finally:
            if close_client:
                await client.aclose()

        # Sort and cap emails: primary first, custom domain first, max 6 top emails
        sorted_emails = sorted(
            emails.values(),
            key=lambda e: (
                0 if e.get("is_primary") else 1,
                0 if e.get("label") in ("Główny / Biuro", "Zarząd / Właściciel", "Sprzedaż") else 1,
                0 if e.get("is_custom_domain") else 1,
                -float(e.get("confidence_score", 0.0)),
            ),
        )

        # Sort and cap phones: mobile first, primary first, max 4 top phones
        sorted_phones = sorted(
            phones.values(),
            key=lambda p: (
                0 if p.get("is_primary") else 1,
                0 if p.get("type") == "MOBILE" else 1,
                -float(p.get("confidence_score", 0.0)),
            ),
        )

        return {
            "domain": domain,
            "website": base_url,
            "emails": sorted_emails[:6],
            "phones": sorted_phones[:4],
            "socials": socials,
        }
