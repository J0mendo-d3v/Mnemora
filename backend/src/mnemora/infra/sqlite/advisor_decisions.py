"""SQLite repository for append-only advisor decisions and status transitions (D6)."""

from __future__ import annotations

import sqlite3
from datetime import datetime
from typing import ClassVar

from mnemora.advisor.enums import DecisionOutcome, VerdictStatus
from mnemora.advisor.errors import AdvisorNotFoundError, InvalidVerdictTransitionError
from mnemora.advisor.models import DecisionRecord
from mnemora.infra.sqlite.advisor_verdicts import canonical_utc_text
from mnemora.infra.sqlite.repository import Repository

_DECISION_COLUMNS = "id, tenant_id, project_id, verdict_id, decided_by, outcome, reason, created_at"


def _decision_from_row(row: sqlite3.Row) -> DecisionRecord:
    return DecisionRecord.parse(
        {
            "id": str(row["id"]),
            "tenant_id": str(row["tenant_id"]),
            "project_id": str(row["project_id"]),
            "verdict_id": str(row["verdict_id"]),
            "decided_by": str(row["decided_by"]),
            "outcome": DecisionOutcome(str(row["outcome"])),
            "reason": str(row["reason"]),
            "created_at": datetime.fromisoformat(str(row["created_at"])),
        }
    )


class SqliteAdvisorDecisionRepository(Repository):
    """Appends decisions and transitions PROPOSED verdicts in the same transaction."""

    tables: ClassVar[tuple[str, ...]] = ("advisor_decisions",)

    def append(self, decision: DecisionRecord) -> DecisionRecord:
        with self.savepoint("advisor_decision_append"):
            row = self.connection.execute(
                """
                SELECT status
                FROM advisor_verdicts
                WHERE id = ? AND tenant_id = ? AND project_id = ?
                """,
                (decision.verdict_id, decision.tenant_id, decision.project_id),
            ).fetchone()
            if row is None:
                raise AdvisorNotFoundError(
                    f"verdict {decision.verdict_id!r} not found for "
                    f"tenant {decision.tenant_id!r} project {decision.project_id!r}"
                )
            current = VerdictStatus(str(row["status"]))
            target = (
                VerdictStatus.ACCEPTED
                if decision.outcome is DecisionOutcome.ACCEPT
                else VerdictStatus.REJECTED
            )
            if current is not VerdictStatus.PROPOSED:
                raise InvalidVerdictTransitionError(
                    f"cannot transition verdict from {current.value} to {target.value}"
                )
            self.connection.execute(
                f"""
                INSERT INTO advisor_decisions ({_DECISION_COLUMNS})
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    decision.id,
                    decision.tenant_id,
                    decision.project_id,
                    decision.verdict_id,
                    decision.decided_by,
                    decision.outcome.value,
                    decision.reason,
                    canonical_utc_text(decision.created_at),
                ),
            )
            self.connection.execute(
                """
                UPDATE advisor_verdicts
                SET status = ?
                WHERE id = ? AND tenant_id = ? AND project_id = ?
                """,
                (
                    target.value,
                    decision.verdict_id,
                    decision.tenant_id,
                    decision.project_id,
                ),
            )
        return decision

    def list_for_verdict(
        self, verdict_id: str, *, tenant_id: str, project_id: str
    ) -> tuple[DecisionRecord, ...]:
        rows = self.connection.execute(
            f"""
            SELECT {_DECISION_COLUMNS}
            FROM advisor_decisions
            WHERE tenant_id = ? AND project_id = ? AND verdict_id = ?
            ORDER BY created_at ASC, id ASC
            """,
            (tenant_id, project_id, verdict_id),
        ).fetchall()
        return tuple(_decision_from_row(row) for row in rows)
