"""Contract tests for the `/diagnostics` endpoint and startup migrations."""

import hashlib
import json
import os
import sqlite3
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import mnemora.embeddings.manifest as manifest_module
import mnemora.infra.sqlite.diagnostics as diagnostics_module
from mnemora.api import create_app
from mnemora.config.settings import Settings
from mnemora.curator.service import CuratorService
from mnemora.embeddings.fake import FakeEmbeddingProvider
from mnemora.embeddings.indexing import EmbeddingIndexService
from mnemora.embeddings.service import CachedEmbeddingService
from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.diagnostics import collect_diagnostics
from mnemora.infra.sqlite.embedding_cache import SqliteEmbeddingCacheRepository
from mnemora.infra.sqlite.embedding_vectors import SqliteEmbeddingVectorStore
from mnemora.infra.sqlite.memory_repository import SqliteMemoryVersionRepository
from mnemora.infra.sqlite.memory_uow import SqliteMemoryUnitOfWork
from mnemora.infra.sqlite.migrations import apply_migrations
from mnemora.memory.enums import Confidence, MemoryType
from mnemora.memory.ingest import IngestRequest
from mnemora.memory.normalization import content_hash


def test_diagnostics_endpoint_reports_sqlite_state(tmp_settings: Settings) -> None:
    app = create_app(tmp_settings)

    with TestClient(app, base_url="http://127.0.0.1") as client:
        response = client.get("/diagnostics")

    assert response.status_code == 200
    body = response.json()
    assert body["sqlite_version"] == sqlite3.sqlite_version
    assert body["journal_mode"] == "wal"
    assert body["foreign_keys"] is True
    assert body["busy_timeout_ms"] == tmp_settings.sqlite_busy_timeout_ms
    assert body["integrity_check"] == "ok"
    assert body["migrations"]["applied"] >= 1
    assert body["migrations"]["latest_version"] >= 1
    assert body["migrations"]["latest_name"]
    assert body["fts5_available"] is True
    assert isinstance(body["vector_extension_available"], bool)
    if body["vector_extension_available"]:
        assert body["vector_version"]
    embeddings = body["embeddings"]
    assert embeddings["tables_present"] is True
    assert embeddings["profile_count"] == 0
    assert embeddings["vector_count"] == 0
    assert embeddings["cache_entries"] == 0
    assert isinstance(embeddings["manifest_verified"], bool)
    assert embeddings["model_directory"] == "granite-embedding-97m-multilingual-r2"
    assert str(Path.home()) not in response.text
    if embeddings["manifest_verified"]:
        assert embeddings["active_runtime"] == "onnxruntime-cpu"
        assert embeddings["active_precision"]


def test_app_startup_applies_migrations_to_settings_database(tmp_path: Path) -> None:
    settings = Settings(
        database_path=tmp_path / "fresh" / "nested" / "mnemora.db",
        sqlite_busy_timeout_ms=1000,
    )

    create_app(settings)

    assert settings.database_path.is_file()
    connection = connect(settings.database_path, busy_timeout_ms=1000)
    try:
        versions = [
            row[0]
            for row in connection.execute("SELECT version FROM schema_migrations ORDER BY version")
        ]
    finally:
        connection.close()
    assert versions == [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13]


def _index_one_memory(connection: sqlite3.Connection) -> None:
    provider = FakeEmbeddingProvider()
    cache = SqliteEmbeddingCacheRepository(connection)
    embeddings = CachedEmbeddingService(provider, cache)
    store = SqliteEmbeddingVectorStore(connection)
    indexer = EmbeddingIndexService(embeddings, store)
    curator = CuratorService(SqliteMemoryUnitOfWork(connection))
    content = "diagnostics embedding sentinel"
    result = curator.ingest(
        IngestRequest(
            tenant_id="default",
            project_id="proj-1",
            memory_type=MemoryType.PROJECT_MEMORY,
            content=content,
            content_hash=content_hash(content),
            actor="developer",
            session_id="session-1",
            harness="pi",
            event_type="observation",
            confidence=Confidence.MEDIUM,
            source_type="session",
            artifact_ref="artifact-1",
            evidence_type="artifact",
            evidence_refs=("artifact-1",),
            observed_at=datetime(2026, 2, 3, tzinfo=UTC),
            idempotency_key="diagnostics-key",
        )
    )
    assert result.version_id is not None
    version = SqliteMemoryVersionRepository(connection).get(result.version_id)
    assert version is not None
    indexer.index_version(version)


