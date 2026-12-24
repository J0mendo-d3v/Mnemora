"""SQLite persistence for per-project Tier 2 auto-apply configuration (S16)."""

from __future__ import annotations

import sqlite3
from datetime import timedelta
from typing import ClassVar

from mnemora.config.tiering import Tier2ProjectConfig
from mnemora.infra.sqlite.memory_authorization import MemoryWriteRepository
from mnemora.memory.validity import canonical_utc_text, parse_utc_text

_CONFIG_COLUMNS = "tenant_id, project_id, enabled, veto_window_seconds, updated_at, updated_by"


class SqliteMemoryTier2ConfigRepository(MemoryWriteRepository):
    """SQLite persistence for `memory_tier2_project_config` rows."""

    tables: ClassVar[tuple[str, ...]] = ("memory_tier2_project_config",)

    def get(self, *, tenant_id: str, project_id: str) -> Tier2ProjectConfig | None:
        row = self.connection.execute(
            f"""
            SELECT {_CONFIG_COLUMNS} FROM memory_tier2_project_config
            WHERE tenant_id = ? AND project_id = ?
            """,
            (tenant_id, project_id),
        ).fetchone()
        return None if row is None else _config_from_row(row)

    def upsert(self, config: Tier2ProjectConfig) -> None:
        self._require_write()
        if config.updated_at is None or config.updated_by is None:
            raise ValueError("persisted tier 2 config requires updated_at and updated_by")
        self.connection.execute(
            f"""
            INSERT INTO memory_tier2_project_config ({_CONFIG_COLUMNS})
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT (tenant_id, project_id) DO UPDATE SET
                enabled = excluded.enabled,
                veto_window_seconds = excluded.veto_window_seconds,
                updated_at = excluded.updated_at,
                updated_by = excluded.updated_by
            """,
            (
                config.tenant_id,
                config.project_id,
                1 if config.enabled else 0,
                int(config.veto_window.total_seconds()),
                canonical_utc_text(config.updated_at),
                config.updated_by,
            ),
        )


def _config_from_row(row: sqlite3.Row) -> Tier2ProjectConfig:
    return Tier2ProjectConfig(
        tenant_id=str(row["tenant_id"]),
        project_id=str(row["project_id"]),
        enabled=bool(int(row["enabled"])),
        veto_window=timedelta(seconds=int(row["veto_window_seconds"])),
        updated_at=parse_utc_text(str(row["updated_at"])),
        updated_by=str(row["updated_by"]),
    )
