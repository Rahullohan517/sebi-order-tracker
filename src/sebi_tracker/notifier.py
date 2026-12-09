from __future__ import annotations

import logging
from typing import Any, Protocol

import boto3
import httpx

from sebi_tracker.config import Settings
from sebi_tracker.exceptions import SebiTrackerError
from sebi_tracker.models import OrderRecord

logger = logging.getLogger(__name__)
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

MAX_ORDERS_IN_TEXT = 10
SOURCE_ATTRIBUTION = "Source: SEBI (https://www.sebi.gov.in) — public order metadata only."


class Notifier(Protocol):
    """Interface for delivering alerts when unseen orders are discovered."""

    def notify(self, orders: list[OrderRecord]) -> int: ...


class NoopNotifier:
    """Dry-run notifier that logs counts without making outbound webhook calls."""

    def notify(self, orders: list[OrderRecord]) -> int:
        logger.info(
            "Dry-run mode enabled; skipping webhook delivery",
            extra={"new_orders_count": len(orders)},
        )
        return len(orders)


class WebhookNotifier:
    """Sends batched metadata alerts to a webhook URL stored in SSM Parameter Store."""

    def __init__(
        self,
        ssm_param_name: str,
        *,
        ssm_client: Any | None = None,
        timeout_seconds: float = 10.0,
    ) -> None:
        self.ssm_param_name = ssm_param_name
        self._ssm = ssm_client or boto3.client("ssm")
        self._timeout = timeout_seconds
        self._cached_webhook_url: str | None = None

    def _get_webhook_url(self) -> str:
        if self._cached_webhook_url is None:
            response = self._ssm.get_parameter(
                Name=self.ssm_param_name,
                WithDecryption=True,
            )
            url = str(response["Parameter"]["Value"]).strip()
            if not url.startswith(("https://", "http://")):
                raise SebiTrackerError("Webhook SSM parameter did not contain a valid HTTP(S) URL.")
            self._cached_webhook_url = url
        return self._cached_webhook_url

    @staticmethod
    def build_payload(orders: list[OrderRecord]) -> dict[str, Any]:
        lines = [f"SEBI Order Tracker: {len(orders)} new order(s) published"]
        for order in orders[:MAX_ORDERS_IN_TEXT]:
            lines.append(
                f"- [{order.published_date.isoformat()}] {order.title} ({order.source_url})"
            )
        remaining = len(orders) - MAX_ORDERS_IN_TEXT
        if remaining > 0:
            lines.append(f"...and {remaining} more order(s).")
        lines.append(SOURCE_ATTRIBUTION)

        summary = "\n".join(lines)[:1900]
        return {
            "text": summary,
            "content": summary,
            "source": SOURCE_ATTRIBUTION,
            "new_orders_count": len(orders),
            "orders": [
                {
                    "order_id": order.order_id,
                    "published_date": order.published_date.isoformat(),
                    "order_type": order.order_type,
                    "title": order.title,
                    "source_url": str(order.source_url),
                }
                for order in orders
            ],
        }

    def notify(self, orders: list[OrderRecord]) -> int:
        if not orders:
            return 0

        webhook_url = self._get_webhook_url()
        payload = self.build_payload(orders)

        try:
            with httpx.Client(timeout=self._timeout) as client:
                response = client.post(webhook_url, json=payload)
        except httpx.HTTPError as exc:
            # Never log webhook_url because it embeds the secret token
            raise SebiTrackerError(
                f"Webhook POST failed for SSM parameter '{self.ssm_param_name}': {type(exc).__name__}"
            ) from exc

        if response.status_code >= 400:
            raise SebiTrackerError(
                f"Webhook endpoint returned HTTP {response.status_code} "
                f"for SSM parameter '{self.ssm_param_name}'."
            )

        logger.info(
            "Delivered webhook notification",
            extra={
                "ssm_param": self.ssm_param_name,
                "notified_count": len(orders),
                "webhook_status": response.status_code,
            },
        )
        return len(orders)


def build_notifier(settings: Settings) -> Notifier:
    """Return WebhookNotifier when configured, otherwise NoopNotifier for local dev."""
    if settings.dry_run or not settings.webhook_ssm_param:
        return NoopNotifier()
    return WebhookNotifier(
        ssm_param_name=settings.webhook_ssm_param,
        timeout_seconds=settings.timeout_seconds,
    )
