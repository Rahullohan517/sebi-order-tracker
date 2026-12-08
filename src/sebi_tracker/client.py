from __future__ import annotations

import logging
import random
import time
from collections.abc import Callable
from typing import Self

import httpx

from sebi_tracker.exceptions import (
    PortalBlockedError,
    PortalHTTPError,
    PortalTimeoutError,
)

logger = logging.getLogger(__name__)

LISTING_URL = (
    "https://www.sebi.gov.in/sebiweb/home/HomeAction.do"
    "?doListing=yes&sid=2&ssid=9&smid=6"
)
AJAX_URL = "https://www.sebi.gov.in/sebiweb/ajax/home/getnewslistinfo.jsp"

DEFAULT_HEADERS = {
    "Origin": "https://www.sebi.gov.in",
    "Referer": LISTING_URL,
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
}

BASE_FORM_PAYLOAD = {
    "nextValue": "1",
    "next": "n",
    "search": "",
    "fromDate": "",
    "toDate": "",
    "fromYear": "",
    "toYear": "",
    "deptId": "-1",
    "sid": "2",
    "ssid": "9",
    "smid": "6",
    "ssidhidden": "9",
    "intmid": "-1",
    "sText": "Enforcement",
    "ssText": "Orders",
    "smText": "Orders of AO",
}

MAX_ALLOWED_PAGES = 2
MIN_DELAY_SECONDS = 2.0
RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}


class SebiClient:
    """Polite, resilient HTTP client for SEBI's undocumented AJAX listing endpoint."""

    def __init__(
        self,
        *,
        timeout_seconds: float = 10.0,
        max_retries: int = 3,
        delay_seconds: float = MIN_DELAY_SECONDS,
        sleep_fn: Callable[[float], None] = time.sleep,
        jitter_fn: Callable[[float, float], float] = random.uniform,
    ) -> None:
        if delay_seconds < MIN_DELAY_SECONDS:
            raise ValueError(f"delay_seconds must be at least {MIN_DELAY_SECONDS}s")

        self.max_retries = max_retries
        self.delay_seconds = delay_seconds
        self._sleep = sleep_fn
        self._jitter = jitter_fn
        self._client = httpx.Client(
            headers=DEFAULT_HEADERS,
            timeout=httpx.Timeout(timeout_seconds, connect=min(5.0, timeout_seconds)),
            follow_redirects=True,
        )

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def close(self) -> None:
        self._client.close()

    def warmup(self) -> None:
        """Issue an initial GET to establish session cookies if required by SEBI's gateway."""
        self._request_with_retry("GET", LISTING_URL)

    def fetch_page(self, page: int) -> str:
        """Fetch a 1-based page number via SEBI's 0-based doDirect POST parameter."""
        if page < 1:
            raise ValueError("page must be >= 1")

        payload = {**BASE_FORM_PAYLOAD, "doDirect": str(page - 1)}
        response = self._request_with_retry("POST", AJAX_URL, data=payload)
        return response.text

    def fetch_pages(self, max_pages: int = MAX_ALLOWED_PAGES) -> list[str]:
        """Warm up session and fetch up to 2 pages with a polite delay between requests."""
        if not 1 <= max_pages <= MAX_ALLOWED_PAGES:
            raise ValueError(f"max_pages must be between 1 and {MAX_ALLOWED_PAGES}")

        self.warmup()
        pages: list[str] = []
        for page_num in range(1, max_pages + 1):
            self._sleep(self.delay_seconds)
            pages.append(self.fetch_page(page_num))
        return pages

    def _request_with_retry(
        self,
        method: str,
        url: str,
        *,
        data: dict[str, str] | None = None,
    ) -> httpx.Response:
        last_exc: Exception | None = None

        for attempt in range(1, self.max_retries + 1):
            try:
                response = self._client.request(method, url, data=data)
            except (httpx.ConnectTimeout, httpx.ReadTimeout, httpx.PoolTimeout) as exc:
                last_exc = exc
                if attempt == self.max_retries:
                    raise PortalTimeoutError(
                        f"Timed out after {self.max_retries} attempts on {method} {url}"
                    ) from exc
                self._backoff(attempt)
                continue
            except httpx.RequestError as exc:
                raise PortalHTTPError(f"Network error on {method} {url}: {exc}") from exc

            if response.status_code == 200:
                return response

            if response.status_code in (401, 403):
                raise PortalBlockedError(
                    f"Access blocked with HTTP {response.status_code} on {url}"
                )

            if response.status_code in RETRYABLE_STATUS_CODES:
                if attempt == self.max_retries:
                    if response.status_code == 429:
                        raise PortalBlockedError(
                            f"Rate limited (HTTP 429) after {self.max_retries} attempts"
                        )
                    raise PortalHTTPError(
                        f"Server error HTTP {response.status_code} after {self.max_retries} attempts"
                    )
                retry_after = self._parse_retry_after(response.headers.get("Retry-After"))
                self._backoff(attempt, override_seconds=retry_after)
                continue

            raise PortalHTTPError(f"Unexpected HTTP {response.status_code} on {url}")

        raise PortalTimeoutError(f"Request failed after {self.max_retries} attempts") from last_exc

    def _backoff(self, attempt: int, *, override_seconds: float | None = None) -> None:
        base_delay = override_seconds if override_seconds is not None else float(2 ** (attempt - 1))
        wait = base_delay + self._jitter(0.1, 0.5)
        logger.warning("Retrying SEBI request (attempt %d) after %.2fs", attempt, wait)
        self._sleep(wait)

    @staticmethod
    def _parse_retry_after(header_value: str | None) -> float | None:
        if not header_value:
            return None
        try:
            seconds = float(header_value)
            return max(0.0, min(seconds, 30.0))
        except ValueError:
            return None
