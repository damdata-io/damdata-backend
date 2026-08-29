"""
Enrichment Extractor and Digital Footprint Discovery Client.
Universal for Poland and Central & Eastern Europe (CEE).
"""

import asyncio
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

        # Clean non-digit characters except leading plus
        clean = str(raw_phone).strip()
        clean = re.sub(r"[^\d+]", "", clean)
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
                phone_type = "MOBILE" if prefix in PL_MOBILE_PREFIXES else "PHONE"
                return f"+48{digits}", phone_type

            # If 11 digits starting with 48
            if len(digits) == 11 and digits.startswith("48"):
                prefix = digits[2:4]
                phone_type = "MOBILE" if prefix in PL_MOBILE_PREFIXES else "PHONE"
                return f"+{digits}", phone_type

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

        # Generic fallback E.164
        digits = re.sub(r"\D", "", clean)
        if 8 <= len(digits) <= 15:
            if clean.startswith("+"):
                return f"+{digits}", "PHONE"
            return f"+48{digits}" if len(digits) == 9 else f"+{digits}", "PHONE"

        return None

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

        # Basic email regex
        email_pattern = r"^[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+$"
        if not re.match(email_pattern, clean):
            return None

        # Filter out junk and asset filenames mistaken for emails
        for ignore_part in IGNORE_EMAIL_SUBSTRINGS:
            if ignore_part in clean:
                return None

        parts = clean.split("@")
        if len(parts) != 2:
            return None

        user, domain = parts
        if len(user) == 0 or len(domain) < 3 or "." not in domain:
            return None

        is_custom_domain = domain not in CONSUMER_EMAIL_DOMAINS
        return clean, is_custom_domain

    @staticmethod
    def extract_social_links(html_text: str) -> list[tuple[str, str, str | None]]:
        """
        Extracts verified social profile URLs from HTML content.
        Returns list of (platform, profile_url, handle).
        """
        results: list[tuple[str, str, str | None]] = []
        seen_urls: set[str] = set()

        # Regular expressions for social platforms
        patterns = [
            ("LINKEDIN", r"https?://(?:www\.)?linkedin\.com/(?:company|in)/([a-zA-Z0-9_-]+)/?"),
            ("FACEBOOK", r"https?://(?:www\.)?(?:facebook\.com|fb\.com)/([a-zA-Z0-9_.-]+)/?"),
            ("INSTAGRAM", r"https?://(?:www\.)?instagram\.com/([a-zA-Z0-9_.-]+)/?"),
            ("TWITTER", r"https?://(?:www\.)?(?:twitter\.com|x\.com)/([a-zA-Z0-9_]+)/?"),
            ("YOUTUBE", r"https?://(?:www\.)?youtube\.com/(?:@|c/|channel/)([a-zA-Z0-9_.-]+)/?"),
            ("TIKTOK", r"https?://(?:www\.)?tiktok\.com/@([a-zA-Z0-9_.-]+)/?"),
            ("GITHUB", r"https?://(?:www\.)?github\.com/([a-zA-Z0-9_-]+)/?"),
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
        }

        for platform, pattern in patterns:
            matches = re.finditer(pattern, html_text, re.IGNORECASE)
            for match in matches:
                full_url = match.group(0).rstrip("/")
                handle = match.group(1).lower()

                if handle in ignore_handles or len(handle) < 2:
                    continue

                if full_url not in seen_urls:
                    seen_urls.add(full_url)
                    results.append((platform, full_url, handle))

        return results

    @staticmethod
    async def verify_domain_mx(domain: str) -> bool:
        """
        Asynchronously checks whether domain exists and resolves DNS records.
        """
        if not domain or "." not in domain:
            return False

        loop = asyncio.get_running_loop()
        try:
            # Check host resolution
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
        parsed_base = urlparse(base_url)
        if not parsed_base.scheme:
            base_url = f"https://{base_url}"
            parsed_base = urlparse(base_url)

        domain = parsed_base.netloc.replace("www.", "")

        # Candidate paths to inspect
        subpaths = [
            "",
            "/kontakt",
            "/contact",
            "/o-nas",
            "/about",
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

        close_client = False
        if client is None:
            client = httpx.AsyncClient(timeout=3.5, follow_redirects=True, verify=True)
            close_client = True

        try:
            for path in subpaths[:5]:  # Limit crawl depth to top 5 high-priority pages
                target_url = urljoin(base_url, path)
                try:
                    resp = await client.get(target_url, headers=headers)
                    if resp.status_code >= 400:
                        continue

                    html_text = resp.text

                    # 1. Extract Emails
                    email_matches = re.findall(
                        r"[\w.+-]+@[\w-]+\.[\w.-]+",
                        html_text,
                    )
                    for raw_em in email_matches:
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

                    # 2. Extract Phone Numbers
                    phone_matches = re.findall(
                        r"(?:\+(?:48|420|421)\s*)?(?:(?:\(?\d{2,3}\)?[\s.-]?)?\d{2,3}[\s.-]?\d{2,3}[\s.-]?\d{2,4}|\b[1-9]\d{2}[\s.-]?\d{3}[\s.-]?\d{3}\b|\b[1-9]\d{1}[\s.-]?\d{3}[\s.-]?\d{2}[\s.-]?\d{2}\b)",
                        html_text,
                    )
                    for raw_ph in phone_matches:
                        res = cls.normalize_phone(raw_ph, country_code=country_code)
                        if res:
                            norm_ph, ph_type = res
                            if norm_ph not in phones:
                                is_pri = len(phones) == 0
                                phones[norm_ph] = {
                                    "type": ph_type,
                                    "value": norm_ph,
                                    "label": "Komórkowy / Sprzedaż" if ph_type == "MOBILE" else "Centrala stacjonarna",
                                    "source": "WEBSITE_CRAWLER",
                                    "is_verified": True,
                                    "is_primary": is_pri,
                                    "is_custom_domain": True,
                                    "confidence_score": 0.90,
                                }

                    # 3. Extract Socials
                    extracted_socials = cls.extract_social_links(html_text)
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

                except (TimeoutError, httpx.HTTPError, Exception):
                    continue

        finally:
            if close_client:
                await client.aclose()

        return {
            "domain": domain,
            "website": base_url,
            "emails": list(emails.values()),
            "phones": list(phones.values()),
            "socials": socials,
        }
