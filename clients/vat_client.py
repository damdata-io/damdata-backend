from datetime import date

import httpx
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from models.vat import MfVatSubjectRaw

MF_API_URL = "https://wl-api.mf.gov.pl/api/search"


class MfRateLimitException(Exception):
    """Raised when MF API returns 429 Too Many Requests."""


class VatWhitelistClient:
    """
    Client for the Polish Ministry of Finance (MF) VAT White List API.
    Supports single and batch (up to 30 NIPs) queries with automatic retries and rate limit handling.
    """

    def __init__(self, timeout: float = 30.0):
        self.timeout = timeout
        self.headers = {"Accept": "application/json", "User-Agent": "DamData-VatEnricher/1.0"}

    @retry(
        retry=retry_if_exception_type((MfRateLimitException, httpx.NetworkError, httpx.TimeoutException)),
        wait=wait_exponential(multiplier=2, min=2, max=60),
        stop=stop_after_attempt(5),
        reraise=True,
    )
    def check_nips_batch(
        self, nips: list[str], check_date: date | None = None
    ) -> tuple[dict[str, MfVatSubjectRaw], str | None]:
        """
        Queries up to 30 NIPs simultaneously using the batch endpoint.
        Returns a mapping of NIP -> MfVatSubjectRaw and the MF requestId.
        """
        if not nips:
            return {}, None

        # Clean NIPs (digits only, max 30)
        clean_nips = [nip.replace("-", "").strip() for nip in nips[:30] if nip]
        nips_param = ",".join(clean_nips)
        d_str = (check_date or date.today()).strftime("%Y-%m-%d")

        url = f"{MF_API_URL}/nips/{nips_param}"
        params = {"date": d_str}

        with httpx.Client(timeout=self.timeout) as client:
            response = client.get(url, headers=self.headers, params=params)

            if response.status_code == 429:
                print("⏳ [MF API] Rate limit reached (429). Backing off with Tenacity...")
                raise MfRateLimitException("MF White List Rate Limit exceeded.")

            if response.status_code != 200:
                print(f"⚠️ [MF API Error {response.status_code}]: {response.text}")
                response.raise_for_status()

            data = response.json()
            result = data.get("result", {})
            request_id = result.get("requestId")
            subjects = result.get("subjects", [])

            nip_map: dict[str, MfVatSubjectRaw] = {}
            for item in subjects:
                subj = MfVatSubjectRaw(**item)
                if subj.nip:
                    nip_map[subj.nip] = subj

            return nip_map, request_id

    def check_single_nip(self, nip: str, check_date: date | None = None) -> tuple[MfVatSubjectRaw | None, str | None]:
        """Fallback single NIP query."""
        clean_nip = nip.replace("-", "").strip()
        d_str = (check_date or date.today()).strftime("%Y-%m-%d")
        url = f"{MF_API_URL}/nip/{clean_nip}"
        params = {"date": d_str}

        with httpx.Client(timeout=self.timeout) as client:
            response = client.get(url, headers=self.headers, params=params)
            if response.status_code == 429:
                raise MfRateLimitException("MF White List Rate Limit exceeded.")
            if response.status_code != 200:
                return None, None

            data = response.json()
            result = data.get("result", {})
            request_id = result.get("requestId")
            subject_data = result.get("subject")
            if subject_data:
                return MfVatSubjectRaw(**subject_data), request_id
            return None, request_id

    def check_single_regon(
        self, regon: str, check_date: date | None = None
    ) -> tuple[MfVatSubjectRaw | None, str | None]:
        """Queries single entity by 9-digit or 14-digit REGON."""
        clean_regon = regon.replace("-", "").strip()
        d_str = (check_date or date.today()).strftime("%Y-%m-%d")
        url = f"{MF_API_URL}/regon/{clean_regon}"
        params = {"date": d_str}

        with httpx.Client(timeout=self.timeout) as client:
            response = client.get(url, headers=self.headers, params=params)
            if response.status_code == 429:
                raise MfRateLimitException("MF White List Rate Limit exceeded.")
            if response.status_code != 200:
                return None, None

            data = response.json()
            result = data.get("result", {})
            request_id = result.get("requestId")
            subject_data = result.get("subject")
            if subject_data:
                return MfVatSubjectRaw(**subject_data), request_id
            return None, request_id
