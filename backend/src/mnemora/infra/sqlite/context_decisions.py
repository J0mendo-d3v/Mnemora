"""SQLite reader for ACCEPTED advisor verdicts used as context decisions (S4; D3)."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from typing import ClassVar

from mnemora.context_engine.ports import DecisionCandidate
from mnemora.infra.sqlite.error_translation import translate_storage_errors
from mnemora.infra.sqlite.repository import Repository

ACCEPTED_STATUS = "ACCEPTED"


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
        self, *, tenant_id: str, project_id: str, limit: int
    ) -> tuple[DecisionCandidate, ...]:
        if limit < 1:
            return ()
        with translate_storage_errors():
            rows = self.connection.execute(
                """
                SELECT id, tenant_id, project_id, question, dictamen, created_at
                FROM advisor_verdicts
                WHERE tenant_id = ? AND project_id = ? AND status = ?
                ORDER BY created_at DESC, id DESC
                LIMIT ?
                """,
                (tenant_id, project_id, ACCEPTED_STATUS, limit),
            ).fetchall()
        return tuple(_candidate_from_row(row) for row in rows)


__all__ = ["ACCEPTED_STATUS", "SqliteAcceptedDecisionReader"]
