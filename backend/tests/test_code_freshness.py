"""Freshness check and span verification tests (S9, S11, D8)."""

from __future__ import annotations

import contextlib
import errno
import hashlib
import os
from pathlib import Path
from typing import Any

import pytest

from code_index_support import (
    FixedClock,
    SpyFileSystem,
    build_services,
    open_database,
    register_project,
    table_snapshot,
)
from mnemora.code_intel.discovery import DiscoveredFile, DiscoveryResult
from mnemora.code_intel.extraction import SourceSpan
from mnemora.code_intel.filesystem import LocalFileSystem
from mnemora.code_intel.freshness import STALE, FreshnessStatus
from mnemora.code_intel.kinds import Language


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def test_indexer_and_freshness_use_rooted_reads_when_port_supports_them(
    tmp_path: Path,
) -> None:
    root = tmp_path / "repo"
    _write(root / "app" / "a.py", "def greet():\n    return 'hi'\n")
    spy = SpyFileSystem()
    registered = register_project(
        root, project_id="proj", languages=(Language.PYTHON,), file_system=spy
    )
    connection = open_database(tmp_path / "index.db")
    try:
        indexer, freshness = build_services(connection, file_system=spy, clock=FixedClock())
        indexer.index(registered)
        _write(root / "app" / "a.py", "def greet():\n    return 'bye'\n")
        freshness.check(registered)
        indexer.sync(registered)
        assert freshness.verify_span_text(registered, "app/a.py", SourceSpan(1, 1, 2, 1)) == (
            "def greet():\n    return 'bye'"
        )

        assert spy.rooted_reads
        assert spy.absolute_reads == []
    finally:
        connection.close()


class _StaticDiscovery:
    def __init__(self, relative_path: str, content: bytes) -> None:
        self._relative_path = relative_path
        self._content = content

    def discover(self, project: Any) -> DiscoveryResult:
        del project
        return DiscoveryResult(
            files=(
                DiscoveredFile(
                    relative_path=self._relative_path,
                    language=Language.PYTHON,
                    size=len(self._content),
                    sha256=hashlib.sha256(self._content).hexdigest(),
                    mtime_ns=1,
                ),
            ),
            skipped=(),
        )


