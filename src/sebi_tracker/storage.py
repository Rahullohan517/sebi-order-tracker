from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

import boto3
from botocore.exceptions import ClientError

from sebi_tracker.config import Settings


class StateStore(Protocol):
    """Interface for loading and persisting previously seen order IDs."""

    def load_seen_ids(self) -> set[str]: ...

    def save_seen_ids(self, seen_ids: set[str]) -> None: ...


class LocalJsonStateStore:
    """Local filesystem JSON state store for offline development."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def load_seen_ids(self) -> set[str]:
        if not self.path.exists():
            return set()
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        return set(raw.get("seen_ids", []))

    def save_seen_ids(self, seen_ids: set[str]) -> None:
        payload = {
            "updated_at": datetime.now(UTC).isoformat(),
            "seen_ids": sorted(seen_ids),
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


class S3StateStore:
    """S3-backed JSON state store for AWS Lambda executions."""

    def __init__(
        self,
        bucket: str,
        key: str = "seen_ids.json",
        *,
        s3_client: Any | None = None,
    ) -> None:
        self.bucket = bucket
        self.key = key
        self._s3 = s3_client or boto3.client("s3")

    def load_seen_ids(self) -> set[str]:
        try:
            response = self._s3.get_object(Bucket=self.bucket, Key=self.key)
        except ClientError as exc:
            error_code = exc.response.get("Error", {}).get("Code", "")
            if error_code in {"NoSuchKey", "404"}:
                return set()
            raise

        body = response["Body"].read().decode("utf-8")
        raw = json.loads(body)
        return set(raw.get("seen_ids", []))

    def save_seen_ids(self, seen_ids: set[str]) -> None:
        payload = {
            "updated_at": datetime.now(UTC).isoformat(),
            "seen_ids": sorted(seen_ids),
        }
        self._s3.put_object(
            Bucket=self.bucket,
            Key=self.key,
            Body=(json.dumps(payload, indent=2) + "\n").encode("utf-8"),
            ContentType="application/json",
        )


def build_state_store(settings: Settings) -> StateStore:
    """Use S3 when SEBI_STATE_BUCKET is configured, otherwise fall back to local JSON."""
    if settings.state_bucket:
        return S3StateStore(bucket=settings.state_bucket, key=settings.state_key)
    return LocalJsonStateStore(path=settings.local_state_path)
