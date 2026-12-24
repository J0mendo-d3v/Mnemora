"""Fixed-width UTC text helpers for memory validity dates (S3, S12).

Validity timestamps are stored as canonical UTC text with microseconds so that
lexicographic comparison equals chronological comparison in SQLite.
"""

from datetime import UTC, datetime


def as_utc(value: datetime) -> datetime:
    """Normalize a datetime to UTC; naive values are treated as UTC."""
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def canonical_utc_text(value: datetime) -> str:
    """Return the fixed-width UTC text form stored for validity dates."""
    return as_utc(value).isoformat(timespec="microseconds")


def parse_utc_text(value: str) -> datetime:
    """Parse a stored canonical UTC validity timestamp."""
    return datetime.fromisoformat(value)
