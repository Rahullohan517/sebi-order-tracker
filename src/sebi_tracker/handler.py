from __future__ import annotations

import json
import logging
import time
from datetime import UTC, datetime
from typing import Any

from sebi_tracker.client import SebiClient
from sebi_tracker.config import Settings
from sebi_tracker.models import OrderRecord
from sebi_tracker.notifier import Notifier, build_notifier
from sebi_tracker.parser import parse_orders_html
from sebi_tracker.storage import StateStore, build_state_store

_STANDARD_LOG_ATTRS = frozenset(
    logging.LogRecord("", 0, "", 0, "", (), None).__dict__.keys()
)


class JsonFormatter(logging.Formatter):
    """Formats log records as single-line JSON for CloudWatch Logs Insights."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for key, value in record.__dict__.items():
            if key not in _STANDARD_LOG_ATTRS and not key.startswith("_"):
                payload[key] = value
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def configure_logging(level: int = logging.INFO) -> None:
    root = logging.getLogger()
    root.setLevel(level)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    if not root.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(JsonFormatter())
        root.addHandler(handler)
    else:
        for handler in root.handlers:
            handler.setFormatter(JsonFormatter())


logger = logging.getLogger(__name__)


def _deduplicate_orders(orders: list[OrderRecord]) -> list[OrderRecord]:
    unique: list[OrderRecord] = []
    seen_in_run: set[str] = set()
    for order in orders:
        if order.order_id not in seen_in_run:
            seen_in_run.add(order.order_id)
            unique.append(order)
    return unique


def run_tracker(
    settings: Settings,
    *,
    client: SebiClient | None = None,
    store: StateStore | None = None,
    notifier: Notifier | None = None,
    request_id: str = "local",
) -> dict[str, Any]:
    """Execute one poll-parse-diff-notify cycle."""
    started = time.monotonic()
    active_store = store or build_state_store(settings)
    active_notifier = notifier or build_notifier(settings)

    if client is not None:
        raw_pages = client.fetch_pages(max_pages=settings.max_pages)
    else:
        with SebiClient(
            timeout_seconds=settings.timeout_seconds,
            delay_seconds=settings.delay_seconds,
        ) as owned_client:
            raw_pages = owned_client.fetch_pages(max_pages=settings.max_pages)

    parsed_orders: list[OrderRecord] = []
    for html in raw_pages:
        parsed_orders.extend(parse_orders_html(html))

    fetched_orders = _deduplicate_orders(parsed_orders)
    seen_ids = active_store.load_seen_ids()
    new_orders = [order for order in fetched_orders if order.order_id not in seen_ids]

    state_updated = False
    if new_orders:
        # Notify before saving state so failed alerts are retried on the next run
        active_notifier.notify(new_orders)
        updated_seen_ids = seen_ids | {order.order_id for order in new_orders}
        active_store.save_seen_ids(updated_seen_ids)
        state_updated = True

    duration_ms = round((time.monotonic() - started) * 1000, 1)
    result = {
        "status": "ok",
        "request_id": request_id,
        "pages_fetched": len(raw_pages),
        "orders_parsed": len(fetched_orders),
        "new_orders_count": len(new_orders),
        "state_updated": state_updated,
        "duration_ms": duration_ms,
    }
    logger.info("SEBI tracker run completed", extra=result)
    return result


def lambda_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    """AWS Lambda entry point triggered by EventBridge daily schedule."""
    configure_logging()
    request_id = getattr(context, "aws_request_id", "local")
    settings = Settings.from_env()
    logger.info(
        "Starting SEBI tracker Lambda invocation",
        extra={
            "request_id": request_id,
            "event_source": event.get("source", "manual"),
            "max_pages": settings.max_pages,
            "dry_run": settings.dry_run,
        },
    )
    return run_tracker(settings, request_id=request_id)