@pytest.mark.skipif(not Path("/proc/self/fd").is_dir(), reason="requires /proc/self/fd")
def test_rooted_reads_refuse_file_on_different_device(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mnemora.code_intel import filesystem as filesystem_module

    root = tmp_path / "repo"
    content = "def greet():\n    return 'hi'\n"
    target = root / "app" / "a.py"
    _write(target, content)
    file_system = LocalFileSystem()
    registered = register_project(
        root, project_id="proj", languages=(Language.PYTHON,), file_system=file_system
    )
    connection = open_database(tmp_path / "index.db")
    try:
        indexer, freshness = build_services(connection, file_system=file_system, clock=FixedClock())
        indexer.index(registered)
        stored_span = SourceSpan(1, 1, 2, 1)
        assert freshness.verify_span_text(registered, "app/a.py", stored_span) != STALE

        real_fstat = os.fstat
        target_path = str(target.resolve())

        def differing_device_fstat(fd: int) -> os.stat_result:
            metadata = real_fstat(fd)
            try:
                descriptor_path = os.readlink(f"/proc/self/fd/{fd}")
            except OSError:
                return metadata
            if descriptor_path != target_path:
                return metadata
            return os.stat_result(
                (
                    metadata.st_mode,
                    metadata.st_ino,
                    metadata.st_dev + 1,
                    metadata.st_nlink,
                    metadata.st_uid,
                    metadata.st_gid,
                    metadata.st_size,
                    metadata.st_atime,
                    metadata.st_mtime,
                    metadata.st_ctime,
                )
            )

        monkeypatch.setattr(filesystem_module.os, "fstat", differing_device_fstat)

        with pytest.raises(OSError) as exc_info:
            list(file_system.read_chunks_in_root(registered.canonical_root, "app/a.py"))
        assert exc_info.value.errno == errno.EXDEV
        assert freshness.verify_span_text(registered, "app/a.py", stored_span) == STALE

        static_connection = open_database(tmp_path / "static.db")
        try:
            static_indexer, _ = build_services(
                static_connection,
                file_system=file_system,
                clock=FixedClock(),
                discovery=_StaticDiscovery("app/a.py", content.encode("utf-8")),
            )
            result = static_indexer.index(registered)
            assert result.counts.skipped == 1
            assert result.status == "PARTIAL"
            assert [entry.reason for entry in result.skipped_entries] == ["unreadable"]
            symbol_count = static_connection.execute(
                "SELECT COUNT(*) FROM code_symbols WHERE file_path = 'app/a.py'"
            ).fetchone()
            assert symbol_count is not None and int(symbol_count[0]) == 0
        finally:
            static_connection.close()
    finally:
        connection.close()


def test_freshness_lifecycle_synced_pending_synced_degraded(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    source_a = "def greet():\n    return 'hi'\n\nVALUE = 1\n"
    _write(root / "app" / "a.py", source_a)
    _write(root / "app" / "b.py", "def other():\n    return 2\n")
    spy = SpyFileSystem()
    registered = register_project(
        root, project_id="proj", languages=(Language.PYTHON,), file_system=spy
    )
    connection = open_database(tmp_path / "index.db")
    try:
        indexer, freshness = build_services(connection, file_system=spy, clock=FixedClock())
        indexer.index(registered)
        spy.reads.clear()

        synced = freshness.check(registered)
        assert synced.status == FreshnessStatus.SYNCED
        assert synced.last_run is not None
        assert synced.last_run.kind == "index"
        assert spy.reads == []
        before_check = table_snapshot(connection)

        _write(root / "app" / "a.py", "def greet():\n    return 'bye'\n\nVALUE = 1\n")
        spy.reads.clear()
        pending = freshness.check(registered)
        assert pending.status == FreshnessStatus.PENDING
        assert pending.modified == 1
        assert pending.created == 0
        assert pending.deleted == 0
        assert "app/a.py" in pending.sample_paths
        assert [Path(path).as_posix() for path in spy.reads] == [
            str((root / "app" / "a.py").resolve()).replace("\\", "/")
        ]
        assert table_snapshot(connection) == before_check

        indexer.sync(registered)
        spy.reads.clear()
        synced_again = freshness.check(registered)
        assert synced_again.status == FreshnessStatus.SYNCED
        assert spy.reads == []

        path_b = root / "app" / "b.py"
        stat = path_b.stat()
        os.utime(path_b, ns=(stat.st_atime_ns, stat.st_mtime_ns + 5_000_000_000))
        spy.reads.clear()
        mtime_only = freshness.check(registered)
        assert mtime_only.status == FreshnessStatus.SYNCED
        assert [Path(path).as_posix() for path in spy.reads] == [
            str(path_b.resolve()).replace("\\", "/")
        ]

        _write(root / "app" / "c.py", "def fresh():\n    return 3\n")
        created = freshness.check(registered)
        assert created.status == FreshnessStatus.PENDING
        assert created.created == 1
        assert "app/c.py" in created.sample_paths
        indexer.sync(registered)
        assert freshness.check(registered).status == FreshnessStatus.SYNCED

        (root / "app" / "c.py").unlink()
        deleted = freshness.check(registered)
        assert deleted.status == FreshnessStatus.PENDING
        assert deleted.deleted == 1
        assert "app/c.py" in deleted.sample_paths
        indexer.sync(registered)
        assert freshness.check(registered).status == FreshnessStatus.SYNCED

        _write(root / "app" / "a.py", "def greet(:\n    return 'broken'\n")
        indexer.sync(registered)
        degraded = freshness.check(registered)
        assert degraded.status == FreshnessStatus.DEGRADED
        assert degraded.parse_errors >= 1
        assert degraded.reasons
        assert degraded.last_run is not None
    finally:
        connection.close()


def test_freshness_reports_last_run_failure(tmp_path: Path) -> None:
    from mnemora.code_intel.indexer import IndexRootDiscoveryError

    root = tmp_path / "repo"
    root.mkdir()
    _write(root / "app" / "mod.py", "def value():\n    return 1\n")
    registered = register_project(root, project_id="proj", languages=(Language.PYTHON,))
    connection = open_database(tmp_path / "index.db")
    try:
        clock = FixedClock()
        indexer, freshness = build_services(connection, clock=clock)
        indexer.index(registered)
        clock.advance(1)
        root.rename(tmp_path / "gone")
        with contextlib.suppress(IndexRootDiscoveryError):
            indexer.sync(registered)
        # Restore a valid root so the freshness discovery itself succeeds while
        # the last recorded run is still FAILED.
        root.mkdir()
        _write(root / "app" / "mod.py", "def value():\n    return 1\n")
        report = freshness.check(registered)
        assert report.last_run is not None
        assert report.last_run.status == "FAILED"
        assert report.status == FreshnessStatus.DEGRADED
    finally:
        connection.close()


def test_freshness_reports_last_run_partial(tmp_path: Path) -> None:
    from mnemora.infra.sqlite.code_uow import SqliteCodeUnitOfWork

    root = tmp_path / "repo"
    root.mkdir()
    _write(root / "app" / "mod.py", "def value():\n    return 1\n")
    registered = register_project(root, project_id="proj", languages=(Language.PYTHON,))
    connection = open_database(tmp_path / "index.db")
    try:
        indexer, freshness = build_services(connection, clock=FixedClock())
        first = indexer.index(registered)
        with SqliteCodeUnitOfWork(connection).transaction() as repos:
            repos.runs.start_run(
                run_id="partial-run",
                tenant_id=registered.tenant_id,
                project_id=registered.project_id,
                kind="sync",
                started_at="2026-03-01T12:30:00+00:00",
            )
            repos.runs.finish_run(
                run_id="partial-run",
                tenant_id=registered.tenant_id,
                project_id=registered.project_id,
                status="PARTIAL",
                finished_at="2026-03-01T12:30:01+00:00",
                counts=first.counts,
                error_summary="one file failed",
            )
        report = freshness.check(registered)
        assert report.last_run is not None
        assert report.last_run.status == "PARTIAL"
        assert report.status == FreshnessStatus.DEGRADED
        assert "last_run_partial" in report.reasons
    finally:
        connection.close()


def test_freshness_cache_default_off_hit_invalidation_and_expiry(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    source = "def greet():\n    return 'hi'\n"
    _write(root / "app" / "a.py", source)
    registered = register_project(root, project_id="proj", languages=(Language.PYTHON,))
    connection = open_database(tmp_path / "index.db")
    try:
        clock = FixedClock()
        indexer, freshness = build_services(connection, clock=clock)
        indexer.index(registered)

        first = freshness.check(registered)
        second = freshness.check(registered)
        assert first.cached is False
        assert first.age_ms == 0
        assert second.cached is False
        assert second.age_ms == 0

        cached_indexer, cached_service = build_services(
            connection, clock=clock, freshness_cache_ms=1000
        )
        live = cached_service.check(registered)
        assert live.cached is False
        assert live.age_ms == 0

        clock.advance(0.25)
        hit = cached_service.check(registered)
        assert hit.cached is True
        assert hit.age_ms == 250
        assert hit.status == live.status

        clock.advance(0.8)
        expired = cached_service.check(registered)
        assert expired.cached is False
        assert expired.age_ms == 0

        clock.advance(0.1)
        hit_again = cached_service.check(registered)
        assert hit_again.cached is True
        assert hit_again.age_ms == 100

        _write(root / "app" / "a.py", "def greet():\n    return 'bye'\n")
        cached_indexer.sync(registered)
        after_sync = cached_service.check(registered)
        assert after_sync.cached is False
        assert after_sync.age_ms == 0
        assert after_sync.status == FreshnessStatus.SYNCED
    finally:
        connection.close()


def test_verify_span_text_returns_lines_and_stale_after_edit(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    source = "def greet():\n    return 'hi'\n\nVALUE = 1\n"
    _write(root / "app" / "a.py", source)
    registered = register_project(root, project_id="proj", languages=(Language.PYTHON,))
    connection = open_database(tmp_path / "index.db")
    try:
        indexer, freshness = build_services(connection, clock=FixedClock())
        indexer.index(registered)

        span = SourceSpan(1, 1, 2, 1)
        assert freshness.verify_span_text(registered, "app/a.py", span) == (
            "def greet():\n    return 'hi'"
        )
        assert freshness.verify_span_text(registered, "app/missing.py", span) == STALE
        assert freshness.verify_span_text(registered, "../outside.py", span) == STALE

        _write(root / "app" / "a.py", source + "# changed\n")
        assert freshness.verify_span_text(registered, "app/a.py", span) == STALE

        indexer.sync(registered)
        assert freshness.verify_span_text(registered, "app/a.py", span) == (
            "def greet():\n    return 'hi'"
        )
        assert freshness.verify_span_text(registered, "app/a.py", SourceSpan(99, 1, 99, 2)) == STALE
    finally:
        connection.close()


def test_verify_span_text_refuses_symlinked_file_without_reading_secret(
    tmp_path: Path,
) -> None:
    root = tmp_path / "repo"
    source = "def greet():\n    return 'hi'\n"
    target = root / "app" / "a.py"
    _write(target, source)
    secret_target = root / "secrets" / "hidden.py"
    _write(secret_target, source)
    spy = SpyFileSystem()
    registered = register_project(
        root, project_id="proj", languages=(Language.PYTHON,), file_system=spy
    )
    connection = open_database(tmp_path / "index.db")
    try:
        indexer, freshness = build_services(connection, file_system=spy, clock=FixedClock())
        indexer.index(registered)
        target.unlink()
        os.symlink(secret_target, target)
        spy.reads.clear()

        result = freshness.verify_span_text(registered, "app/a.py", SourceSpan(1, 1, 2, 1))

        assert result == STALE
        assert spy.reads == []
    finally:
        connection.close()


def test_verify_span_text_indexes_lines_by_newline_only(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    source = (
        "def first():\n"
        '    marker = "ff:\x0c vt:\x0b ls:\u2028 ps:\u2029 cr:\r end"\n'
        "    return 1\n"
        "\n"
        "def second():\n"
        "    return 2\n"
    )
    _write(root / "app" / "special.py", source)
    registered = register_project(root, project_id="proj", languages=(Language.PYTHON,))
    connection = open_database(tmp_path / "index.db")
    try:
        indexer, freshness = build_services(connection, clock=FixedClock())
        indexer.index(registered)
        lines = source.split("\n")
        spans = {
            str(row["qualified_name"]): SourceSpan(
                int(row["start_line"]),
                int(row["start_column"]),
                int(row["end_line"]),
                int(row["end_column"]),
            )
            for row in connection.execute(
                "SELECT qualified_name, start_line, start_column, end_line, end_column "
                "FROM code_symbols WHERE file_path = 'app/special.py'"
            ).fetchall()
        }

        for qualified in ("app.special.first", "app.special.second"):
            span = spans[qualified]
            expected = "\n".join(lines[span.start_line - 1 : span.end_line])
            actual = freshness.verify_span_text(registered, "app/special.py", span)
            assert actual != STALE
            assert actual == expected
        assert "def second" in freshness.verify_span_text(
            registered, "app/special.py", spans["app.special.second"]
        )

        shorter = SourceSpan(
            spans["app.special.second"].start_line, 1, spans["app.special.second"].start_line, 2
        )
        assert freshness.verify_span_text(registered, "app/special.py", shorter) == "def second():"
    finally:
        connection.close()
