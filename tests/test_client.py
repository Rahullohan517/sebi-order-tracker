from __future__ import annotations

import httpx
import pytest
import respx

from sebi_tracker.client import AJAX_URL, LISTING_URL, SebiClient
from sebi_tracker.exceptions import (
    PortalBlockedError,
    PortalHTTPError,
    PortalTimeoutError,
)


def _no_sleep(_seconds: float) -> None:
    return None


def test_fetch_pages_warmup_and_pagination_success() -> None:
    sleeps: list[float] = []

    with respx.mock(assert_all_called=True) as router:
        get_route = router.get(LISTING_URL).mock(
            return_value=httpx.Response(200, text="<html>warmup</html>")
        )
        post_route = router.post(AJAX_URL).mock(
            side_effect=[
                httpx.Response(200, text="page-1-html"),
                httpx.Response(200, text="page-2-html"),
            ]
        )

        with SebiClient(delay_seconds=2.0, sleep_fn=sleeps.append) as client:
            pages = client.fetch_pages(max_pages=2)

    assert pages == ["page-1-html", "page-2-html"]
    assert get_route.call_count == 1
    assert post_route.call_count == 2
    assert sleeps == [2.0, 2.0]
    assert b"doDirect=0" in post_route.calls[0].request.content
    assert b"doDirect=1" in post_route.calls[1].request.content


def test_403_fails_fast_without_retrying() -> None:
    with respx.mock(assert_all_called=True) as router:
        route = router.post(AJAX_URL).mock(return_value=httpx.Response(403))

        with (
            SebiClient(max_retries=3, sleep_fn=_no_sleep) as client,
            pytest.raises(PortalBlockedError, match="HTTP 403"),
        ):
            client.fetch_page(1)

    assert route.call_count == 1


def test_429_retries_with_retry_after_then_succeeds() -> None:
    sleeps: list[float] = []

    with respx.mock(assert_all_called=True) as router:
        route = router.post(AJAX_URL).mock(
            side_effect=[
                httpx.Response(429, headers={"Retry-After": "3"}),
                httpx.Response(200, text="recovered"),
            ]
        )

        with SebiClient(
            max_retries=3,
            sleep_fn=sleeps.append,
            jitter_fn=lambda _a, _b: 0.25,
        ) as client:
            body = client.fetch_page(1)

    assert body == "recovered"
    assert route.call_count == 2
    assert sleeps == [3.25]


def test_429_exhausted_raises_portal_blocked() -> None:
    with respx.mock(assert_all_called=True) as router:
        route = router.post(AJAX_URL).mock(return_value=httpx.Response(429))

        with (
            SebiClient(max_retries=3, sleep_fn=_no_sleep) as client,
            pytest.raises(PortalBlockedError, match="HTTP 429"),
        ):
            client.fetch_page(1)

    assert route.call_count == 3


def test_503_retries_then_succeeds() -> None:
    with respx.mock(assert_all_called=True) as router:
        route = router.post(AJAX_URL).mock(
            side_effect=[
                httpx.Response(503),
                httpx.Response(503),
                httpx.Response(200, text="ok-after-503"),
            ]
        )

        with SebiClient(max_retries=3, sleep_fn=_no_sleep) as client:
            body = client.fetch_page(1)

    assert body == "ok-after-503"
    assert route.call_count == 3


def test_503_exhausted_raises_portal_http_error() -> None:
    with respx.mock(assert_all_called=True) as router:
        route = router.post(AJAX_URL).mock(return_value=httpx.Response(503))

        with (
            SebiClient(max_retries=3, sleep_fn=_no_sleep) as client,
            pytest.raises(PortalHTTPError, match="HTTP 503"),
        ):
            client.fetch_page(1)

    assert route.call_count == 3


def test_connect_timeout_exhausted_raises_portal_timeout() -> None:
    with respx.mock(assert_all_called=True) as router:
        route = router.post(AJAX_URL).mock(
            side_effect=httpx.ConnectTimeout("connect timed out")
        )

        with (
            SebiClient(max_retries=3, sleep_fn=_no_sleep) as client,
            pytest.raises(PortalTimeoutError, match="Timed out"),
        ):
            client.fetch_page(1)

    assert route.call_count == 3


def test_read_timeout_exhausted_raises_portal_timeout() -> None:
    with respx.mock(assert_all_called=True) as router:
        route = router.post(AJAX_URL).mock(
            side_effect=httpx.ReadTimeout("read timed out")
        )

        with (
            SebiClient(max_retries=3, sleep_fn=_no_sleep) as client,
            pytest.raises(PortalTimeoutError, match="Timed out"),
        ):
            client.fetch_page(1)

    assert route.call_count == 3


def test_compliance_guardrails_reject_unsafe_config() -> None:
    with pytest.raises(ValueError, match="delay_seconds"):
        SebiClient(delay_seconds=0.5)

    with (
        SebiClient(sleep_fn=_no_sleep) as client,
        pytest.raises(ValueError, match="max_pages"),
    ):
        client.fetch_pages(max_pages=3)
