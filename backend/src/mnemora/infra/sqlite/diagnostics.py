"""SQLite diagnostics probes used by `GET /diagnostics` (spec 6.1)."""

import sqlite3
from pathlib import Path

import structlog

from mnemora.core.diagnostics import (
    DiagnosticsResponse,
    EmbeddingDiagnostics,
    MigrationsDiagnostics,
)
from mnemora.embeddings.manifest import (
    DEFAULT_MANIFEST_PATH,
    DEFAULT_MODEL_ROOT,
    load_manifest,
    manifest_model_dir,
    manifest_runtime,
    verify_manifest_files_cached,
)
from mnemora.infra.embeddings.onnx_provider import (
    DEFAULT_MAX_SEQUENCE_LENGTH,
    RUNTIME_PREFERENCE,
    build_onnx_profile,
)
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


_EMBEDDING_TABLES = ("embedding_profiles", "embedding_cache", "embedding_vectors")


def _present_tables(connection: sqlite3.Connection) -> set[str]:
    placeholders = ", ".join("?" for _ in _EMBEDDING_TABLES)
    rows = connection.execute(
        f"SELECT name FROM sqlite_master WHERE type = 'table' AND name IN ({placeholders})",
        _EMBEDDING_TABLES,
    ).fetchall()
    return {str(row[0]) for row in rows}


def _table_count(connection: sqlite3.Connection, table: str, present: set[str]) -> int:
    if table not in present:
        return 0
    row = connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()
    return 0 if row is None else int(row[0])


def _embedding_tables(connection: sqlite3.Connection) -> tuple[bool, int, int, int]:
    present = _present_tables(connection)
    return (
        all(table in present for table in _EMBEDDING_TABLES),
        _table_count(connection, "embedding_profiles", present),
        _table_count(connection, "embedding_vectors", present),
        _table_count(connection, "embedding_cache", present),
    )


def _manifest_status(
    manifest_path: Path, model_root: Path
) -> tuple[bool, str | None, str | None, str | None]:
    try:
        manifest = load_manifest(manifest_path)
    except (OSError, ValueError) as exc:
        logger.warning("embeddings.manifest_unavailable", error=str(exc))
        return False, None, None, None
    directory = manifest_model_dir(manifest, model_root)
    if not directory.is_dir():
        return False, manifest.model_id, None, None
    issues = verify_manifest_files_cached(manifest, directory)
    if issues:
        logger.warning("embeddings.manifest_verification_failed", issues=len(issues))
        return False, manifest.model_id, None, None
    for runtime_id in RUNTIME_PREFERENCE:
        runtime = manifest_runtime(manifest, runtime_id)
        if runtime is None or not (directory / runtime.model_file).is_file():
            continue
        profile = build_onnx_profile(
            manifest, runtime, max_sequence_length=DEFAULT_MAX_SEQUENCE_LENGTH
        )
        return True, manifest.model_id, profile.runtime, profile.precision
    return True, manifest.model_id, None, None


def collect_diagnostics(
    database_path: Path,
    *,
    busy_timeout_ms: int,
    manifest_path: Path | None = None,
    model_root: Path | None = None,
) -> DiagnosticsResponse:
    """Probe SQLite configuration, integrity, migrations, extensions and embeddings."""
    resolved_manifest_path = DEFAULT_MANIFEST_PATH if manifest_path is None else manifest_path
    resolved_model_root = DEFAULT_MODEL_ROOT if model_root is None else model_root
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
        tables_present, profiles, vectors, cache_entries = _embedding_tables(connection)
        manifest_verified, model_directory, active_runtime, active_precision = _manifest_status(
            resolved_manifest_path, resolved_model_root
        )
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
            embeddings=EmbeddingDiagnostics(
                tables_present=tables_present,
                profile_count=profiles,
                vector_count=vectors,
                cache_entries=cache_entries,
                manifest_verified=manifest_verified,
                model_directory=model_directory,
                active_runtime=active_runtime,
                active_precision=active_precision,
            ),
        )
    finally:
        connection.close()
