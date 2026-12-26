"""Numbered SQL migrations runner with checksum verification (S4, S7)."""

import hashlib
import re
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from mnemora.code_intel.identifier_segments import symbol_segment_text
from mnemora.embeddings.normalization import embedding_content_hash
from mnemora.infra.sqlite.connection import connect, transaction
from mnemora.ingestion.sanitization import contains_secret_like

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"
_FILENAME_PATTERN = re.compile(r"^(\d{4,})_([a-z0-9_]+)\.sql$")

_CREATE_SCHEMA_MIGRATIONS = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    checksum TEXT NOT NULL,
    applied_at TEXT NOT NULL
)
"""


class MigrationError(RuntimeError):
    """Raised when a migration is malformed, drifts or fails to apply."""


@dataclass(frozen=True)
class Migration:
    """One numbered SQL migration file."""

    version: int
    name: str
    path: Path

    @property
    def checksum(self) -> str:
        return hashlib.sha256(self.path.read_bytes()).hexdigest()

    @property
    def sql(self) -> str:
        return self.path.read_text(encoding="utf-8")


@dataclass(frozen=True)
class MigrationState:
    """Applied migration summary."""

    applied_count: int
    latest_version: int | None = None
    latest_name: str | None = None


def discover_migrations(migrations_dir: Path = MIGRATIONS_DIR) -> list[Migration]:
    """List the numbered migration files in order, rejecting malformed names."""
    migrations: list[Migration] = []
    seen: dict[int, str] = {}
    for path in sorted(migrations_dir.glob("*.sql")):
        match = _FILENAME_PATTERN.match(path.name)
        if match is None:
            raise MigrationError(f"migration filename {path.name!r} does not match NNNN_name.sql")
        version = int(match.group(1))
        if version in seen:
            raise MigrationError(
                f"duplicate migration version {version}: {seen[version]!r} and {path.name!r}"
            )
        seen[version] = path.name
        migrations.append(Migration(version=version, name=match.group(2), path=path))
    migrations.sort(key=lambda migration: migration.version)
    return migrations


def _is_comment_only(text: str) -> bool:
    return all(not line.strip() or line.strip().startswith("--") for line in text.splitlines())


def _split_statements(sql: str) -> list[str]:
    """Split a SQL script into statements without using `executescript`.

    `executescript` commits any open transaction first, which would break the
    one-transaction-per-migration guarantee.
    """
    statements: list[str] = []
    buffer = ""
    for line in sql.splitlines(keepends=True):
        buffer += line
        if buffer.strip() and sqlite3.complete_statement(buffer):
            if not _is_comment_only(buffer):
                statements.append(buffer.strip())
            buffer = ""
    if buffer.strip() and not _is_comment_only(buffer):
        raise MigrationError("migration SQL ends with an incomplete statement")
    return statements


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


def _backfill_memory_version_embedding_hashes(connection: sqlite3.Connection) -> None:
    rows = connection.execute(
        "SELECT id, content FROM memory_versions WHERE embedding_content_hash = ''"
    ).fetchall()
    if not rows:
        return
    connection.executemany(
        "UPDATE memory_versions SET embedding_content_hash = ? WHERE id = ?",
        ((embedding_content_hash(str(row[1])), str(row[0])) for row in rows),
    )


def _backfill_code_symbol_segments(connection: sqlite3.Connection) -> None:
    rows = connection.execute(
        """
        SELECT rowid, id, tenant_id, project_id, name, qualified_name,
               signature, docstring
        FROM code_symbols
        ORDER BY rowid
        """
    ).fetchall()
    for row in rows:
        name = str(row["name"])
        qualified_name = str(row["qualified_name"])
        values: tuple[str | None, ...] = (
            name,
            qualified_name,
            None if row["signature"] is None else str(row["signature"]),
            None if row["docstring"] is None else str(row["docstring"]),
        )
        if any(value is not None and contains_secret_like(value) for value in values):
            continue
        segments = symbol_segment_text(name, qualified_name)
        connection.execute(
            """
            INSERT INTO code_symbol_segment_fts (
                rowid, symbol_id, tenant_id, project_id, segments
            ) VALUES (?, ?, ?, ?, ?)
            """,
            (
                int(row["rowid"]),
                str(row["id"]),
                str(row["tenant_id"]),
                str(row["project_id"]),
                segments,
            ),
        )


_POST_MIGRATION_STEPS: dict[tuple[int, str], Callable[[sqlite3.Connection], None]] = {
    (8, "memory_version_embedding_hash"): _backfill_memory_version_embedding_hashes,
    (25, "code_symbol_segments"): _backfill_code_symbol_segments,
}

# Table rebuilds must run with foreign_keys disabled outside the transaction;
# the runner restores the previous setting and checks integrity before
# committing.
_FOREIGN_KEYS_OFF_MIGRATIONS: frozenset[tuple[int, str]] = frozenset(
    {
        (12, "memory_reappearance"),
        (19, "memory_trust"),
    }
)

# Foreign key integrity checks for rebuild migrations are limited to the
# rebuilt table and its children, and only violations introduced by the
# migration abort: a pre-existing orphan in an unrelated table must not block
# startup.
_FOREIGN_KEY_CHECK_TABLES: dict[tuple[int, str], tuple[str, ...]] = {
    (12, "memory_reappearance"): (
        "memory_items",
        "memory_versions",
        "memory_sources",
        "memory_evidence",
        "memory_events",
        "memory_idempotency",
    ),
    (19, "memory_trust"): (
        "memory_items",
        "memory_evidence",
        "memory_proposals",
        "memory_proposal_decisions",
        "memory_proposal_inverses",
    ),
}


def _foreign_keys_enabled(connection: sqlite3.Connection) -> bool:
    row = connection.execute("PRAGMA foreign_keys").fetchone()
    return row is not None and bool(int(row[0]))


_ForeignKeyViolation = tuple[str, tuple[object, ...], str, int]


def _quote_identifier(name: str) -> str:
    return f'"{name.replace(chr(34), chr(34) * 2)}"'


def _primary_key_columns(connection: sqlite3.Connection, table: str) -> tuple[str, ...]:
    rows = connection.execute(f"PRAGMA table_info({_quote_identifier(table)})").fetchall()
    ordered = sorted(
        ((int(row[5]), str(row[1])) for row in rows if int(row[5]) > 0),
        key=lambda item: item[0],
    )
    return tuple(name for _, name in ordered)


def _violation_row_identity(
    connection: sqlite3.Connection, table: str, rowid: int
) -> tuple[object, ...]:
    # Rowid is not stable across table rebuilds (DROP/RENAME), so identify the
    # violating row by its primary key (or all of its column values when the
    # table has no declared primary key).
    columns = _primary_key_columns(connection, table)
    if not columns:
        columns = tuple(
            str(row[1])
            for row in connection.execute(
                f"PRAGMA table_info({_quote_identifier(table)})"
            ).fetchall()
        )
    selected = ", ".join(_quote_identifier(column) for column in columns)
    row = connection.execute(
        f"SELECT {selected} FROM {_quote_identifier(table)} WHERE rowid = ?", (rowid,)
    ).fetchone()
    if row is None:
        return ()
    return tuple(row)


def _foreign_key_violations(
    connection: sqlite3.Connection, tables: tuple[str, ...]
) -> set[_ForeignKeyViolation]:
    violations: set[_ForeignKeyViolation] = set()
    for table in tables:
        exists = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
        ).fetchone()
        if exists is None:
            continue
        for row in connection.execute(f"PRAGMA foreign_key_check({table})").fetchall():
            row_identity = _violation_row_identity(connection, str(row[0]), int(row[1]))
            violations.add((str(row[0]), row_identity, str(row[2]), int(row[3])))
    return violations


def _format_foreign_key_violations(violations: set[_ForeignKeyViolation]) -> str:
    ordered = sorted(violations, key=lambda item: (item[0], repr(item[1]), item[2], item[3]))
    return "; ".join(
        f"table {table} key {list(key)!r} references {parent} (fk {foreign_key})"
        for table, key, parent, foreign_key in ordered
    )


def _read_applied(connection: sqlite3.Connection) -> dict[int, tuple[str, str]]:
    rows = connection.execute("SELECT version, name, checksum FROM schema_migrations")
    return {int(row[0]): (str(row[1]), str(row[2])) for row in rows}


def read_migration_state(connection: sqlite3.Connection) -> MigrationState:
    """Read applied migration count and latest version, tolerating a fresh database."""
    exists = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'schema_migrations'"
    ).fetchone()
    if exists is None:
        return MigrationState(applied_count=0)
    rows = connection.execute(
        "SELECT version, name FROM schema_migrations ORDER BY version"
    ).fetchall()
    if not rows:
        return MigrationState(applied_count=0)
    latest = rows[-1]
    return MigrationState(
        applied_count=len(rows),
        latest_version=int(latest[0]),
        latest_name=str(latest[1]),
    )


def apply_migrations(
    connection: sqlite3.Connection, migrations_dir: Path = MIGRATIONS_DIR
) -> MigrationState:
    """Apply pending migrations, verifying the checksum of every applied one.

    Re-running is idempotent. Each pending migration runs in one transaction
    together with its `schema_migrations` row.
    """
    migrations = discover_migrations(migrations_dir)

    with transaction(connection):
        connection.execute(_CREATE_SCHEMA_MIGRATIONS)

    applied = _read_applied(connection)
    discovered = {migration.version: migration for migration in migrations}
    for version, (name, checksum) in sorted(applied.items()):
        migration = discovered.get(version)
        if migration is None:
            raise MigrationError(
                f"applied migration {version:04d}_{name} is missing from {migrations_dir}"
            )
        if migration.checksum != checksum:
            raise MigrationError(
                f"checksum drift for migration {version:04d}_{migration.name}: "
                f"applied {checksum} != current {migration.checksum}; the recorded checksum "
                "differs from the packaged file.\n"
                "restore the build or commit that created the database, or, for a "
                "disposable development database only, back up the database file first "
                "(`cp`) and recreate it. The database file also contains memory, embedding "
                "and audit data and must never be removed without a backup first."
            )

    pending = [migration for migration in migrations if migration.version not in applied]
    for migration in pending:
        try:
            statements = _split_statements(migration.sql)
        except MigrationError as exc:
            raise MigrationError(f"migration {migration.path.name}: {exc}") from exc
        key = (migration.version, migration.name)
        foreign_keys_off = key in _FOREIGN_KEYS_OFF_MIGRATIONS
        check_tables = _FOREIGN_KEY_CHECK_TABLES.get(key, ())
        previous_foreign_keys: bool | None = None
        if foreign_keys_off:
            previous_foreign_keys = _foreign_keys_enabled(connection)
            connection.execute("PRAGMA foreign_keys = OFF")
        try:
            with transaction(connection):
                violations_before = (
                    _foreign_key_violations(connection, check_tables) if check_tables else set()
                )
                for statement in statements:
                    connection.execute(statement)
                step = _POST_MIGRATION_STEPS.get(key)
                if step is not None:
                    step(connection)
                if check_tables:
                    new_violations = (
                        _foreign_key_violations(connection, check_tables) - violations_before
                    )
                    if new_violations:
                        raise MigrationError(
                            f"migration {migration.path.name} left foreign key violations: "
                            f"{_format_foreign_key_violations(new_violations)}"
                        )
                connection.execute(
                    """
                    INSERT INTO schema_migrations (version, name, checksum, applied_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (migration.version, migration.name, migration.checksum, _utc_now()),
                )
        except sqlite3.Error as exc:
            raise MigrationError(f"migration {migration.path.name} failed: {exc}") from exc
        finally:
            if foreign_keys_off and previous_foreign_keys is not None:
                connection.execute(
                    f"PRAGMA foreign_keys = {'ON' if previous_foreign_keys else 'OFF'}"
                )

    return read_migration_state(connection)


def initialize_database(database_path: Path, *, busy_timeout_ms: int) -> MigrationState:
    """Open the database with the runtime pragmas and apply pending migrations."""
    connection = connect(database_path, busy_timeout_ms=busy_timeout_ms)
    try:
        return apply_migrations(connection)
    finally:
        connection.close()