def _write_manifest_and_model(tmp_path: Path, *, payload: bytes) -> tuple[Path, Path]:
    model_id = "tiny-embedding-model"
    revision = "a" * 40
    model_root = tmp_path / "models"
    model_dir = model_root / model_id / revision
    model_file = model_dir / "onnx" / "model.onnx"
    model_file.parent.mkdir(parents=True)
    model_file.write_bytes(payload)
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                "model": {
                    "id": model_id,
                    "repo_id": "example/tiny-embedding-model",
                    "revision": revision,
                    "dimensions": 384,
                    "normalization": "l2",
                    "preprocessing_version": "tiny-v1",
                },
                "installed_size_bytes": len(payload),
                "files": [
                    {
                        "path": "onnx/model.onnx",
                        "size_bytes": len(payload),
                        "sha256": hashlib.sha256(payload).hexdigest(),
                        "role": "onnx-fp32",
                        "runtimes": ["onnx_int8"],
                    }
                ],
                "runtimes": {
                    "onnx_int8": {
                        "engine": "onnxruntime",
                        "version": "1.0.0",
                        "model_file": "onnx/model.onnx",
                        "precision": "int8-test",
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    return manifest_path, model_root


def test_collect_diagnostics_reports_embedding_counts_and_manifest_state(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "diagnostics.db"
    connection = connect(database_path, busy_timeout_ms=1000)
    apply_migrations(connection)
    try:
        _index_one_memory(connection)
    finally:
        connection.close()
    payload = b"tiny weights"
    manifest_path, model_root = _write_manifest_and_model(tmp_path, payload=payload)

    verified = collect_diagnostics(
        database_path,
        busy_timeout_ms=1000,
        manifest_path=manifest_path,
        model_root=model_root,
    )

    assert verified.embeddings.tables_present is True
    assert verified.embeddings.profile_count == 1
    assert verified.embeddings.vector_count == 1
    assert verified.embeddings.cache_entries == 1
    assert verified.embeddings.manifest_verified is True
    assert verified.embeddings.model_directory == "tiny-embedding-model"
    assert verified.embeddings.active_runtime == "onnxruntime-cpu"
    assert verified.embeddings.active_precision == "int8-test"
    assert "diagnostics embedding sentinel" not in verified.model_dump_json()
    assert str(tmp_path) not in verified.model_dump_json()

    model_file = model_root / "tiny-embedding-model" / ("a" * 40) / "onnx" / "model.onnx"
    model_file.write_bytes(b"tampered")
    tampered = collect_diagnostics(
        database_path,
        busy_timeout_ms=1000,
        manifest_path=manifest_path,
        model_root=model_root,
    )
    assert tampered.embeddings.manifest_verified is False
    assert tampered.embeddings.active_runtime is None
    assert tampered.embeddings.active_precision is None
    assert tampered.embeddings.profile_count == 1
    assert tampered.embeddings.vector_count == 1
    assert tampered.embeddings.cache_entries == 1


def test_collect_diagnostics_reports_truncation_without_hashing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database_path = tmp_path / "diagnostics.db"
    connection = connect(database_path, busy_timeout_ms=1000)
    apply_migrations(connection)
    connection.close()
    payload = b"tiny weights"
    manifest_path, model_root = _write_manifest_and_model(tmp_path, payload=payload)
    model_file = model_root / "tiny-embedding-model" / ("a" * 40) / "onnx" / "model.onnx"
    model_file.write_bytes(payload[:4])
    calls = 0

    def fail_if_hashed(path: Path) -> str:
        nonlocal calls
        calls += 1
        raise AssertionError(f"must not hash truncated file: {path}")

    monkeypatch.setattr(manifest_module, "_sha256", fail_if_hashed)

    result = collect_diagnostics(
        database_path,
        busy_timeout_ms=1000,
        manifest_path=manifest_path,
        model_root=model_root,
    )

    assert calls == 0
    assert result.embeddings.manifest_verified is False
    assert result.embeddings.active_runtime is None
    assert result.embeddings.active_precision is None


def test_collect_diagnostics_reports_missing_model_dir_without_hashing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database_path = tmp_path / "diagnostics.db"
    connection = connect(database_path, busy_timeout_ms=1000)
    apply_migrations(connection)
    connection.close()
    manifest_path, _model_root = _write_manifest_and_model(tmp_path, payload=b"tiny weights")
    absent_root = tmp_path / "absent-models"
    calls = 0

    def fail_if_hashed(path: Path) -> str:
        nonlocal calls
        calls += 1
        raise AssertionError(f"must not hash without model dir: {path}")

    monkeypatch.setattr(manifest_module, "_sha256", fail_if_hashed)

    result = collect_diagnostics(
        database_path,
        busy_timeout_ms=1000,
        manifest_path=manifest_path,
        model_root=absent_root,
    )

    assert calls == 0
    assert result.embeddings.manifest_verified is False
    assert result.embeddings.model_directory == "tiny-embedding-model"
    assert result.embeddings.active_runtime is None
    assert result.embeddings.active_precision is None


def test_collect_diagnostics_rehashes_changed_file_and_reports_issue(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database_path = tmp_path / "diagnostics.db"
    connection = connect(database_path, busy_timeout_ms=1000)
    apply_migrations(connection)
    connection.close()
    payload = b"tiny weights"
    manifest_path, model_root = _write_manifest_and_model(tmp_path, payload=payload)
    model_file = model_root / "tiny-embedding-model" / ("a" * 40) / "onnx" / "model.onnx"
    original = manifest_module._sha256
    calls = 0

    def counting(path: Path) -> str:
        nonlocal calls
        calls += 1
        return original(path)

    monkeypatch.setattr(manifest_module, "_sha256", counting)

    first = collect_diagnostics(
        database_path,
        busy_timeout_ms=1000,
        manifest_path=manifest_path,
        model_root=model_root,
    )
    assert first.embeddings.manifest_verified is True
    assert calls == 1
    second = collect_diagnostics(
        database_path,
        busy_timeout_ms=1000,
        manifest_path=manifest_path,
        model_root=model_root,
    )
    assert second.embeddings.manifest_verified is True
    assert calls == 1

    tampered = b"evil weights"
    assert len(tampered) == len(payload)
    model_file.write_bytes(tampered)
    stat_result = model_file.stat()
    os.utime(model_file, ns=(stat_result.st_atime_ns, stat_result.st_mtime_ns + 1_000_000_000))

    tampered_result = collect_diagnostics(
        database_path,
        busy_timeout_ms=1000,
        manifest_path=manifest_path,
        model_root=model_root,
    )
    assert calls == 2
    assert tampered_result.embeddings.manifest_verified is False
    assert tampered_result.embeddings.active_runtime is None
    assert tampered_result.embeddings.active_precision is None


def test_diagnostics_endpoint_second_request_is_cheap(
    tmp_settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = b"tiny weights"
    manifest_path, model_root = _write_manifest_and_model(tmp_path, payload=payload)
    monkeypatch.setattr(diagnostics_module, "DEFAULT_MANIFEST_PATH", manifest_path)
    monkeypatch.setattr(diagnostics_module, "DEFAULT_MODEL_ROOT", model_root)
    original = manifest_module._sha256
    calls = 0

    def slow_counting(path: Path) -> str:
        nonlocal calls
        calls += 1
        time.sleep(0.3)
        return original(path)

    monkeypatch.setattr(manifest_module, "_sha256", slow_counting)
    app = create_app(tmp_settings)

    with TestClient(app, base_url="http://127.0.0.1") as client:
        first = client.get("/diagnostics")
        assert first.status_code == 200
        assert first.json()["embeddings"]["manifest_verified"] is True
        assert calls == 1
        started = time.perf_counter()
        second = client.get("/diagnostics")
        elapsed = time.perf_counter() - started

    assert second.status_code == 200
    assert second.json() == first.json()
    assert calls == 1
    assert elapsed < 0.25
