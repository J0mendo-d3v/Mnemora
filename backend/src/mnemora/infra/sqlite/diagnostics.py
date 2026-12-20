"""SQLite diagnostics probes used by `GET /diagnostics` (spec 6.1)."""

import sqlite3
from pathlib import Path

import structlog

from mnemora.core.diagnostics import DiagnosticsResponse, MigrationsDiagnostics
from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.migrations import read_migration_state
from mnemora.infra.sqlite.sqlite_vector import load_vector_extension, vector_version

logger = structlog.get_logger("mnemora.infra.sqlite.diagnostics")


def _scalar(connection: sqlite3.Connection, sql: str) -> object:
    row = connection.execute(sql).fetchone()
    if row is None:
        raise sqlite3.OperationalError(f"{sql} returned no rows")
    value: object = row[0]
    return value


def _fts5_available(connection: sqlite3.Connection) -> bool:
    rows = connection.execute("PRAGMA compile_options").fetchall()
    return any(str(row[0]) == "ENABLE_FTS5" for row in rows)


def _vector_status(connection: sqlite3.Connection) -> tuple[bool, str | None]:
    try:
        load_vector_extension(connection)
        return True, vector_version(connection)
    except (sqlite3.Error, OSError, ModuleNotFoundError) as exc:
        logger.warning("sqlite.vector_extension_unavailable", error=str(exc))
        return False, None


def collect_diagnostics(database_path: Path, *, busy_timeout_ms: int) -> DiagnosticsResponse:
    """Probe SQLite configuration, integrity, migrations and extensions."""
    connection = connect(database_path, busy_timeout_ms=busy_timeout_ms)
    try:
        journal_mode = str(_scalar(connection, "PRAGMA journal_mode")).lower()
        foreign_keys = bool(_scalar(connection, "PRAGMA foreign_keys"))
        effective_busy_timeout = int(str(_scalar(connection, "PRAGMA busy_timeout")))
        integrity_rows = connection.execute("PRAGMA integrity_check").fetchall()
        integrity_check = "\n".join(str(row[0]) for row in integrity_rows)
        migrations = read_migration_state(connection)
        fts5_available = _fts5_available(connection)
        vector_available, extension_version = _vector_status(connection)
        return DiagnosticsResponse(
            sqlite_version=sqlite3.sqlite_version,
            journal_mode=journal_mode,
            foreign_keys=foreign_keys,
            busy_timeout_ms=effective_busy_timeout,
            integrity_check=integrity_check,
            migrations=MigrationsDiagnostics(
                applied=migrations.applied_count,
                latest_version=migrations.latest_version,
                latest_name=migrations.latest_name,
            ),
            fts5_available=fts5_available,
            vector_extension_available=vector_available,
            vector_version=extension_version,
        )
    finally:
        connection.close()
