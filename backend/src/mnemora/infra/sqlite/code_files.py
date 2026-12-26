"""SQLite repository for indexed file metadata (`code_files`, S8, S9, D6)."""

from dataclasses import dataclass
from typing import ClassVar

from mnemora.code_intel.kinds import Language
from mnemora.infra.sqlite.code_unresolved import convert_removed_target_references
from mnemora.infra.sqlite.repository import Repository


@dataclass(frozen=True, slots=True)
class CodeFileRecord:
    """One stored file row; never carries file content."""

    tenant_id: str
    project_id: str
    relative_path: str
    language: Language
    size: int
    sha256: str
    status: str
    indexed_at: str
    error: str | None = None
    mtime_ns: int | None = None
    resolution_pending: bool = False
    extractor_version: str = ""


@dataclass(frozen=True, slots=True)
class CodeFileFingerprint:
    """Cheap freshness fingerprint and status for one stored file (D8)."""

    relative_path: str
    language: Language
    size: int
    sha256: str
    status: str
    error: str | None
    mtime_ns: int | None
    indexed_at: str
    resolution_pending: bool = False
    extractor_version: str = ""


class SqliteCodeFileRepository(Repository):
    """Persistence for `code_files` and cascade-safe file deletion."""

    tables: ClassVar[tuple[str, ...]] = (
        "code_files",
        "code_symbols",
        "code_symbol_fts",
        "code_symbol_segment_fts",
    )

    def save_file(self, record: CodeFileRecord) -> None:
        self.connection.execute(
            """
            INSERT INTO code_files (
                tenant_id, project_id, relative_path, language, size, sha256,
                status, error, mtime_ns, indexed_at, resolution_pending,
                extractor_version
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (tenant_id, project_id, relative_path) DO UPDATE SET
                language = excluded.language,
                size = excluded.size,
                sha256 = excluded.sha256,
                status = excluded.status,
                error = excluded.error,
                mtime_ns = excluded.mtime_ns,
                indexed_at = excluded.indexed_at,
                resolution_pending = excluded.resolution_pending,
                extractor_version = excluded.extractor_version
            """,
            (
                record.tenant_id,
                record.project_id,
                record.relative_path,
                record.language.value,
                record.size,
                record.sha256,
                record.status,
                record.error,
                record.mtime_ns,
                record.indexed_at,
                1 if record.resolution_pending else 0,
                record.extractor_version,
            ),
        )

    def get_file(
        self, tenant_id: str, project_id: str, relative_path: str
    ) -> CodeFileRecord | None:
        row = self.connection.execute(
            """
            SELECT tenant_id, project_id, relative_path, language, size, sha256,
                   status, error, mtime_ns, indexed_at, resolution_pending,
                   extractor_version
            FROM code_files
            WHERE tenant_id = ? AND project_id = ? AND relative_path = ?
            """,
            (tenant_id, project_id, relative_path),
        ).fetchone()
        if row is None:
            return None
        return CodeFileRecord(
            tenant_id=str(row["tenant_id"]),
            project_id=str(row["project_id"]),
            relative_path=str(row["relative_path"]),
            language=Language(str(row["language"])),
            size=int(row["size"]),
            sha256=str(row["sha256"]),
            status=str(row["status"]),
            error=None if row["error"] is None else str(row["error"]),
            mtime_ns=None if row["mtime_ns"] is None else int(row["mtime_ns"]),
            indexed_at=str(row["indexed_at"]),
            resolution_pending=bool(int(row["resolution_pending"])),
            extractor_version=str(row["extractor_version"]),
        )

    def set_resolution_pending(
        self,
        tenant_id: str,
        project_id: str,
        relative_path: str,
        *,
        pending: bool,
    ) -> None:
        self.connection.execute(
            """
            UPDATE code_files
            SET resolution_pending = ?
            WHERE tenant_id = ? AND project_id = ? AND relative_path = ?
            """,
            (1 if pending else 0, tenant_id, project_id, relative_path),
        )

    def list_fingerprints(self, tenant_id: str, project_id: str) -> tuple[CodeFileFingerprint, ...]:
        rows = self.connection.execute(
            """
            SELECT relative_path, language, size, sha256, status, error,
                   mtime_ns, indexed_at, resolution_pending, extractor_version
            FROM code_files
            WHERE tenant_id = ? AND project_id = ?
            ORDER BY relative_path
            """,
            (tenant_id, project_id),
        ).fetchall()
        return tuple(
            CodeFileFingerprint(
                relative_path=str(row["relative_path"]),
                language=Language(str(row["language"])),
                size=int(row["size"]),
                sha256=str(row["sha256"]),
                status=str(row["status"]),
                error=None if row["error"] is None else str(row["error"]),
                mtime_ns=None if row["mtime_ns"] is None else int(row["mtime_ns"]),
                indexed_at=str(row["indexed_at"]),
                resolution_pending=bool(int(row["resolution_pending"])),
                extractor_version=str(row["extractor_version"]),
            )
            for row in rows
        )

    def delete_file(self, tenant_id: str, project_id: str, relative_path: str) -> bool:
        """Delete a file row and its derived rows inside one atomic savepoint.

        Incoming edges owned by OTHER files that pointed at a symbol of this
        file are converted into pending `target_removed` unresolved refs before
        the FK cascade removes the symbols. FTS rows mirror the
        `code_symbols` integer rowid and are removed by rowid.
        """
        with self.savepoint():
            rows = self.connection.execute(
                """
                SELECT id, rowid, qualified_name FROM code_symbols
                WHERE tenant_id = ? AND project_id = ? AND file_path = ?
                ORDER BY id
                """,
                (tenant_id, project_id, relative_path),
            ).fetchall()
            for row in rows:
                self.connection.execute(
                    """
                    DELETE FROM code_symbol_fts
                    WHERE rowid = ? AND symbol_id = ?
                    """,
                    (int(row["rowid"]), str(row["id"])),
                )
                self.connection.execute(
                    """
                    DELETE FROM code_symbol_segment_fts
                    WHERE rowid = ? AND symbol_id = ?
                    """,
                    (int(row["rowid"]), str(row["id"])),
                )
            if rows:
                convert_removed_target_references(
                    self.connection,
                    tenant_id=tenant_id,
                    project_id=project_id,
                    removed_symbols={str(row["id"]): str(row["qualified_name"]) for row in rows},
                    owned_symbol_ids={str(row["id"]) for row in rows},
                )
            cursor = self.connection.execute(
                """
                DELETE FROM code_files
                WHERE tenant_id = ? AND project_id = ? AND relative_path = ?
                """,
                (tenant_id, project_id, relative_path),
            )
            return cursor.rowcount > 0
