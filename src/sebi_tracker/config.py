from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from sebi_tracker.client import MAX_ALLOWED_PAGES, MIN_DELAY_SECONDS


@dataclass(frozen=True)
class Settings:
    """Runtime settings loaded from Lambda/local environment variables."""

    state_bucket: str | None = None
    state_key: str = "seen_ids.json"
    local_state_path: Path = Path("seen_ids.json")
    webhook_ssm_param: str | None = None
    max_pages: int = MAX_ALLOWED_PAGES
    delay_seconds: float = MIN_DELAY_SECONDS
    timeout_seconds: float = 10.0
    dry_run: bool = False

    def __post_init__(self) -> None:
        if not 1 <= self.max_pages <= MAX_ALLOWED_PAGES:
            raise ValueError(f"max_pages must be between 1 and {MAX_ALLOWED_PAGES}")
        if self.delay_seconds < MIN_DELAY_SECONDS:
            raise ValueError(f"delay_seconds must be >= {MIN_DELAY_SECONDS}")
        if self.timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be > 0")

    @classmethod
    def from_env(cls) -> Settings:
        bucket = os.getenv("SEBI_STATE_BUCKET", "").strip() or None
        ssm_param = os.getenv("SEBI_WEBHOOK_SSM_PARAM", "").strip() or None
        dry_run = os.getenv("SEBI_DRY_RUN", "false").strip().lower() in {"1", "true", "yes"}

        return cls(
            state_bucket=bucket,
            state_key=os.getenv("SEBI_STATE_KEY", "seen_ids.json").strip() or "seen_ids.json",
            local_state_path=Path(os.getenv("SEBI_LOCAL_STATE_PATH", "seen_ids.json")),
            webhook_ssm_param=ssm_param,
            max_pages=int(os.getenv("SEBI_MAX_PAGES", str(MAX_ALLOWED_PAGES))),
            delay_seconds=float(os.getenv("SEBI_DELAY_SECONDS", str(MIN_DELAY_SECONDS))),
            timeout_seconds=float(os.getenv("SEBI_TIMEOUT_SECONDS", "10.0")),
            dry_run=dry_run,
        )
