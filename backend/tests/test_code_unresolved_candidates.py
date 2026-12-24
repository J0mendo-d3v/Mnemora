"""Tests for normalized unresolved-reference candidates (R4-001, S8, S9)."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from code_persistence_support import (
    NOW,
    PROJECT,
    TENANT,
    FailingConnection,
    count_rows,
    extracted_symbol,
    open_database,
    resolved_edge,
    save_file,
    save_project,
    save_symbol,
    unresolved_reference,
)
from mnemora.api import create_app
from mnemora.code_intel import Language, ResolutionConfidence, UnresolvedReason
from mnemora.config.settings import Settings
from mnemora.infra.sqlite.code_files import CodeFileRecord, SqliteCodeFileRepository
from mnemora.infra.sqlite.code_projects import CodeProjectRecord, SqliteCodeProjectRepository
from mnemora.infra.sqlite.code_queries import SqliteCodeQueryReadPort
from mnemora.infra.sqlite.code_symbols import SqliteCodeSymbolRepository
from mnemora.infra.sqlite.code_unresolved import SqliteCodeUnresolvedRefRepository
from mnemora.infra.sqlite.connection import connect, transaction


@pytest.fixture
def client(tmp_settings: Settings) -> Iterator[TestClient]:
    app = create_app(tmp_settings)
    with TestClient(app, base_url="http://127.0.0.1") as test_client:
        yield test_client


def test_migration_defines_candidates_table_indexes_and_cascade(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        table_names = {
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert "code_unresolved_candidates" in table_names
        columns = {
            str(row[1])
            for row in connection.execute(
                "PRAGMA table_info(code_unresolved_candidates)"
            ).fetchall()
        }
        assert {
            "tenant_id",
            "project_id",
            "unresolved_ref_id",
            "candidate_symbol_id",
            "candidate_qualified_name",
        } <= columns
        indexes = {
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'index'"
            ).fetchall()
        }
        assert {
            "idx_code_unresolved_candidates_symbol",
            "idx_code_unresolved_candidates_qualified",
        } <= indexes

        save_project(connection)
        save_file(connection, "app/main.py")
        main = save_symbol(connection)
        candidate = save_symbol(
            connection,
            relative_path="app/main.py",
            name="helper",
            qualified_name="app.main.helper",
        )
        connection.execute(
            """
            INSERT INTO code_unresolved_refs (
                tenant_id, project_id, source_symbol_id, kind, name, confidence,
                reason, candidates, evidence_source, strategy,
                ref_start_line, ref_start_column, ref_end_line, ref_end_column
            ) VALUES (?, ?, ?, 'CALLS', 'shared', 'AMBIGUOUS', 'multiple_candidates',
                      ?, 'ev', 'name_only', 1, 1, 1, 2)
            """,
            (TENANT, PROJECT, main, json.dumps([candidate])),
        )
        ref_id = int(connection.execute("SELECT id FROM code_unresolved_refs").fetchone()["id"])
        connection.execute(
            """
            INSERT INTO code_unresolved_candidates (
                tenant_id, project_id, unresolved_ref_id, candidate_symbol_id,
                candidate_qualified_name
            ) VALUES (?, ?, ?, ?, 'app.main.helper')
            """,
            (TENANT, PROJECT, ref_id, candidate),
        )
        connection.execute(
            "DELETE FROM code_files WHERE tenant_id = ? AND project_id = ?",
            (TENANT, PROJECT),
        )
        assert count_rows(connection, "code_unresolved_refs") == 0
        assert count_rows(connection, "code_unresolved_candidates") == 0
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        connection.close()


def _seed_two_functions(connection: sqlite3.Connection) -> tuple[str, str]:
    SqliteCodeProjectRepository(connection).upsert_project(
        CodeProjectRecord(
            tenant_id=TENANT,
            project_id=PROJECT,
            canonical_root="/tmp/authorized-project",
            languages=(),
            extra_ignores=(),
            created_at=NOW,
            updated_at=NOW,
        )
    )
    files = SqliteCodeFileRepository(connection)
    for path in ("app/callee.py", "app/caller.py"):
        files.save_file(
            CodeFileRecord(
                tenant_id=TENANT,
                project_id=PROJECT,
                relative_path=path,
                language=Language.PYTHON,
                size=42,
                sha256="a" * 64,
                status="INDEXED",
                indexed_at=NOW,
            )
        )
    symbols = SqliteCodeSymbolRepository(connection)
    symbols.replace_file_derived(
        tenant_id=TENANT,
        project_id=PROJECT,
        relative_path="app/callee.py",
        symbols=(
            extracted_symbol("fetch", "fetch", "app.callee.fetch", line=1),
            extracted_symbol("other", "other", "app.callee.other", line=5),
        ),
    )
    symbols.replace_file_derived(
        tenant_id=TENANT,
        project_id=PROJECT,
        relative_path="app/caller.py",
        symbols=(extracted_symbol("caller", "caller", "app.caller.caller", line=1),),
    )
    rows = connection.execute(
        "SELECT id, qualified_name FROM code_symbols ORDER BY qualified_name"
    ).fetchall()
    by_name = {str(row["qualified_name"]): str(row["id"]) for row in rows}
    return by_name["app.caller.caller"], by_name["app.callee.fetch"]


def test_repository_populates_candidates_for_ambiguous_and_target_removed(
    tmp_path: Path,
) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        caller, fetch = _seed_two_functions(connection)
        other = str(
            connection.execute(
                "SELECT id FROM code_symbols WHERE qualified_name = 'app.callee.other'"
            ).fetchone()["id"]
        )
        symbols = SqliteCodeSymbolRepository(connection)
        ambiguous = unresolved_reference(
            caller,
            "shared",
            confidence=ResolutionConfidence.AMBIGUOUS,
            reason=UnresolvedReason.MULTIPLE_CANDIDATES,
            candidates=tuple(sorted((fetch, other))),
        )
        symbols.replace_file_derived(
            tenant_id=TENANT,
            project_id=PROJECT,
            relative_path="app/caller.py",
            symbols=(extracted_symbol("caller", "caller", "app.caller.caller", line=1),),
            edges=(resolved_edge(caller, fetch),),
            unresolved=(ambiguous,),
        )
        rows = connection.execute(
            """
            SELECT c.candidate_symbol_id, c.candidate_qualified_name
            FROM code_unresolved_candidates c
            JOIN code_unresolved_refs u ON u.id = c.unresolved_ref_id
            WHERE u.source_symbol_id = ? AND u.name = 'shared'
            ORDER BY c.candidate_qualified_name
            """,
            (caller,),
        ).fetchall()
        assert [(str(row[0]), str(row[1])) for row in rows] == [
            (fetch, "app.callee.fetch"),
            (other, "app.callee.other"),
        ]

        symbols.replace_file_derived(
            tenant_id=TENANT,
            project_id=PROJECT,
            relative_path="app/callee.py",
            symbols=(extracted_symbol("other", "other", "app.callee.other", line=1),),
        )
        converted = connection.execute(
            """
            SELECT c.candidate_symbol_id, c.candidate_qualified_name, u.reason
            FROM code_unresolved_candidates c
            JOIN code_unresolved_refs u ON u.id = c.unresolved_ref_id
            WHERE u.source_symbol_id = ? AND u.name = 'app.callee.fetch'
            """,
            (caller,),
        ).fetchall()
        assert len(converted) == 1
        assert converted[0]["candidate_symbol_id"] is None
        assert str(converted[0]["candidate_qualified_name"]) == "app.callee.fetch"
        assert str(converted[0]["reason"]) == "target_removed"

        SqliteCodeFileRepository(connection).delete_file(TENANT, PROJECT, "app/caller.py")
        assert count_rows(connection, "code_unresolved_candidates") == 0
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        connection.close()


def test_candidate_index_matches_like_oracle_on_both_corpora(
    client: TestClient, tmp_settings: Settings
) -> None:
    from code_api_support import materialize
    from code_corpus_support import expected_manifest

    for project in ("python_project", "typescript_project"):
        root = materialize(project, tmp_settings.database_path.parent)
        manifest = expected_manifest(project)
        registered = client.put(
            f"/v1/projects/{project}/code",
            json={"root": str(root), "languages": list(manifest["languages"])},
        )
        assert registered.status_code == 200, registered.text
        indexed = client.post(f"/v1/projects/{project}/code/index")
        assert indexed.status_code == 200, indexed.text

    with connect(tmp_settings.database_path, busy_timeout_ms=1000) as conn:
        read_port = SqliteCodeQueryReadPort(conn)
        for project in ("python_project", "typescript_project"):
            manifest = expected_manifest(project)
            ambiguous = [
                item for item in manifest["unresolved_refs"] if item["confidence"] == "AMBIGUOUS"
            ]
            assert ambiguous
            candidate_names = sorted({name for item in ambiguous for name in item["candidates"]})
            placeholders = ", ".join("?" for _ in candidate_names)
            candidate_rows = conn.execute(
                f"""
                SELECT id, qualified_name FROM code_symbols
                WHERE tenant_id = 'default' AND project_id = ?
                  AND qualified_name IN ({placeholders})
                """,
                (project, *candidate_names),
            ).fetchall()
            candidate_ids = [str(row["id"]) for row in candidate_rows]
            assert len(candidate_ids) == len(candidate_names)
            for candidate_id in candidate_ids:
                result = read_port.unresolved_refs(
                    tenant_id="default",
                    project_id=project,
                    candidate_symbol_ids=[candidate_id],
                )
                assert result.references
                assert result.total == len(result.references)
                oracle_rows = conn.execute(
                    """
                    SELECT u.source_symbol_id, u.kind, u.name, u.confidence,
                           u.reason, u.candidates, s.qualified_name,
                           s.file_path
                    FROM code_unresolved_refs u
                    JOIN code_symbols s
                      ON s.id = u.source_symbol_id
                     AND s.tenant_id = u.tenant_id
                     AND s.project_id = u.project_id
                    WHERE u.tenant_id = ? AND u.project_id = ?
                      AND u.candidates LIKE ? ESCAPE '\\'
                    ORDER BY s.qualified_name, u.kind, u.name, u.confidence,
                             u.reason, u.ref_start_line, u.ref_start_column,
                             u.ref_end_line, u.ref_end_column, u.source_symbol_id
                    """,
                    ("default", project, f"%{candidate_id}%"),
                ).fetchall()
                name_rows = conn.execute(
                    "SELECT id, qualified_name FROM code_symbols "
                    "WHERE tenant_id = ? AND project_id = ?",
                    ("default", project),
                ).fetchall()
                names = {str(row["id"]): str(row["qualified_name"]) for row in name_rows}
                expected = []
                for row in oracle_rows:
                    raw = tuple(str(item) for item in json.loads(str(row["candidates"])))
                    mapped = tuple(sorted({names.get(item, item) for item in raw}))
                    expected.append(
                        (
                            str(row["source_symbol_id"]),
                            str(row["qualified_name"]),
                            str(row["file_path"]),
                            str(row["kind"]),
                            str(row["name"]),
                            str(row["confidence"]),
                            str(row["reason"]),
                            mapped,
                        )
                    )
                observed = [
                    (
                        item.source_id,
                        item.source_qualified_name,
                        item.source_file_path,
                        item.kind.value,
                        item.name,
                        item.confidence.value,
                        item.reason.value,
                        item.candidates,
                    )
                    for item in result.references
                ]
                assert observed == expected, (project, candidate_id)


def test_unresolved_candidates_query_uses_index_with_100k_rows(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        save_project(connection)
        save_file(connection, "app/main.py")
        source = save_symbol(connection)
        insert_sql = """
            INSERT INTO code_unresolved_refs (
                tenant_id, project_id, source_symbol_id, kind, name, confidence,
                reason, candidates, evidence_source, strategy,
                ref_start_line, ref_start_column, ref_end_line, ref_end_column
            ) VALUES (?, ?, ?, 'CALLS', ?, 'UNRESOLVED', 'external_dependency',
                      '[]', 'ev', 'name_only', 1, 1, 1, 2)
        """
        with transaction(connection):
            batch: list[tuple[object, ...]] = []
            for index in range(100_000):
                batch.append((TENANT, PROJECT, source, f"external_{index:06d}"))
                if len(batch) == 5000:
                    connection.executemany(insert_sql, batch)
                    batch.clear()
            if batch:
                connection.executemany(insert_sql, batch)
            for candidate_index in range(10):
                name = f"external_{candidate_index:06d}"
                candidate_id = f"node-{candidate_index:03d}"
                ref_id = int(
                    connection.execute(
                        "SELECT id FROM code_unresolved_refs WHERE name = ?", (name,)
                    ).fetchone()["id"]
                )
                connection.execute(
                    """
                    INSERT INTO code_unresolved_candidates (
                        tenant_id, project_id, unresolved_ref_id,
                        candidate_symbol_id, candidate_qualified_name
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    (TENANT, PROJECT, ref_id, candidate_id, f"pkg.{name}"),
                )
        node_ids = [f"node-{index:03d}" for index in range(500)]
        statements: list[str] = []
        connection.set_trace_callback(statements.append)
        try:
            read_port = SqliteCodeQueryReadPort(connection)
            result = read_port.unresolved_refs(
                tenant_id=TENANT,
                project_id=PROJECT,
                source_symbol_ids=node_ids,
                candidate_symbol_ids=node_ids,
                target_names=("no_such_target",),
                limit=5,
            )
        finally:
            connection.set_trace_callback(None)
        assert result.total == 10
        assert len(result.references) == 5
        assert [item.name for item in result.references] == [
            f"external_{index:06d}" for index in range(5)
        ]
        query = next(
            statement for statement in statements if "code_unresolved_candidates" in statement
        )
        plan = connection.execute(f"EXPLAIN QUERY PLAN {query}").fetchall()
        details = " | ".join(str(row["detail"]) for row in plan).lower()
        assert "code_unresolved_candidates" in details
        assert "idx_code_unresolved_candidates" in details
        assert "like" not in query.lower()
    finally:
        connection.close()


