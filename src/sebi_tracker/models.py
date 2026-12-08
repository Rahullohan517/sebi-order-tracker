from __future__ import annotations

import hashlib
from datetime import date

from pydantic import BaseModel, ConfigDict, HttpUrl, computed_field, field_validator


class OrderRecord(BaseModel):
    """Normalized metadata for a single SEBI enforcement order (no PDF content)."""

    model_config = ConfigDict(frozen=True)

    published_date: date
    title: str
    order_type: str
    source_url: HttpUrl

    @field_validator("title", "order_type", mode="before")
    @classmethod
    def normalize_whitespace(cls, value: str) -> str:
        if not isinstance(value, str):
            raise TypeError("Field must be a string")
        cleaned = " ".join(value.split())
        if not cleaned:
            raise ValueError("Field cannot be blank")
        return cleaned

    @computed_field
    @property
    def order_id(self) -> str:
        """Deterministic SHA-256 ID derived from the canonical SEBI order URL."""
        canonical_url = str(self.source_url).strip()
        return hashlib.sha256(canonical_url.encode("utf-8")).hexdigest()[:16]
