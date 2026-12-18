"""Tests for the repository base pattern."""

from pathlib import Path

from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.migrations import apply_migrations
from mnemora.infra.sqlite.repository import Repository


class AuditEventRepository(Repository):
    tables = ("audit_events",)

    def record(
        self,
        event_id: str,
        event_type: str,
        *,
        tenant_id: str | None = None,
        project_id: str | None = None,
    ) -> None:
        with self.transaction():
            self.connection.execute(
                """
                INSERT INTO audit_events (id, tenant_id, project_id, event_type, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (event_id, tenant_id, project_id, event_type, "2026-01-01T00:00:00+00:00"),
            )

    def event_ids(self) -> list[str]:
        rows = self.connection.execute("SELECT id FROM audit_events ORDER BY id")
        return [str(row[0]) for row in rows]


def test_repository_takes_caller_connection_and_owns_its_tables(tmp_path: Path) -> None:
    connection = connect(tmp_path / "db.sqlite", busy_timeout_ms=1000)
    try:
        apply_migrations(connection)
        repository = AuditEventRepository(connection)

        assert repository.tables == ("audit_events",)
        repository.record("evt-1", "startup", tenant_id="tenant-a", project_id="project-a")

        assert repository.event_ids() == ["evt-1"]
    finally:
        connection.close()
