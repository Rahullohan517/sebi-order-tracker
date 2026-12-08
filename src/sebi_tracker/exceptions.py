from __future__ import annotations


class SebiTrackerError(Exception):
    """Base exception for all sebi-order-tracker failures."""


class PortalTimeoutError(SebiTrackerError):
    """Raised when SEBI fails to respond within timeout limits after retries."""


class PortalBlockedError(SebiTrackerError):
    """Raised on 401/403 blocks or exhausted 429 rate-limit responses."""


class PortalHTTPError(SebiTrackerError):
    """Raised on non-retryable or exhausted 5xx HTTP responses."""


class SchemaChangedError(SebiTrackerError):
    """Raised when SEBI's HTML table structure deviates from expected DOM."""
