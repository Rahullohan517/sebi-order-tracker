from __future__ import annotations

import io
import json
import logging
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
from botocore.exceptions import ClientError

from sebi_tracker.client import AJAX_URL, LISTING_URL, SebiClient
from sebi_tracker.config import Settings
from sebi_tracker.exceptions import SebiTrackerError
from sebi_tracker.handler import run_tracker
from sebi_tracker.models import OrderRecord
from sebi_tracker.notifier import WebhookNotifier
from sebi_tracker.storage import LocalJsonStateStore, S3StateStore

FIXTURES_DIR = Path(__file__).parent / "fixtures"
VALID_HTML = (FIXTURES_DIR / "valid_page.html").read_text(encoding="utf-8")


class FakeNotifier:
    def __init__(self, *, should_fail: bool = False) -> None:
        self.should_fail = should_fail
        self.batches: list[list[OrderRecord]] = []

    def notify(self, orders: list[OrderRecord]) -> int:
        if self.should_fail:
            raise SebiTrackerError("Simulated webhook failure")
        self.batches.append(orders)
        return len(orders)


class FakeS3Client:
    def __init__(self, *, error_code: str | None = None) -> None:
        self.objects: dict[tuple[str, str], bytes] = {}
        self.error_code = error_code

    def get_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:
        if self.error_code:
            raise ClientError({"Error": {"Code": self.error_code}}, "GetObject")
        data = self.objects.get((Bucket, Key))
        if data is None:
            raise ClientError({"Error": {"Code": "NoSuchKey"}}, "GetObject")
        return {"Body": io.BytesIO(data)}

    def put_object(self, *, Bucket: str, Key: str, Body: bytes, ContentType: str) -> None:
        assert ContentType == "application/json"
        self.objects[(Bucket, Key)] = Body


class FakeSSMClient:
    def __init__(self, secret_url: str) -> None:
        self.secret_url = secret_url
        self.call_count = 0

    def get_parameter(self, *, Name: str, WithDecryption: bool) -> dict[str, Any]:
        assert WithDecryption is True
        self.call_count += 1
        return {"Parameter": {"Name": Name, "Value": self.secret_url}}


def test_end_to_end_idempotency_and_cross_page_dedup(tmp_path: Path) -> None:
    store = LocalJsonStateStore(tmp_path / "seen_ids.json")
    notifier = FakeNotifier()
    settings = Settings(max_pages=2, delay_seconds=2.0)

    with respx.mock() as router:
        router.get(LISTING_URL).mock(return_value=httpx.Response(200, text="<html>ok</html>"))
        # Both pages return the same 3 orders to test cross-page deduplication
        router.post(AJAX_URL).mock(return_value=httpx.Response(200, text=VALID_HTML))

        with SebiClient(sleep_fn=lambda _: None) as client:
            first_run = run_tracker(settings, client=client, store=store, notifier=notifier)
            second_run = run_tracker(settings, client=client, store=store, notifier=notifier)

    assert first_run["orders_parsed"] == 3
    assert first_run["new_orders_count"] == 3
    assert first_run["state_updated"] is True
    assert len(notifier.batches) == 1
    assert len(store.load_seen_ids()) == 3

    # Second run sees the exact same orders -> 0 new alerts, no state rewrite
    assert second_run["new_orders_count"] == 0
    assert second_run["state_updated"] is False
    assert len(notifier.batches) == 1


def test_failed_notifier_does_not_mark_orders_as_seen(tmp_path: Path) -> None:
    store = LocalJsonStateStore(tmp_path / "seen_ids.json")
    failing_notifier = FakeNotifier(should_fail=True)
    settings = Settings(max_pages=1, delay_seconds=2.0)

    with respx.mock() as router:
        router.get(LISTING_URL).mock(return_value=httpx.Response(200, text="<html>ok</html>"))
        router.post(AJAX_URL).mock(return_value=httpx.Response(200, text=VALID_HTML))

        with (
            SebiClient(sleep_fn=lambda _: None) as client,
            pytest.raises(SebiTrackerError, match="Simulated webhook failure"),
        ):
            run_tracker(settings, client=client, store=store, notifier=failing_notifier)

    assert store.load_seen_ids() == set()


def test_s3_state_store_handles_first_run_and_propagates_access_denied() -> None:
    fake_s3 = FakeS3Client()
    store = S3StateStore(bucket="test-bucket", key="state/seen.json", s3_client=fake_s3)

    assert store.load_seen_ids() == set()
    store.save_seen_ids({"bbb", "aaa"})
    assert store.load_seen_ids() == {"aaa", "bbb"}

    saved_json = json.loads(fake_s3.objects[("test-bucket", "state/seen.json")].decode("utf-8"))
    assert saved_json["seen_ids"] == ["aaa", "bbb"]

    denied_store = S3StateStore(
        bucket="test-bucket",
        s3_client=FakeS3Client(error_code="AccessDenied"),
    )
    with pytest.raises(ClientError):
        denied_store.load_seen_ids()


def test_webhook_notifier_reads_ssm_once_and_never_logs_secret(
    caplog: pytest.LogCaptureFixture,
) -> None:
    secret_url = "https://hooks.example.test/services/SUPER-SECRET-TOKEN-123"
    fake_ssm = FakeSSMClient(secret_url)
    notifier = WebhookNotifier("/sebi-tracker/webhook", ssm_client=fake_ssm)

    order = OrderRecord(
        published_date="2026-12-07",
        title="Sample Adjudication Order",
        order_type="Orders of AO",
        source_url="https://www.sebi.gov.in/enforcement/orders/dec-2026/sample_1.html",
    )

    with (
        caplog.at_level(logging.INFO),
        respx.mock(assert_all_called=True) as router,
    ):
        route = router.post(secret_url).mock(return_value=httpx.Response(204))
        assert notifier.notify([order]) == 1
        assert notifier.notify([order]) == 1

    assert route.call_count == 2
    assert fake_ssm.call_count == 1  # Cached after first SSM lookup
    assert "SUPER-SECRET-TOKEN-123" not in caplog.text
