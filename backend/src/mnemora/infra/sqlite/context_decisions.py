"""SQLite reader for ACCEPTED advisor verdicts used as context decisions (S4; D3).

Decisions honor the request date range on the verdict `created_at` value; the
date comparison runs numerically in UTC microseconds over the stored ISO-8601
text so mixed offset, `Z`, naive and fractional formats compare correctly.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from typing import ClassVar

from mnemora.context_engine.ports import DecisionCandidate
from mnemora.infra.sqlite.error_translation import translate_storage_errors
from mnemora.infra.sqlite.repository import Repository

ACCEPTED_STATUS = "ACCEPTED"


def utc_micros(value: datetime) -> int:
    """Return UTC microseconds since epoch; naive values are treated as UTC."""
    normalized = value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
    delta = normalized - datetime(1970, 1, 1, tzinfo=UTC)
    return delta.days * 86400 * 1_000_000 + delta.seconds * 1_000_000 + delta.microseconds


def utc_micros_sql(column: str) -> str:
    """Return a SQL expression converting an ISO-8601 text timestamp to UTC micros.

    Fractional digits shorter than six are right-padded so `.5` means half a
    second rather than five microseconds.
    """
    fraction = f"substr(substr({column}, instr({column}, '.') + 1) || '000000', 1, 6)"
    return (
        f"(CAST(strftime('%s', {column}) AS INTEGER) * 1000000 + "
        f"CASE WHEN instr({column}, '.') = 0 THEN 0 "
        f"ELSE CAST({fraction} AS INTEGER) END)"
    )


def _recommendation(raw_dictamen: str) -> str:
    try:
        payload: object = json.loads(raw_dictamen)
    except json.JSONDecodeError:
        return ""
    if not isinstance(payload, dict):
        return ""
    value = payload.get("recommendation")
    return value if isinstance(value, str) else ""


def _candidate_from_row(row: sqlite3.Row) -> DecisionCandidate:
    return DecisionCandidate(
        verdict_id=str(row["id"]),
        tenant_id=str(row["tenant_id"]),
        project_id=str(row["project_id"]),
        question=str(row["question"]),
        recommendation=_recommendation(str(row["dictamen"])),
        created_at=datetime.fromisoformat(str(row["created_at"])),
    )


class SqliteAcceptedDecisionReader(Repository):
    """Reads ACCEPTED verdicts of one tenant/project, most recent first."""

    tables: ClassVar[tuple[str, ...]] = ("advisor_verdicts",)

    def list_accepted(
        self,
        *,
        tenant_id: str,
        project_id: str,
        limit: int,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
    ) -> tuple[DecisionCandidate, ...]:
        if limit < 1:
            return ()
        created_at_micros = utc_micros_sql("created_at")
        clauses = ["tenant_id = ?", "project_id = ?", "status = ?"]
        params: list[object] = [tenant_id, project_id, ACCEPTED_STATUS]
        if date_from is not None:
            clauses.append(f"{created_at_micros} >= ?")
            params.append(utc_micros(date_from))
        if date_to is not None:
            clauses.append(f"{created_at_micros} <= ?")
            params.append(utc_micros(date_to))
        params.append(limit)
        with translate_storage_errors():
            rows = self.connection.execute(
                f"""
                SELECT id, tenant_id, project_id, question, dictamen, created_at
                FROM advisor_verdicts
                WHERE {" AND ".join(clauses)}
                ORDER BY {created_at_micros} DESC, id DESC
                LIMIT ?
                """,
                params,
            ).fetchall()
        return tuple(_candidate_from_row(row) for row in rows)


__all__ = ["ACCEPTED_STATUS", "SqliteAcceptedDecisionReader", "utc_micros", "utc_micros_sql"]
