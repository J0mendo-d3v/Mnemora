"""Parity tests for the SQL and Python UTC microsecond conversions (S2, S4; D3)."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime

from mnemora.infra.sqlite.context_decisions import utc_micros, utc_micros_sql

STORED_FORMATS = (
    "2026-01-02T03:04:05",
    "2026-01-02T03:04:05Z",
    "2026-01-02T03:04:05+00:00",
    "2026-01-02 03:04:05",
    "2026-01-02T03:04:05.5Z",
    "2026-01-02T03:04:05.5+00:00",
    "2026-01-02T03:04:05.123Z",
    "2026-01-02T03:04:05.123+00:00",
    "2026-01-02T03:04:05.123456+00:00",
    "2026-01-02T03:04:05.000001+00:00",
    "2026-01-02T03:04:05.50-03:00",
    "2026-01-02T03:04:05.123456+02:00",
    "2026-01-02T03:04:05-03:00",
    "2026-01-02T03:04:05+05:30",
)


def _expected_micros(stamp: str) -> int:
    parsed = datetime.fromisoformat(stamp)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return utc_micros(parsed)


def _sql_micros(connection: sqlite3.Connection, stamp: str) -> int | None:
    row = connection.execute(
        f"SELECT {utc_micros_sql('stamp')} AS micros FROM (SELECT ? AS stamp)",
        (stamp,),
    ).fetchone()
    assert row is not None
    return None if row[0] is None else int(row[0])


def test_utc_micros_sql_matches_python_parsing_across_stored_formats() -> None:
    """SQL microseconds equal Python datetime parsing for each stored format."""
    connection = sqlite3.connect(":memory:")
    try:
        for stamp in STORED_FORMATS:
            assert _sql_micros(connection, stamp) == _expected_micros(stamp), stamp
    finally:
        connection.close()


def test_utc_micros_sql_keeps_fraction_digits_independent_of_suffix() -> None:
    """Short fractions keep their scale even when a timezone suffix follows."""
    connection = sqlite3.connect(":memory:")
    try:
        instant = utc_micros(datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC))
        expected = {
            "2026-01-02T03:04:05.5Z": instant + 500_000,
            "2026-01-02T03:04:05.5+00:00": instant + 500_000,
            "2026-01-02T03:04:05.123Z": instant + 123_000,
            "2026-01-02T03:04:05.123456+00:00": instant + 123_456,
            "2026-01-02T03:04:05.1234567+00:00": instant + 123_456,
        }
        for stamp, micros in expected.items():
            assert _sql_micros(connection, stamp) == micros, stamp
    finally:
        connection.close()


def test_utc_micros_sql_includes_exact_date_range_boundaries() -> None:
    """Range comparisons include the exact lower and upper instant."""
    connection = sqlite3.connect(":memory:")
    try:
        connection.execute("CREATE TABLE samples (id TEXT, stamp TEXT)")
        connection.executemany(
            "INSERT INTO samples (id, stamp) VALUES (?, ?)",
            (
                ("early", "2026-01-02T03:04:05.123455+00:00"),
                ("lower", "2026-01-02T03:04:05.123456+00:00"),
                ("middle", "2026-01-02T03:04:05.5Z"),
                ("upper", "2026-01-02T03:04:05.999999+00:00"),
                ("late", "2026-01-02T03:04:06"),
            ),
        )
        expression = utc_micros_sql("stamp")
        lower = _expected_micros("2026-01-02T03:04:05.123456+00:00")
        upper = _expected_micros("2026-01-02T03:04:05.999999+00:00")

        inclusive = connection.execute(
            f"SELECT id FROM samples WHERE {expression} >= ? AND {expression} <= ? ORDER BY id",
            (lower, upper),
        ).fetchall()
        assert [row[0] for row in inclusive] == ["lower", "middle", "upper"]

        after_upper = connection.execute(
            f"SELECT id FROM samples WHERE {expression} >= ?", (upper + 1,)
        ).fetchall()
        assert [row[0] for row in after_upper] == ["late"]

        before_lower = connection.execute(
            f"SELECT id FROM samples WHERE {expression} <= ?", (lower - 1,)
        ).fetchall()
        assert [row[0] for row in before_lower] == ["early"]
    finally:
        connection.close()