def test_replace_rolls_back_atomically_when_candidate_insert_fails(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        caller, fetch = _seed_two_functions(connection)
        other = str(
            connection.execute(
                "SELECT id FROM code_symbols WHERE qualified_name = 'app.callee.other'"
            ).fetchone()["id"]
        )
        tables = (
            "code_symbols",
            "code_edges",
            "code_unresolved_refs",
            "code_unresolved_candidates",
            "code_symbol_fts",
        )
        before = {
            table: sorted(
                tuple(row) for row in connection.execute(f"SELECT * FROM {table}").fetchall()
            )
            for table in tables
        }

        def fail_candidate(sql: str, parameters: Sequence[object] | Mapping[str, object]) -> bool:
            del parameters
            return sql.lstrip().upper().startswith("INSERT INTO CODE_UNRESOLVED_CANDIDATES")

        proxy = FailingConnection(connection, fail_candidate)
        symbols = SqliteCodeSymbolRepository(proxy)  # type: ignore[arg-type]
        ambiguous = unresolved_reference(
            caller,
            "shared",
            confidence=ResolutionConfidence.AMBIGUOUS,
            reason=UnresolvedReason.MULTIPLE_CANDIDATES,
            candidates=tuple(sorted((fetch, other))),
        )
        with pytest.raises(sqlite3.OperationalError, match="injected failure"):
            symbols.replace_file_derived(
                tenant_id=TENANT,
                project_id=PROJECT,
                relative_path="app/caller.py",
                symbols=(extracted_symbol("caller", "caller", "app.caller.caller", line=1),),
                unresolved=(ambiguous,),
            )
        assert proxy.injected == 1
        after = {
            table: sorted(
                tuple(row) for row in connection.execute(f"SELECT * FROM {table}").fetchall()
            )
            for table in tables
        }
        assert after == before
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        connection.close()


def test_unresolved_repo_add_many_populates_candidates(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        save_project(connection)
        save_file(connection, "app/main.py")
        source = save_symbol(connection)
        candidate = save_symbol(
            connection,
            relative_path="app/main.py",
            name="helper",
            qualified_name="app.main.helper",
        )
        repo = SqliteCodeUnresolvedRefRepository(connection)
        reference = unresolved_reference(
            source,
            "shared",
            confidence=ResolutionConfidence.AMBIGUOUS,
            reason=UnresolvedReason.MULTIPLE_CANDIDATES,
            candidates=tuple(sorted((candidate, "missing-candidate-id"))),
        )
        assert repo.add_many(TENANT, PROJECT, (reference,)) == 1
        rows = connection.execute(
            """
            SELECT candidate_symbol_id, candidate_qualified_name
            FROM code_unresolved_candidates ORDER BY candidate_qualified_name
            """
        ).fetchall()
        assert [tuple(row) for row in rows] == [
            (candidate, "app.main.helper"),
            ("missing-candidate-id", "missing-candidate-id"),
        ]
    finally:
        connection.close()
