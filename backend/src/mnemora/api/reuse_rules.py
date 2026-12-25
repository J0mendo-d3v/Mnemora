"""Read-only SQLite adapters for reuse rules and duplicate hints (S5).

These adapters never write: the proposal route reads the indexed file hash and
symbol of an anchor, the code guide reads the active reuse rules of its result
files and the context engine asks which anchored rules lost their symbol. The
context staleness marker reuses the existing anchor hash comparison; the guide
compares the same stored anchor hash with the indexed file hash.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from mnemora.code_intel.index_ports import Clock, SystemClock
from mnemora.code_intel.registration import RegisteredProject
from mnemora.code_intel.reuse_rules import (
    MAX_GUIDE_REUSE_RULES,
    CodeReuseRule,
)
from mnemora.curator.reuse import ReuseAnchorFacts
from mnemora.infra.sqlite.error_translation import translate_storage_errors
from mnemora.infra.sqlite.repository import Repository
from mnemora.memory.enums import MemoryKind
from mnemora.memory.validity import canonical_utc_text

MAX_REUSE_RULES_PER_READ = 50


class SqliteReuseRuleAnchorIndex(Repository):
    """Resolve the indexed file hash and symbol of one reuse-rule anchor."""

    tables = ("code_projects", "code_files", "code_symbols")

    def resolve(
        self,
        *,
        tenant_id: str,
        project_id: str,
        entry_path: str,
        qualified_name: str,
    ) -> ReuseAnchorFacts:
        with translate_storage_errors():
            project_row = self.connection.execute(
                "SELECT 1 FROM code_projects WHERE tenant_id = ? AND project_id = ?",
                (tenant_id, project_id),
            ).fetchone()
            if project_row is None:
                return ReuseAnchorFacts(project_found=False)
            file_row = self.connection.execute(
                "SELECT sha256 FROM code_files "
                "WHERE tenant_id = ? AND project_id = ? AND relative_path = ?",
                (tenant_id, project_id, entry_path),
            ).fetchone()
            if file_row is None:
                return ReuseAnchorFacts(project_found=True, file_sha256=None)
            sha256 = str(file_row["sha256"])
            if not qualified_name:
                return ReuseAnchorFacts(project_found=True, file_sha256=sha256)
            symbol_row = self.connection.execute(
                "SELECT 1 FROM code_symbols "
                "WHERE tenant_id = ? AND project_id = ? AND file_path = ? "
                "AND qualified_name = ? LIMIT 1",
                (tenant_id, project_id, entry_path, qualified_name),
            ).fetchone()
        return ReuseAnchorFacts(
            project_found=True,
            file_sha256=sha256,
            symbol_found=symbol_row is not None,
        )


class SqliteReuseRuleReadPort(Repository):
    """Read active reuse rules anchored to the files a code guide returned."""

    tables = (
        "memory_anchors",
        "memory_items",
        "memory_versions",
        "code_files",
        "code_symbols",
    )

    def __init__(self, connection: Any, *, clock: Clock | None = None) -> None:
        super().__init__(connection)
        self._clock: Clock = clock if clock is not None else SystemClock()

    def list_reuse_rules(
        self,
        project: RegisteredProject,
        *,
        file_paths: Sequence[str],
    ) -> tuple[CodeReuseRule, ...]:
        paths = tuple(sorted({path for path in file_paths if path}))
        if not paths:
            return ()
        placeholders = ", ".join("?" for _ in paths)
        now_text = canonical_utc_text(self._clock.now())
        sql = f"""
            SELECT memory_anchors.memory_id AS memory_id,
                   memory_versions.content AS content,
                   memory_anchors.relative_path AS relative_path,
                   memory_anchors.qualified_name AS qualified_name,
                   memory_anchors.file_sha256 AS anchor_sha,
                   code_files.sha256 AS current_sha,
                   CASE WHEN memory_anchors.qualified_name <> '' AND NOT EXISTS (
                       SELECT 1 FROM code_symbols
                       WHERE code_symbols.tenant_id = memory_anchors.tenant_id
                         AND code_symbols.project_id = memory_anchors.project_id
                         AND code_symbols.file_path = memory_anchors.relative_path
                         AND code_symbols.qualified_name = memory_anchors.qualified_name
                   ) THEN 1 ELSE 0 END AS symbol_missing
            FROM memory_anchors
            JOIN memory_items
              ON memory_items.id = memory_anchors.memory_id
             AND memory_items.tenant_id = memory_anchors.tenant_id
             AND memory_items.project_id = memory_anchors.project_id
            JOIN memory_versions ON memory_versions.id = memory_items.current_version_id
            LEFT JOIN code_files
              ON code_files.tenant_id = memory_anchors.tenant_id
             AND code_files.project_id = memory_anchors.project_id
             AND code_files.relative_path = memory_anchors.relative_path
            WHERE memory_anchors.tenant_id = ?
              AND memory_anchors.project_id = ?
              AND memory_items.kind = ?
              AND memory_items.state = 'ACTIVE'
              AND (memory_items.valid_from IS NULL OR memory_items.valid_from <= ?)
              AND (memory_items.valid_to IS NULL OR memory_items.valid_to > ?)
              AND memory_anchors.relative_path IN ({placeholders})
            ORDER BY memory_anchors.relative_path, memory_anchors.qualified_name,
                     memory_anchors.memory_id
            LIMIT ?
        """
        with translate_storage_errors():
            rows = self.connection.execute(
                sql,
                (
                    project.tenant_id,
                    project.project_id,
                    MemoryKind.CONVENTION.value,
                    now_text,
                    now_text,
                    *paths,
                    MAX_REUSE_RULES_PER_READ,
                ),
            ).fetchall()
        rules: list[CodeReuseRule] = []
        for row in rows:
            current_sha = row["current_sha"]
            stale = current_sha is None or str(current_sha) != str(row["anchor_sha"])
            rules.append(
                CodeReuseRule(
                    memory_id=str(row["memory_id"]),
                    text=str(row["content"]),
                    relative_path=str(row["relative_path"]),
                    qualified_name=str(row["qualified_name"]),
                    stale=stale,
                    symbol_missing=bool(int(row["symbol_missing"])),
                )
            )
        return tuple(rules[: MAX_GUIDE_REUSE_RULES * max(1, len(paths))])


class SqliteReuseRuleSymbolReader(Repository):
    """Find anchored reuse rules whose symbol no longer exists in the index."""

    tables = ("memory_anchors", "code_symbols")

    def symbol_missing_memory_ids(
        self,
        *,
        tenant_id: str,
        project_id: str,
        memory_ids: Sequence[str],
    ) -> frozenset[str]:
        ids = tuple(sorted({memory_id for memory_id in memory_ids if memory_id}))
        if not ids:
            return frozenset()
        placeholders = ", ".join("?" for _ in ids)
        sql = f"""
            SELECT DISTINCT memory_anchors.memory_id AS memory_id
            FROM memory_anchors
            WHERE memory_anchors.tenant_id = ?
              AND memory_anchors.project_id = ?
              AND memory_anchors.memory_id IN ({placeholders})
              AND memory_anchors.qualified_name <> ''
              AND NOT EXISTS (
                  SELECT 1 FROM code_symbols
                  WHERE code_symbols.tenant_id = memory_anchors.tenant_id
                    AND code_symbols.project_id = memory_anchors.project_id
                    AND code_symbols.file_path = memory_anchors.relative_path
                    AND code_symbols.qualified_name = memory_anchors.qualified_name
              )
            ORDER BY memory_anchors.memory_id
        """
        with translate_storage_errors():
            rows = self.connection.execute(sql, (tenant_id, project_id, *ids)).fetchall()
        return frozenset(str(row["memory_id"]) for row in rows)


__all__ = [
    "MAX_REUSE_RULES_PER_READ",
    "SqliteReuseRuleAnchorIndex",
    "SqliteReuseRuleReadPort",
    "SqliteReuseRuleSymbolReader",
]
