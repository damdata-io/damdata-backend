import os
import time
from datetime import date, datetime
from typing import Generator, Optional, Dict, Any, List
import httpx
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_exception_type
from dotenv import load_dotenv

from models import CeidgRawCompany

load_dotenv()

CEIDG_API_TOKEN = os.getenv("CEIDG_API_TOKEN")
CEIDG_API_URL = "https://dane.biznes.gov.pl/api/ceidg/v3/firmy"

# Custom exception for rate limit to trigger tenacity retry
class RateLimitException(Exception):
    """Raised when CEIDG API returns 429 Too Many Requests."""
    pass


class CeidgClient:
    """
    Robust client for querying the official Polish CEIDG API v3.
    Handles authentication, pagination, rate limiting with exponential backoff, and validation.
    """

    def __init__(self, token: Optional[str] = None, timeout: float = 30.0):
        self.token = token or CEIDG_API_TOKEN
        if not self.token:
            raise ValueError("Missing CEIDG_API_TOKEN! Set it in your .env file.")
        
        self.timeout = timeout
        self.headers = {
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/json"
        }

    @retry(
        retry=retry_if_exception_type((RateLimitException, httpx.NetworkError, httpx.TimeoutException)),
        wait=wait_exponential(multiplier=1.5, min=2, max=30),
        stop=stop_after_attempt(5),
        reraise=True
    )
    def _fetch_page(self, client: httpx.Client, params: Dict[str, Any]) -> Dict[str, Any]:
        """
        Fetches a single page from CEIDG API with automatic retry on 429 and network failures.
        """
        response = client.get(CEIDG_API_URL, headers=self.headers, params=params, timeout=self.timeout)

        if response.status_code == 429:
            print("⏳ [Rate Limit] CEIDG API 429 received. Backing off with Tenacity...")
            raise RateLimitException("CEIDG API Rate Limit exceeded.")

        if response.status_code != 200:
            print(f"❌ [API Error] Status {response.status_code}: {response.text}")
            response.raise_for_status()

        return response.json()

    def get_new_companies(
        self,
        date_from: Optional[date] = None,
        date_to: Optional[date] = None,
        status: str = "AKTYWNY",
        page_size: int = 25,
        max_pages: Optional[int] = None,
        delay_between_requests: float = 0.3
    ) -> Generator[List[CeidgRawCompany], None, None]:
        """
        Paginates through CEIDG API to fetch companies registered or updated within a given date range.
        Yields batches of validated CeidgRawCompany models page by page.
        """
        params: Dict[str, Any] = {
            "limit": page_size,
            "status": status
        }

        # Date filtering (CEIDG API v3 accepts dataOd and dataDo)
        if date_from:
            params["dataOd"] = date_from.strftime("%Y-%m-%d")
        if date_to:
            params["dataDo"] = date_to.strftime("%Y-%m-%d")

        current_page = 1
        total_fetched = 0

        with httpx.Client(timeout=self.timeout) as client:
            while True:
                if max_pages and current_page > max_pages:
                    print(f"🏁 Reached maximum page limit ({max_pages}). Stopping pagination.")
                    break

                page_params = {**params, "page": current_page}
                print(f"📡 Querying CEIDG API [Page {current_page}] (dataOd: {params.get('dataOd', 'ALL')})...")

                try:
                    data = self._fetch_page(client, page_params)
                except Exception as e:
                    print(f"🛑 Failed to fetch page {current_page} after retries: {e}")
                    break

                raw_items = data.get("firmy", [])
                if not raw_items:
                    print(f"✅ No more records found. Finished pagination on page {current_page}.")
                    break

                # Validate records with Pydantic
                validated_batch: List[CeidgRawCompany] = []
                for item in raw_items:
                    try:
                        validated_batch.append(CeidgRawCompany(**item))
                    except Exception as val_err:
                        print(f"⚠️ Validation warning for record {item.get('id')}: {val_err}")

                total_fetched += len(validated_batch)
                print(f"📥 Page {current_page}: Received {len(validated_batch)} valid records. Total so far: {total_fetched}")

                yield validated_batch

                # If returned less than page_size, this is the last page
                if len(raw_items) < page_size:
                    print(f"✅ Last page reached ({len(raw_items)} < {page_size}).")
                    break

                current_page += 1

                # Polite delay between requests to prevent hitting rate limits
                if delay_between_requests > 0:
                    time.sleep(delay_between_requests)


if __name__ == "__main__":
    # Quick test of the client
    client = CeidgClient()
    print("Testing CEIDG client (fetching 1 page)...")
    for batch in client.get_new_companies(page_size=5, max_pages=1):
        for comp in batch:
            owner = comp.wlasciciel.imie + " " + comp.wlasciciel.nazwisko if comp.wlasciciel else "Brak"
            print(f"-> {comp.nazwa} | NIP: {comp.wlasciciel.nip if comp.wlasciciel else 'N/A'} | Owner: {owner}")
