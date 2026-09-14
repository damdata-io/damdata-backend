import os
import time
from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from typing import Any

import httpx
from dotenv import load_dotenv
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from models.ceidg import CeidgRawCompany

load_dotenv()

CEIDG_API_TOKEN = os.getenv("CEIDG_API_TOKEN")
CEIDG_API_URL = "https://dane.biznes.gov.pl/api/ceidg/v3/firmy"


class CeidgRateLimitException(Exception):
    """Raised when CEIDG API returns 429 Too Many Requests."""


# Backward compatibility alias
RateLimitException = CeidgRateLimitException


class CeidgClient:
    """
    Robust client for querying the official Polish CEIDG API v3.
    Handles authentication, pagination, rate limiting with exponential backoff, and validation.
    """

    def __init__(self, token: str | None = None, timeout: float = 30.0):
        self.token = token or CEIDG_API_TOKEN
        if not self.token:
            raise ValueError("Missing CEIDG_API_TOKEN! Set it in your .env file.")

        self.timeout = timeout
        self.headers = {"Authorization": f"Bearer {self.token}", "Accept": "application/json"}

    @retry(
        retry=retry_if_exception_type((CeidgRateLimitException, httpx.NetworkError, httpx.TimeoutException)),
        wait=wait_exponential(multiplier=1.5, min=2, max=30),
        stop=stop_after_attempt(5),
        reraise=True,
    )
    def _fetch_page(self, client: httpx.Client, params: dict[str, Any]) -> dict[str, Any]:
        """
        Fetches a single page from CEIDG API with automatic retry on 429 and network failures.
        """
        response = client.get(CEIDG_API_URL, headers=self.headers, params=params, timeout=self.timeout)

        if response.status_code == 429:
            print("⏳ [Rate Limit] CEIDG API 429 received. Backing off with Tenacity...")
            raise CeidgRateLimitException("CEIDG API Rate Limit exceeded.")

        if response.status_code == 204:
            return {"firmy": []}

        if response.status_code != 200:
            print(f"❌ [API Error] Status {response.status_code}: {response.text}")
            response.raise_for_status()

        if not response.content:
            return {"firmy": []}

        return response.json()

    @retry(
        retry=retry_if_exception_type((CeidgRateLimitException, httpx.NetworkError, httpx.TimeoutException)),
        wait=wait_exponential(multiplier=1.5, min=2, max=30),
        stop=stop_after_attempt(4),
        reraise=True,
    )
    def get_company_detail(self, client: httpx.Client, company_id: str) -> dict[str, Any] | None:
        """
        Fetches full company details including all PKD codes from /api/ceidg/v3/firma/{id}.
        """
        url = f"https://dane.biznes.gov.pl/api/ceidg/v3/firma/{company_id}"
        try:
            resp = client.get(url, headers=self.headers, timeout=self.timeout)
            if resp.status_code == 429:
                print(
                    f"⏳ [Rate Limit] CEIDG detail 429 received for company {company_id}. Backing off with Tenacity..."
                )
                raise CeidgRateLimitException(f"CEIDG detail rate limit exceeded for {company_id}")

            if resp.status_code == 200 and resp.content:
                data = resp.json()
                firma = data.get("firma")
                if isinstance(firma, list) and firma:
                    return firma[0]
                if isinstance(firma, dict):
                    return firma
                return data

            if resp.status_code in (204, 404):
                return None

            if resp.status_code >= 500:
                print(f"❌ [CEIDG Detail Server Error] Status {resp.status_code} for {company_id}")
                resp.raise_for_status()

            return None
        except (CeidgRateLimitException, httpx.NetworkError, httpx.TimeoutException):
            raise
        except Exception as e:
            print(f"⚠️ [CEIDG Detail Error] Unexpected error for {company_id}: {e}")
            return None

    def get_company_by_nip(self, nip: str) -> CeidgRawCompany | None:
        """
        Fetches a single company directly by NIP from CEIDG API v3.
        Returns validated CeidgRawCompany with full details (including PKD) or None.
        """
        clean_nip = nip.replace("-", "").strip()
        if not clean_nip:
            return None
        with httpx.Client(timeout=self.timeout) as client:
            try:
                data = self._fetch_page(client, {"nip": clean_nip})
                raw_items = data.get("firmy", [])
                if not raw_items:
                    return None
                item = raw_items[0]
                if item.get("id"):
                    try:
                        detail = self.get_company_detail(client, item.get("id"))
                        if detail:
                            item = detail
                    except Exception as det_err:
                        print(f"⚠️ [CEIDG Detail Warning] Failed to fetch full detail for NIP {clean_nip}: {det_err}")
                return CeidgRawCompany(**item)
            except Exception as e:
                print(f"⚠️ [CEIDG Live Lookup Error] for NIP {clean_nip}: {e}")
                return None

    def get_company_by_regon(self, regon: str) -> CeidgRawCompany | None:
        """
        Fetches a single company directly by REGON (9 or 14 digits) from CEIDG API v3.
        Returns validated CeidgRawCompany with full details or None.
        """
        clean_regon = regon.replace("-", "").strip()
        if not clean_regon:
            return None
        with httpx.Client(timeout=self.timeout) as client:
            try:
                data = self._fetch_page(client, {"regon": clean_regon})
                raw_items = data.get("firmy", [])
                if not raw_items:
                    return None
                item = raw_items[0]
                if item.get("id"):
                    try:
                        detail = self.get_company_detail(client, item.get("id"))
                        if detail:
                            item = detail
                    except Exception as det_err:
                        print(
                            f"⚠️ [CEIDG Detail Warning] Failed to fetch full detail for REGON {clean_regon}: {det_err}"
                        )
                return CeidgRawCompany(**item)
            except Exception as e:
                print(f"⚠️ [CEIDG Live Lookup Error] for REGON {clean_regon}: {e}")
                return None

    def get_new_companies(
        self,
        date_from: date | None = None,
        date_to: date | None = None,
        status: str = "AKTYWNY",
        page_size: int = 25,
        max_pages: int | None = None,
        delay_between_requests: float = 0.3,
        fetch_details: bool = True,
    ) -> Generator[list[CeidgRawCompany], None, None]:
        """
        Paginates through CEIDG API to fetch companies registered or updated within a given date range.
        Yields batches of validated CeidgRawCompany models page by page.
        """
        params: dict[str, Any] = {"limit": page_size, "status": status}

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

                # Fetch full company details concurrently to extract true PKD codes
                if fetch_details and raw_items:
                    detailed_items = []
                    with ThreadPoolExecutor(max_workers=10) as executor:
                        future_to_item = {
                            executor.submit(self.get_company_detail, client, item.get("id")): item
                            for item in raw_items
                            if item.get("id")
                        }
                        for future in future_to_item:
                            orig_item = future_to_item[future]
                            try:
                                detail = future.result()
                                detailed_items.append(detail if detail else orig_item)
                            except Exception:
                                detailed_items.append(orig_item)
                    items_to_validate = detailed_items
                else:
                    items_to_validate = raw_items

                # Validate records with Pydantic
                validated_batch: list[CeidgRawCompany] = []
                for item in items_to_validate:
                    try:
                        validated_batch.append(CeidgRawCompany(**item))
                    except Exception as val_err:
                        print(f"⚠️ Validation warning for record {item.get('id')}: {val_err}")

                total_fetched += len(validated_batch)
                print(
                    f"📥 Page {current_page}: Received {len(validated_batch)} valid records. Total so far: {total_fetched}"
                )

                yield validated_batch

                # If returned less than page_size, this is the last page
                if len(raw_items) < page_size:
                    print(f"✅ Last page reached ({len(raw_items)} < {page_size}).")
                    break

                current_page += 1

                # Polite delay between requests to prevent hitting rate limits
                if delay_between_requests > 0:
                    time.sleep(delay_between_requests)
