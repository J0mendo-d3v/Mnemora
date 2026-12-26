"""SQLite repository for the process auditor ledger and pending register (P1).

Rows are stored with canonical fixed-width UTC ISO text so raw comparisons on
timestamp columns stay deterministic, exactly like the capture journal and the
spending ledger. The repository writes only the `process_audit_` prefixed
tables declared in ``tables`` and never stores content text: findings hold
bounded evidence references as JSON, the lifecycle events table is append-only
through SQLite triggers, and the pending register holds a bounded title.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from typing import ClassVar

from mnemora.infra.sqlite.repository import Repository
from mnemora.process_audit.enums import FindingClass, FindingSeverity, FindingStatus
from mnemora.process_audit.models import (
    Finding,
    FindingPage,
    LifecycleEvent,
    PendingItem,
    RuleStat,
    canonical_json,
)

_FINDING_COLUMNS = (
    "id, tenant_id, project_id, rule_id, location, stable_key, severity, confidence, "
    "finding_class, specification_ids, evidence_refs, status, shown_count, repeat_count, "
    "reverted, last_shown_at, created_at, updated_at, expires_at"
)
_PENDING_COLUMNS = (
    "id, tenant_id, project_id, item_key, title, source, opened_at, last_shown_at, "
    "backoff_stage, closed_at, closure_ref, waived_by, waiver_reason"
)


def canonical_utc_text(value: datetime) -> str:
    """Return the canonical fixed-width UTC ISO text stored for row times."""
    normalized = value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
    return normalized.isoformat(timespec="microseconds")


def _timestamp(value: object) -> datetime:
    return datetime.fromisoformat(str(value)).astimezone(UTC)


def _finding_from_row(row: sqlite3.Row) -> Finding:
    return Finding.parse(
        {
            "finding_id": str(row["id"]),
            "tenant_id": str(row["tenant_id"]),
            "project_id": str(row["project_id"]),
            "rule_id": str(row["rule_id"]),
            "location": str(row["location"]),
            "stable_key": str(row["stable_key"]),
            "severity": str(row["severity"]),
            "confidence": str(row["confidence"]),
            "finding_class": str(row["finding_class"]),
            "specification_ids": json.loads(str(row["specification_ids"])),
            "evidence_refs": json.loads(str(row["evidence_refs"])),
            "status": str(row["status"]),
            "shown_count": int(row["shown_count"]),
            "repeat_count": int(row["repeat_count"]),
            "reverted": bool(int(row["reverted"])),
            "last_shown_at": (
                None if row["last_shown_at"] is None else _timestamp(row["last_shown_at"])
            ),
            "created_at": _timestamp(row["created_at"]),
            "updated_at": _timestamp(row["updated_at"]),
            "expires_at": (None if row["expires_at"] is None else _timestamp(row["expires_at"])),
        }
    )


def _pending_from_row(row: sqlite3.Row) -> PendingItem:
    return PendingItem.parse(
        {
            "pending_id": str(row["id"]),
            "tenant_id": str(row["tenant_id"]),
            "project_id": str(row["project_id"]),
            "item_key": str(row["item_key"]),
            "title": str(row["title"]),
            "source": str(row["source"]),
            "opened_at": _timestamp(row["opened_at"]),
            "last_shown_at": (
                None if row["last_shown_at"] is None else _timestamp(row["last_shown_at"])
            ),
            "backoff_stage": int(row["backoff_stage"]),
            "closed_at": (None if row["closed_at"] is None else _timestamp(row["closed_at"])),
            "closure_ref": (None if row["closure_ref"] is None else str(row["closure_ref"])),
            "waived_by": (None if row["waived_by"] is None else str(row["waived_by"])),
            "waiver_reason": (None if row["waiver_reason"] is None else str(row["waiver_reason"])),
        }
    )


class SqliteProcessAuditRepository(Repository):
    """Persists findings, lifecycle events and the pending register."""

    tables: ClassVar[tuple[str, ...]] = (
        "process_audit_findings",
        "process_audit_events",
        "process_audit_pending",
        "process_audit_session_shown",
    )

    def insert_finding(self, finding: Finding) -> None:
        self.connection.execute(
            """
            INSERT INTO process_audit_findings (
                tenant_id, project_id, id, rule_id, location, stable_key, severity,
                confidence, finding_class, specification_ids, evidence_refs, status,
                shown_count, repeat_count, reverted, last_shown_at, created_at,
                updated_at, expires_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                finding.tenant_id,
                finding.project_id,
                finding.finding_id,
                finding.rule_id,
                finding.location,
                finding.stable_key,
                finding.severity.value,
                finding.confidence.value,
                finding.finding_class.value,
                canonical_json(list(finding.specification_ids)),
                canonical_json([ref.model_dump(mode="json") for ref in finding.evidence_refs]),
                finding.status.value,
                finding.shown_count,
                finding.repeat_count,
                1 if finding.reverted else 0,
                (
                    None
                    if finding.last_shown_at is None
                    else canonical_utc_text(finding.last_shown_at)
                ),
                canonical_utc_text(finding.created_at),
                canonical_utc_text(finding.updated_at),
                None if finding.expires_at is None else canonical_utc_text(finding.expires_at),
            ),
        )

    def update_finding(self, finding: Finding) -> None:
        self.connection.execute(
            """
            UPDATE process_audit_findings
            SET status = ?, shown_count = ?, repeat_count = ?, reverted = ?,
                last_shown_at = ?, updated_at = ?, expires_at = ?
            WHERE tenant_id = ? AND project_id = ? AND id = ?
            """,
            (
                finding.status.value,
                finding.shown_count,
                finding.repeat_count,
                1 if finding.reverted else 0,
                (
                    None
                    if finding.last_shown_at is None
                    else canonical_utc_text(finding.last_shown_at)
                ),
                canonical_utc_text(finding.updated_at),
                None if finding.expires_at is None else canonical_utc_text(finding.expires_at),
                finding.tenant_id,
                finding.project_id,
                finding.finding_id,
            ),
        )

    def get_finding(self, *, tenant_id: str, project_id: str, finding_id: str) -> Finding | None:
        row = self.connection.execute(
            f"""
            SELECT {_FINDING_COLUMNS} FROM process_audit_findings
            WHERE tenant_id = ? AND project_id = ? AND id = ?
            """,
            (tenant_id, project_id, finding_id),
        ).fetchone()
        return None if row is None else _finding_from_row(row)

    def get_finding_by_key(
        self, *, tenant_id: str, project_id: str, stable_key: str
    ) -> Finding | None:
        row = self.connection.execute(
            f"""
            SELECT {_FINDING_COLUMNS} FROM process_audit_findings
            WHERE tenant_id = ? AND project_id = ? AND stable_key = ?
            """,
            (tenant_id, project_id, stable_key),
        ).fetchone()
        return None if row is None else _finding_from_row(row)

    def list_findings(
        self,
        *,
        tenant_id: str,
        project_id: str,
        status: FindingStatus | None,
        rule_id: str | None,
        severity: FindingSeverity | None,
        finding_class: FindingClass | None,
        finding_id: str | None,
        limit: int,
    ) -> FindingPage:
        clauses = ["tenant_id = ?", "project_id = ?"]
        params: list[object] = [tenant_id, project_id]
        if status is not None:
            clauses.append("status = ?")
            params.append(status.value)
        if rule_id is not None:
            clauses.append("rule_id = ?")
            params.append(rule_id)
        if severity is not None:
            clauses.append("severity = ?")
            params.append(severity.value)
        if finding_class is not None:
            clauses.append("finding_class = ?")
            params.append(finding_class.value)
        if finding_id is not None:
            clauses.append("id = ?")
            params.append(finding_id)
        where = " AND ".join(clauses)
        total_row = self.connection.execute(
            f"SELECT COUNT(*) AS total FROM process_audit_findings WHERE {where}",
            tuple(params),
        ).fetchone()
        assert total_row is not None
        rows = self.connection.execute(
            f"""
            SELECT {_FINDING_COLUMNS} FROM process_audit_findings
            WHERE {where}
            ORDER BY created_at DESC, id ASC
            LIMIT ?
            """,
            (*params, limit),
        ).fetchall()
        findings = tuple(_finding_from_row(row) for row in rows)
        total = int(total_row["total"])
        return FindingPage(findings=findings, total=total, truncated=total > len(findings))

    def count_findings(self, *, tenant_id: str, project_id: str) -> int:
        row = self.connection.execute(
            """
            SELECT COUNT(*) AS total FROM process_audit_findings
            WHERE tenant_id = ? AND project_id = ?
            """,
            (tenant_id, project_id),
        ).fetchone()
        assert row is not None
        return int(row["total"])

    def evict_oldest_expired(self, *, tenant_id: str, project_id: str) -> str | None:
        row = self.connection.execute(
            """
            SELECT id FROM process_audit_findings
            WHERE tenant_id = ? AND project_id = ? AND status = 'expired'
            ORDER BY (expires_at IS NULL) ASC, expires_at ASC, created_at ASC, id ASC
            LIMIT 1
            """,
            (tenant_id, project_id),
        ).fetchone()
        if row is None:
            return None
        finding_id = str(row["id"])
        self.connection.execute(
            """
            DELETE FROM process_audit_findings
            WHERE tenant_id = ? AND project_id = ? AND id = ?
            """,
            (tenant_id, project_id, finding_id),
        )
        return finding_id

    def append_event(self, *, tenant_id: str, project_id: str, event: LifecycleEvent) -> None:
        self.connection.execute(
            """
            INSERT INTO process_audit_events (
                tenant_id, project_id, finding_id, from_status, to_status, actor_kind,
                reason, evidence_ref, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                tenant_id,
                project_id,
                event.finding_id,
                event.from_status.value,
                event.to_status.value,
                event.actor_kind,
                event.reason,
                event.evidence_ref,
                canonical_utc_text(event.created_at),
            ),
        )

    def session_shown_count(self, *, tenant_id: str, project_id: str, session_id: str) -> int:
        row = self.connection.execute(
            """
            SELECT COUNT(*) AS total FROM process_audit_session_shown
            WHERE tenant_id = ? AND project_id = ? AND session_id = ?
            """,
            (tenant_id, project_id, session_id),
        ).fetchone()
        assert row is not None
        return int(row["total"])

    def display_candidates(
        self,
        *,
        tenant_id: str,
        project_id: str,
        session_id: str,
        now: datetime,
        limit: int,
    ) -> tuple[tuple[Finding, ...], bool]:
        rows = self.connection.execute(
            f"""
            SELECT {_FINDING_COLUMNS} FROM process_audit_findings AS f
            WHERE f.tenant_id = ? AND f.project_id = ?
              AND f.status = 'open'
              AND (f.expires_at IS NULL OR f.expires_at > ?)
              AND NOT EXISTS (
                  SELECT 1 FROM process_audit_session_shown AS s
                  WHERE s.tenant_id = f.tenant_id
                    AND s.project_id = f.project_id
                    AND s.session_id = ?
                    AND s.finding_id = f.id
              )
            ORDER BY CASE f.severity
                         WHEN 'blocker' THEN 0
                         WHEN 'major' THEN 1
                         ELSE 2
                     END ASC,
                     f.created_at ASC,
                     f.id ASC
            LIMIT ?
            """,
            (tenant_id, project_id, canonical_utc_text(now), session_id, limit + 1),
        ).fetchall()
        truncated = len(rows) > limit
        findings = tuple(_finding_from_row(row) for row in rows[:limit])
        return findings, truncated

    def mark_shown(
        self,
        *,
        tenant_id: str,
        project_id: str,
        session_id: str,
        finding_ids: tuple[str, ...],
        now: datetime,
    ) -> None:
        stamp = canonical_utc_text(now)
        for finding_id in finding_ids:
            self.connection.execute(
                """
                UPDATE process_audit_findings
                SET shown_count = shown_count + 1, last_shown_at = ?
                WHERE tenant_id = ? AND project_id = ? AND id = ?
                """,
                (stamp, tenant_id, project_id, finding_id),
            )
            self.connection.execute(
                """
                INSERT INTO process_audit_session_shown (
                    tenant_id, project_id, session_id, finding_id, shown_at
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (tenant_id, project_id, session_id, finding_id, stamp),
            )

    def insert_pending(self, item: PendingItem) -> None:
        self.connection.execute(
            """
            INSERT INTO process_audit_pending (
                tenant_id, project_id, id, item_key, title, source, opened_at,
                last_shown_at, backoff_stage, closed_at, closure_ref, waived_by,
                waiver_reason
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                item.tenant_id,
                item.project_id,
                item.pending_id,
                item.item_key,
                item.title,
                item.source.value,
                canonical_utc_text(item.opened_at),
                None if item.last_shown_at is None else canonical_utc_text(item.last_shown_at),
                item.backoff_stage,
                None if item.closed_at is None else canonical_utc_text(item.closed_at),
                item.closure_ref,
                item.waived_by,
                item.waiver_reason,
            ),
        )

    def update_pending(self, item: PendingItem) -> None:
        self.connection.execute(
            """
            UPDATE process_audit_pending
            SET last_shown_at = ?, backoff_stage = ?, closed_at = ?, closure_ref = ?,
                waived_by = ?, waiver_reason = ?
            WHERE tenant_id = ? AND project_id = ? AND id = ?
            """,
            (
                None if item.last_shown_at is None else canonical_utc_text(item.last_shown_at),
                item.backoff_stage,
                None if item.closed_at is None else canonical_utc_text(item.closed_at),
                item.closure_ref,
                item.waived_by,
                item.waiver_reason,
                item.tenant_id,
                item.project_id,
                item.pending_id,
            ),
        )

    def get_pending(
        self, *, tenant_id: str, project_id: str, pending_id: str
    ) -> PendingItem | None:
        row = self.connection.execute(
            f"""
            SELECT {_PENDING_COLUMNS} FROM process_audit_pending
            WHERE tenant_id = ? AND project_id = ? AND id = ?
            """,
            (tenant_id, project_id, pending_id),
        ).fetchone()
        return None if row is None else _pending_from_row(row)

    def get_pending_by_key(
        self, *, tenant_id: str, project_id: str, item_key: str
    ) -> PendingItem | None:
        row = self.connection.execute(
            f"""
            SELECT {_PENDING_COLUMNS} FROM process_audit_pending
            WHERE tenant_id = ? AND project_id = ? AND item_key = ?
            """,
            (tenant_id, project_id, item_key),
        ).fetchone()
        return None if row is None else _pending_from_row(row)

    def list_open_pending(self, *, tenant_id: str, project_id: str) -> tuple[PendingItem, ...]:
        rows = self.connection.execute(
            f"""
            SELECT {_PENDING_COLUMNS} FROM process_audit_pending
            WHERE tenant_id = ? AND project_id = ? AND closed_at IS NULL
            ORDER BY opened_at ASC, id ASC
            """,
            (tenant_id, project_id),
        ).fetchall()
        return tuple(_pending_from_row(row) for row in rows)

    def rule_stats(
        self, *, tenant_id: str, project_id: str, rule_id: str | None
    ) -> tuple[RuleStat, ...]:
        scope = "tenant_id = ? AND project_id = ?"
        scope_params: list[object] = [tenant_id, project_id]
        rule_filter = ""
        if rule_id is not None:
            rule_filter = " AND rule_id = ?"
        shown_rows = self.connection.execute(
            f"""
            SELECT rule_id, COALESCE(SUM(shown_count), 0) AS shown
            FROM process_audit_findings
            WHERE {scope}{rule_filter}
            GROUP BY rule_id
            """,
            (*scope_params, *([rule_id] if rule_id is not None else [])),
        ).fetchall()
        counts: dict[str, dict[str, int]] = {}
        for row in shown_rows:
            counts[str(row["rule_id"])] = {
                "shown": int(row["shown"]),
                "acknowledged": 0,
                "waived": 0,
                "later_disproven": 0,
            }
        event_rows = self.connection.execute(
            f"""
            SELECT f.rule_id AS rule_id, e.to_status AS to_status,
                   COUNT(DISTINCT e.finding_id) AS total
            FROM process_audit_events AS e
            JOIN process_audit_findings AS f
              ON f.tenant_id = e.tenant_id
             AND f.project_id = e.project_id
             AND f.id = e.finding_id
            WHERE e.tenant_id = ? AND e.project_id = ?
              AND e.to_status IN ('acknowledged', 'waived', 'disproven')
              {"AND f.rule_id = ?" if rule_id is not None else ""}
            GROUP BY f.rule_id, e.to_status
            """,
            (*scope_params, *([rule_id] if rule_id is not None else [])),
        ).fetchall()
        event_fields = {
            "acknowledged": "acknowledged",
            "waived": "waived",
            "disproven": "later_disproven",
        }
        for row in event_rows:
            entry = counts.setdefault(
                str(row["rule_id"]),
                {"shown": 0, "acknowledged": 0, "waived": 0, "later_disproven": 0},
            )
            entry[event_fields[str(row["to_status"])]] = int(row["total"])
        return tuple(
            RuleStat.parse({"rule_id": key, **value}) for key, value in sorted(counts.items())
        )


__all__ = ["SqliteProcessAuditRepository", "canonical_utc_text"]
