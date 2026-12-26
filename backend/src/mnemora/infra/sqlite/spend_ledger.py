"""SQLite repository for the spending ledger (W1, S2, S11, S13).

Rows are stored with canonical fixed-width UTC ISO text so raw comparisons on
the timestamp column stay deterministic, exactly like the capture journal.
``append_batch`` is idempotent per ``(tenant_id, project_id, entry_id)``:
resending a client entry is a no-op counted as a duplicate. The repository
carries no content text and the table is deletable for session/project purge.
"""

from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime
from typing import ClassVar

from mnemora.infra.sqlite.repository import Repository
from mnemora.spend.errors import SpendValidationError
from mnemora.spend.models import (
    MAX_SUMMARY_DAY_BUCKETS,
    MAX_SUMMARY_REASON_CODES,
    MAX_SUMMARY_REFUSAL_CODES,
    AppendSpendResult,
    SpendAggregate,
    SpendBatch,
    SpendEntry,
    SpendEstimateInfo,
    SpendRefusals,
    SpendSummary,
    SpendTotals,
    sanitize_refusal_code,
)
from mnemora.spend.registry import REASON_REGISTRY_VERSION


def canonical_utc_text(value: datetime) -> str:
    """Return the canonical fixed-width UTC ISO text stored for ledger times."""
    normalized = value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
    return normalized.isoformat(timespec="microseconds")


