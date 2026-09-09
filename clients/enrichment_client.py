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
        """Generates high-probability domain candidates based on company brand."""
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

        slug_joined = "".join(words).lower()
        slug_hyphen = "-".join(words).lower()

        tlds = (
            [".pl", ".com.pl", ".eu", ".com"] if country_code == "PL" else [f".{country_code.lower()}", ".eu", ".com"]
        )

        candidates = []
        for tld in tlds:
            candidates.append(f"https://{slug_joined}{tld}")
            if slug_hyphen != slug_joined and len(words) <= 3:
                candidates.append(f"https://{slug_hyphen}{tld}")

        return candidates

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

        ignore_domains = {
            "aleo.com",
            "rejestr.io",
            "krs-online.com.pl",
            "panoramafirm.pl",
            "pkt.pl",
            "gowork.pl",
            "bizraport.pl",
            "infoveriti.pl",
            "owg.pl",
            "ceidg.gov.pl",
            "ekrs.ms.gov.pl",
            "gov.pl",
            "stat.gov.pl",
            "facebook.com",
            "instagram.com",
            "linkedin.com",
            "youtube.com",
            "google.com",
            "wikipedia.org",
            "wyszukiwarkaregon.stat.gov.pl",
            "money.pl",
            "bankier.pl",
            "oferteo.pl",
            "allegro.pl",
            "olx.pl",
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
                    if target_domain and not any(ig in target_domain for ig in ignore_domains):
                        return f"https://{target_domain}"
        except Exception:
            pass
        finally:
            if close_client:
                await client.aclose()
        return None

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
            # 1. Direct domain candidate probing
            candidates = cls.generate_domain_candidates(company_name, country_code=country_code)
            for cand in candidates[:6]:
                try:
                    r = await client.get(cand, headers={"User-Agent": "Mozilla/5.0"})
                    if r.status_code < 400:
                        return cand
                except Exception:
                    continue

            # 2. Search engine discovery fallback
            ddg = await cls.search_duckduckgo_for_website(company_name, city=city, client=client)
            if ddg:
                return ddg
        finally:
            if close_client:
                await client.aclose()
        return None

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

                    # Text-only representation for clean email extraction (strips all tags to avoid reading href/src attributes as emails)
                    text_for_emails = re.sub(r"<[^>]+>", " ", clean_text_html)

                    # 1. Extract Emails from readable text & data attributes
                    email_matches = re.findall(
                        r"[a-zA-Z0-9_.+-]+@(?:[a-zA-Z0-9-]+\.)+[a-zA-Z]{2,24}",
                        text_for_emails,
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

                    # 3. Extract Phone Numbers from text
                    phone_candidates = re.findall(
                        r"(?:\+48\s*|\(48\)\s*)?(?:\b\d{3}[\s.-]\d{3}[\s.-]\d{3}\b|\b\d{2}[\s.-]\d{3}[\s.-]\d{2}[\s.-]\d{2}\b|\b\d{9}\b)",
                        clean_text_html,
                    )
                    for raw_ph in phone_candidates:
                        digits = re.sub(r"\D", "", raw_ph)
                        if digits.startswith("48") and len(digits) == 11:
                            digits = digits[2:]
                        if len(digits) == 9:
                            prefix2 = digits[:2]
                            if (
                                (prefix2 in PL_MOBILE_PREFIXES or prefix2 in PL_LANDLINE_AREA_CODES)
                                and len(set(digits)) > 3
                                and not digits.startswith(("2024", "2025", "2026"))
                                and not re.search(
                                    r"(?:regon|nip|krs|bdo|tax\s*id|vat\s*id)\s*[:.-]?\s*(?:PL)?\s*"
                                    + re.escape(digits),
                                    clean_text_html,
                                    re.IGNORECASE,
                                )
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

        return {
            "domain": domain,
            "website": base_url,
            "emails": list(emails.values()),
            "phones": list(phones.values()),
            "socials": socials,
        }
