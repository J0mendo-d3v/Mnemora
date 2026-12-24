"""SQLite cleanup of advisor verdicts that quote deleted memory text."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from typing import ClassVar

from mnemora.infra.sqlite.memory_authorization import MemoryWriteRepository
from mnemora.memory.redaction import scrub_json_value, scrub_text


def _canonical_hash(payload: dict[str, object]) -> str:
    canonical = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class SqliteMemoryVerdictCleanupRepository(MemoryWriteRepository):
    """Redacts deleted memory text from stored verdicts and removes dangling refs."""

    tables: ClassVar[tuple[str, ...]] = ("advisor_verdicts", "advisor_verdict_evidence")

    def scrub_text(self, *, tenant_id: str, project_id: str, texts: Sequence[str]) -> int:
        self._require_write()
        targets = tuple(text for text in texts if text)
        if not targets:
            return 0
        rows = self.connection.execute(
            """
            SELECT id, question, dictamen FROM advisor_verdicts
            WHERE tenant_id = ? AND project_id = ?
            ORDER BY id
            """,
            (tenant_id, project_id),
        ).fetchall()
        changed = 0
        for row in rows:
            question = str(row["question"])
            raw_dictamen = str(row["dictamen"])
            try:
                raw_payload: object = json.loads(raw_dictamen)
            except json.JSONDecodeError:
                continue
            if not isinstance(raw_payload, dict):
                continue
            scrubbed_payload = scrub_json_value(raw_payload, targets)
            if not isinstance(scrubbed_payload, dict):
                continue
            new_question = scrub_text(question, targets)
            if new_question == question and scrubbed_payload == raw_payload:
                continue
            typed_payload = {str(key): value for key, value in scrubbed_payload.items()}
            self.connection.execute(
                """
                UPDATE advisor_verdicts
                SET question = ?, dictamen = ?, output_hash = ?
                WHERE id = ? AND tenant_id = ? AND project_id = ?
                """,
                (
                    new_question,
                    json.dumps(
                        typed_payload,
                        sort_keys=True,
                        separators=(",", ":"),
                        ensure_ascii=False,
                    ),
                    _canonical_hash(typed_payload),
                    str(row["id"]),
                    tenant_id,
                    project_id,
                ),
            )
            changed += 1
        return changed

    def delete_evidence_for_memory(self, *, tenant_id: str, project_id: str, memory_id: str) -> int:
        self._require_write()
        cursor = self.connection.execute(
            """
            DELETE FROM advisor_verdict_evidence
            WHERE tenant_id = ? AND project_id = ?
              AND (memory_id = ? OR ref_id = ?)
            """,
            (tenant_id, project_id, memory_id, memory_id),
        )
        return max(cursor.rowcount, 0)


__all__ = ["SqliteMemoryVerdictCleanupRepository"]
