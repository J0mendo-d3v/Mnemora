"""SQLite repository for authorized code projects (`code_projects`, S8, D5)."""

import json
from dataclasses import dataclass
from typing import ClassVar

from mnemora.code_intel.kinds import Language
from mnemora.infra.sqlite.repository import Repository


@dataclass(frozen=True, slots=True)
class CodeProjectRecord:
    """Stored authorized project root and discovery configuration."""

    tenant_id: str
    project_id: str
    canonical_root: str
    languages: tuple[Language, ...]
    extra_ignores: tuple[str, ...]
    created_at: str
    updated_at: str


class SqliteCodeProjectRepository(Repository):
    """Persistence for `code_projects` scoped by tenant and project."""

    tables: ClassVar[tuple[str, ...]] = ("code_projects",)

    def upsert_project(self, project: CodeProjectRecord) -> None:
        self.connection.execute(
            """
            INSERT INTO code_projects (
                tenant_id, project_id, canonical_root, languages, extra_ignores,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (tenant_id, project_id) DO UPDATE SET
                canonical_root = excluded.canonical_root,
                languages = excluded.languages,
                extra_ignores = excluded.extra_ignores,
                updated_at = excluded.updated_at
            """,
            (
                project.tenant_id,
                project.project_id,
                project.canonical_root,
                json.dumps([language.value for language in project.languages]),
                json.dumps(list(project.extra_ignores)),
                project.created_at,
                project.updated_at,
            ),
        )

    def get_project(self, tenant_id: str, project_id: str) -> CodeProjectRecord | None:
        row = self.connection.execute(
            """
            SELECT tenant_id, project_id, canonical_root, languages, extra_ignores,
                   created_at, updated_at
            FROM code_projects
            WHERE tenant_id = ? AND project_id = ?
            """,
            (tenant_id, project_id),
        ).fetchone()
        if row is None:
            return None
        raw_languages = json.loads(str(row["languages"]))
        assert isinstance(raw_languages, list)
        raw_ignores = json.loads(str(row["extra_ignores"]))
        assert isinstance(raw_ignores, list)
        return CodeProjectRecord(
            tenant_id=str(row["tenant_id"]),
            project_id=str(row["project_id"]),
            canonical_root=str(row["canonical_root"]),
            languages=tuple(Language(str(item)) for item in raw_languages),
            extra_ignores=tuple(str(item) for item in raw_ignores),
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )
