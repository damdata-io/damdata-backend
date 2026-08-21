import os
import time
from datetime import date, datetime, timedelta
from typing import Generator, Optional, Dict, Any, List, Set
import httpx
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_exception_type
from dotenv import load_dotenv

from models import KrsRawOdpis

load_dotenv()

KRS_DEFAULT_API_URL = "https://api-krs.ms.gov.pl/api/krs"
KRS_API_URL = os.getenv("KRS_API_URL", KRS_DEFAULT_API_URL).rstrip("/")
KRS_API_TOKEN = os.getenv("KRS_API_TOKEN")


class KrsRateLimitException(Exception):
    """Raised when KRS API returns 429 Too Many Requests."""
    pass


class KrsClient:
    """
    Robust client for querying the official Polish National Court Register (KRS) API.
    Handles rate limiting, exponential backoff, hourly change bulletin queries,
    and single company record (OdpisAktualny) retrieval.
    """

    def __init__(
        self,
        api_url: Optional[str] = None,
        token: Optional[str] = None,
        timeout: float = 30.0
    ):
        self.api_url = (api_url or KRS_API_URL).rstrip("/")
        # Base domain/prefix for services like BiuletynGodzinowy
        if "/api/krs" in self.api_url.lower():
            self.base_api_url = self.api_url[:self.api_url.lower().rfind("/api/krs") + 4]
        else:
            self.base_api_url = self.api_url

        self.token = token or KRS_API_TOKEN
        self.timeout = timeout
        self.headers = {
            "Accept": "application/json",
            "User-Agent": "DamData-KrsClient/1.0"
        }
        if self.token:
            self.headers["Authorization"] = f"Bearer {self.token}"

    @retry(
        retry=retry_if_exception_type((KrsRateLimitException, httpx.NetworkError, httpx.TimeoutException)),
        wait=wait_exponential(multiplier=1.5, min=2, max=30),
        stop=stop_after_attempt(5),
        reraise=True
    )
    def _fetch_json(self, client: httpx.Client, url: str, params: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
        """
        Executes HTTP GET request with automatic retry on 429 and network errors.
        Returns JSON dictionary on 200, None on 404, or raises for other HTTP errors.
        """
        response = client.get(url, headers=self.headers, params=params, timeout=self.timeout)

        if response.status_code == 429:
            print("⏳ [Rate Limit] KRS API 429 received. Backing off with Tenacity...")
            raise KrsRateLimitException("KRS API Rate Limit exceeded.")

        if response.status_code in (204, 404):
            return None

        if response.status_code != 200:
            print(f"❌ [KRS API Error] Status {response.status_code} for {url}: {response.text}")
            response.raise_for_status()

        if not response.content:
            return None

        return response.json()

    def get_odpis_aktualny(self, krs: str, register: str = "P") -> Optional[KrsRawOdpis]:
        """
        Fetches current official registration entry (OdpisAktualny) for a given KRS number.
        Returns validated KrsRawOdpis model or None if entity not found.
        """
        clean_krs = str(krs).strip().zfill(10)
        url = f"{self.api_url}/OdpisAktualny/{clean_krs}"
        params = {"rejestr": register, "format": "json"}

        with httpx.Client(timeout=self.timeout) as client:
            data = self._fetch_json(client, url, params)
            if not data or "odpis" not in data:
                return None
            return KrsRawOdpis(**data["odpis"])

    def get_odpis_pelny(self, krs: str, register: str = "P") -> Optional[KrsRawOdpis]:
        """
        Fetches full historical registration entry (OdpisPelny) for a given KRS number.
        """
        clean_krs = str(krs).strip().zfill(10)
        url = f"{self.api_url}/OdpisPelny/{clean_krs}"
        params = {"rejestr": register, "format": "json"}

        with httpx.Client(timeout=self.timeout) as client:
            data = self._fetch_json(client, url, params)
            if not data or "odpis" not in data:
                return None
            return KrsRawOdpis(**data["odpis"])

    def get_bulletin_changed_krs(
        self,
        date_val: date,
        hour_from: int = 0,
        hour_to: int = 23
    ) -> List[str]:
        """
        Queries the official Hourly Bulletin (BiuletynGodzinowy) for a specific date and hour range.
        Returns a list of unique 10-digit zero-padded KRS numbers that had changes or new entries.
        """
        date_str = date_val.strftime("%Y-%m-%d")
        url = f"{self.base_api_url}/Krs/BiuletynGodzinowy/{date_str}"
        params = {
            "godzinaOd": f"{hour_from:02d}",
            "godzinaDo": f"{hour_to:02d}"
        }

        with httpx.Client(timeout=self.timeout) as client:
            data = self._fetch_json(client, url, params)
            if not data or not isinstance(data, list):
                return []

            # Deduplicate while preserving order and formatting with 10 digits
            seen: Set[str] = set()
            krs_list: List[str] = []
            for item in data:
                if item is not None:
                    krs_padded = str(item).strip().zfill(10)
                    if krs_padded not in seen:
                        seen.add(krs_padded)
                        krs_list.append(krs_padded)

            return krs_list

    def get_changed_companies(
        self,
        date_from: date,
        date_to: date,
        filter_sp_z_oo: bool = True,
        batch_size: int = 25,
        delay_between_requests: float = 0.15
    ) -> Generator[List[KrsRawOdpis], None, None]:
        """
        Iterates over the date range, finds changed KRS entries via BiuletynGodzinowy,
        fetches OdpisAktualny for each, optionally filters for sp. z o.o.,
        and yields validated batches of KrsRawOdpis models.
        """
        current_date = date_from
        one_day = timedelta(days=1)

        while current_date <= date_to:
            print(f"📡 Querying KRS Hourly Bulletin for date: {current_date}...")
            krs_numbers = self.get_bulletin_changed_krs(current_date, hour_from=0, hour_to=23)
            print(f"📋 Found {len(krs_numbers)} changed KRS entries on {current_date}.")

            batch: List[KrsRawOdpis] = []
            for i, krs in enumerate(krs_numbers, 1):
                try:
                    odpis = self.get_odpis_aktualny(krs, register="P")
                    if odpis and odpis.dane and odpis.dane.dzial1 and odpis.dane.dzial1.danePodmiotu:
                        forma = (odpis.dane.dzial1.danePodmiotu.formaPrawna or "").upper()

                        # Filter for Sp. z o.o. if required
                        if filter_sp_z_oo:
                            if "OGRANICZONĄ" not in forma and forma != "SPÓŁKA Z OGRANICZONĄ ODPOWIEDZIALNOŚCIĄ":
                                continue

                        batch.append(odpis)

                        if len(batch) >= batch_size:
                            yield batch
                            batch = []

                except Exception as e:
                    print(f"⚠️ Error fetching KRS {krs}: {e}")

                if delay_between_requests > 0:
                    time.sleep(delay_between_requests)

            if batch:
                yield batch

            current_date += one_day


if __name__ == "__main__":
    # Test client with a known sample KRS
    client = KrsClient()
    test_krs = "0000001721"
    print(f"Testing KRS client for KRS {test_krs}...")
    odpis = client.get_odpis_aktualny(test_krs)
    if odpis and odpis.dane and odpis.dane.dzial1 and odpis.dane.dzial1.danePodmiotu:
        dp = odpis.dane.dzial1.danePodmiotu
        print(f"✅ Found: {dp.nazwa}")
        print(f"   Forma prawna: {dp.formaPrawna}")
        print(f"   NIP: {dp.identyfikatory.nip if dp.identyfikatory else 'N/A'}")
        print(f"   REGON: {dp.identyfikatory.regon if dp.identyfikatory else 'N/A'}")
    else:
        print("❌ Record not found or error occurred.")