class SqliteSpendLedgerRepository(Repository):
    """Appends spend entries atomically and reads bounded summaries."""

    tables: ClassVar[tuple[str, ...]] = ("spend_ledger", "spend_refusals")

    def append_batch(self, batch: SpendBatch) -> AppendSpendResult:
        with self.savepoint("spend_append_batch"):
            return self._append_batch(batch)

    def _append_batch(self, batch: SpendBatch) -> AppendSpendResult:
        accepted = 0
        duplicate = 0
        for item in batch.entries:
            if self._entry_exists(item):
                duplicate += 1
                continue
            self._insert_entry(item)
            accepted += 1
        return AppendSpendResult(accepted=accepted, duplicates=duplicate)

    def _entry_exists(self, item: SpendEntry) -> bool:
        row = self.connection.execute(
            """
            SELECT 1
            FROM spend_ledger
            WHERE tenant_id = ? AND project_id = ? AND entry_id = ?
            """,
            (item.tenant_id, item.project_id, item.entry_id),
        ).fetchone()
        return row is not None

    def _insert_entry(self, item: SpendEntry) -> None:
        self.connection.execute(
            """
            INSERT INTO spend_ledger (
                tenant_id, project_id, entry_id, session_id, source, feature,
                reason_code, estimated_tokens, actual_tokens, used, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                item.tenant_id,
                item.project_id,
                item.entry_id,
                item.session_id,
                item.source.value,
                item.feature,
                item.reason_code,
                item.estimated_tokens,
                item.actual_tokens,
                None if item.used is None else (1 if item.used else 0),
                canonical_utc_text(item.created_at),
            ),
        )

    def record_refusals(
        self,
        *,
        tenant_id: str,
        project_id: str,
        codes: tuple[str, ...],
        created_at: datetime,
    ) -> int:
        """Store at most one bounded row per distinct sanitized refusal code."""
        if not codes:
            return 0
        counts: Counter[str] = Counter(sanitize_refusal_code(code) for code in codes)
        ordered = sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))
        stored_at = canonical_utc_text(created_at)
        self.connection.executemany(
            """
            INSERT INTO spend_refusals (tenant_id, project_id, refusal_code, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (
                (tenant_id, project_id, code, stored_at)
                for code, _ in ordered[:MAX_SUMMARY_REFUSAL_CODES]
            ),
        )
        return len(ordered[:MAX_SUMMARY_REFUSAL_CODES])

    def summary(
        self,
        *,
        tenant_id: str,
        project_id: str,
        since: datetime,
        until: datetime,
    ) -> SpendSummary:
        lower = canonical_utc_text(since)
        upper = canonical_utc_text(until)
        params = (tenant_id, project_id, lower, upper)
        totals_row = self.connection.execute(
            """
            SELECT COUNT(*) AS entries,
                   COALESCE(SUM(estimated_tokens), 0) AS estimated_tokens,
                   COALESCE(SUM(actual_tokens), 0) AS actual_tokens,
                   COALESCE(SUM(CASE WHEN used = 1 THEN 1 ELSE 0 END), 0) AS used_entries
            FROM spend_ledger
            WHERE tenant_id = ? AND project_id = ?
              AND created_at >= ? AND created_at <= ?
            """,
            params,
        ).fetchone()
        assert totals_row is not None
        totals = SpendTotals(
            entries=int(totals_row["entries"]),
            estimated_tokens=int(totals_row["estimated_tokens"]),
            actual_tokens=int(totals_row["actual_tokens"]),
            used_entries=int(totals_row["used_entries"]),
        )

        by_source_rows = self.connection.execute(
            """
            SELECT source,
                   COALESCE(SUM(estimated_tokens), 0) AS estimated_tokens,
                   COALESCE(SUM(actual_tokens), 0) AS actual_tokens
            FROM spend_ledger
            WHERE tenant_id = ? AND project_id = ?
              AND created_at >= ? AND created_at <= ?
            GROUP BY source
            ORDER BY source ASC
            """,
            params,
        ).fetchall()
        by_source = {
            str(row["source"]): SpendAggregate(
                estimated_tokens=int(row["estimated_tokens"]),
                actual_tokens=int(row["actual_tokens"]),
            )
            for row in by_source_rows
        }

        by_day_rows = self.connection.execute(
            """
            SELECT substr(created_at, 1, 10) AS day,
                   COALESCE(SUM(estimated_tokens), 0) AS estimated_tokens,
                   COALESCE(SUM(actual_tokens), 0) AS actual_tokens
            FROM spend_ledger
            WHERE tenant_id = ? AND project_id = ?
              AND created_at >= ? AND created_at <= ?
            GROUP BY substr(created_at, 1, 10)
            ORDER BY day ASC
            LIMIT ?
            """,
            (*params, MAX_SUMMARY_DAY_BUCKETS + 1),
        ).fetchall()
        days_truncated = len(by_day_rows) > MAX_SUMMARY_DAY_BUCKETS
        by_day = {
            str(row["day"]): SpendAggregate(
                estimated_tokens=int(row["estimated_tokens"]),
                actual_tokens=int(row["actual_tokens"]),
            )
            for row in by_day_rows[:MAX_SUMMARY_DAY_BUCKETS]
        }

        by_reason_rows = self.connection.execute(
            """
            SELECT reason_code,
                   COALESCE(SUM(estimated_tokens), 0) AS estimated_tokens,
                   COALESCE(SUM(actual_tokens), 0) AS actual_tokens
            FROM spend_ledger
            WHERE tenant_id = ? AND project_id = ?
              AND created_at >= ? AND created_at <= ?
            GROUP BY reason_code
            ORDER BY SUM(estimated_tokens) DESC, reason_code ASC
            LIMIT ?
            """,
            (*params, MAX_SUMMARY_REASON_CODES + 1),
        ).fetchall()
        reason_codes_truncated = len(by_reason_rows) > MAX_SUMMARY_REASON_CODES
        by_reason_code = {
            str(row["reason_code"]): SpendAggregate(
                estimated_tokens=int(row["estimated_tokens"]),
                actual_tokens=int(row["actual_tokens"]),
            )
            for row in by_reason_rows[:MAX_SUMMARY_REASON_CODES]
        }

        refusal_count_row = self.connection.execute(
            """
            SELECT COUNT(*) AS count,
                   COUNT(DISTINCT refusal_code) AS codes_total
            FROM spend_refusals
            WHERE tenant_id = ? AND project_id = ?
              AND created_at >= ? AND created_at <= ?
            """,
            params,
        ).fetchone()
        assert refusal_count_row is not None
        refusal_codes = self.connection.execute(
            """
            SELECT refusal_code, COUNT(*) AS count
            FROM spend_refusals
            WHERE tenant_id = ? AND project_id = ?
              AND created_at >= ? AND created_at <= ?
            GROUP BY refusal_code
            ORDER BY COUNT(*) DESC, refusal_code ASC
            LIMIT ?
            """,
            (*params, MAX_SUMMARY_REFUSAL_CODES),
        ).fetchall()
        refusal_count = int(refusal_count_row["count"])
        refusal_codes_total = int(refusal_count_row["codes_total"])
        refusals = SpendRefusals(
            count=refusal_count,
            by_code={str(row["refusal_code"]): int(row["count"]) for row in refusal_codes},
            codes_total=refusal_codes_total,
            truncated=refusal_codes_total > len(refusal_codes),
        )

        return SpendSummary.parse(
            {
                "project_id": project_id,
                "since": since.astimezone(UTC),
                "until": until.astimezone(UTC),
                "registry_version": REASON_REGISTRY_VERSION,
                "estimated_only": totals.actual_tokens == 0,
                "estimate": SpendEstimateInfo(),
                "totals": totals.model_dump(mode="python"),
                "by_source": {
                    key: value.model_dump(mode="python") for key, value in by_source.items()
                },
                "by_day": {key: value.model_dump(mode="python") for key, value in by_day.items()},
                "by_reason_code": {
                    key: value.model_dump(mode="python") for key, value in by_reason_code.items()
                },
                "days_total": len(by_day),
                "days_truncated": days_truncated,
                "reason_codes_truncated": reason_codes_truncated,
                "refusals": refusals.model_dump(mode="python"),
            }
        )

    def purge_for_session(self, *, tenant_id: str, project_id: str, session_id: str) -> int:
        if not tenant_id or not project_id or not session_id:
            raise SpendValidationError("tenant_id, project_id and session_id are required")
        cursor = self.connection.execute(
            """
            DELETE FROM spend_ledger
            WHERE tenant_id = ? AND project_id = ? AND session_id = ?
            """,
            (tenant_id, project_id, session_id),
        )
        return max(cursor.rowcount, 0)

    def purge_for_project(self, *, tenant_id: str, project_id: str) -> int:
        if not tenant_id or not project_id:
            raise SpendValidationError("tenant_id and project_id are required")
        with self.savepoint("spend_purge_project"):
            ledger_cursor = self.connection.execute(
                """
                DELETE FROM spend_ledger
                WHERE tenant_id = ? AND project_id = ?
                """,
                (tenant_id, project_id),
            )
            self.connection.execute(
                """
                DELETE FROM spend_refusals
                WHERE tenant_id = ? AND project_id = ?
                """,
                (tenant_id, project_id),
            )
        return max(ledger_cursor.rowcount, 0)


__all__ = [
    "MAX_SUMMARY_REASON_CODES",
    "SqliteSpendLedgerRepository",
    "canonical_utc_text",
]
