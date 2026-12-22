"""HTTP semantic retrieval and ingest indexing tests (T3, S3)."""

from __future__ import annotations

import errno
import sqlite3
import threading
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from structlog.testing import capture_logs

import mnemora.api.dependencies as dependencies_module
from advisor_api_support import context_payload, evaluate_payload
from context_engine_support import add_memory as seed_memory
from context_engine_support import open_database
from memory_api_support import connection as memory_connection
from memory_api_support import curator
from memory_api_support import payload as ingest_payload
from mnemora.api import create_app
from mnemora.config.settings import Settings
from mnemora.embeddings.errors import (
    EmbeddingModelUnavailableError,
    EmbeddingRuntimeUnavailableError,
    EmbeddingVectorStoreUnavailableError,
)
from mnemora.embeddings.fake import FakeEmbeddingProvider
from mnemora.embeddings.indexing import EmbeddingIndexService
from mnemora.embeddings.manifest import load_manifest, manifest_model_dir
from mnemora.embeddings.ports import EmbeddingHealth
from mnemora.embeddings.profile import EmbeddingProfile
from mnemora.embeddings.service import CachedEmbeddingService
from mnemora.embeddings.vectors import EmbeddingVector
from mnemora.infra.embeddings.onnx_provider import OnnxEmbeddingProvider
from mnemora.infra.embeddings.runtime import EmbeddingProviderRuntime, EmbeddingProviderState
from mnemora.infra.embeddings.vector_store_health import VectorStoreAvailability
from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.embedding_cache import SqliteEmbeddingCacheRepository
from mnemora.infra.sqlite.embedding_vectors import SqliteEmbeddingVectorStore
from mnemora.infra.sqlite.memory_uow import SqliteMemoryUnitOfWork
from mnemora.infra.sqlite.sqlite_vector import vector_extension_path

PROJECT = "proj-1"
OTHER_PROJECT = "proj-2"
OTHER_TENANT = "other-tenant"
SEMANTIC_ONLY = {"lexical": False, "semantic": True, "code": False}
SEMANTIC_AND_LEXICAL = {"lexical": True, "semantic": True, "code": False}


class TrackingProvider:
    """Deterministic fake provider recording calls, failures and cleanup."""

    def __init__(self, inner: FakeEmbeddingProvider | None = None) -> None:
        self.inner = inner or FakeEmbeddingProvider()
        self.document_calls: list[list[str]] = []
        self.query_calls: list[str] = []
        self.close_calls = 0
        self.fail_documents = False
        self.fail_query = False

    def embed_documents(
        self, items: Sequence[str], profile: EmbeddingProfile
    ) -> list[EmbeddingVector]:
        self.document_calls.append(list(items))
        if self.fail_documents:
            raise RuntimeError("document embedding failed")
        return self.inner.embed_documents(items, profile)

    def embed_query(self, query: str, profile: EmbeddingProfile) -> EmbeddingVector:
        self.query_calls.append(query)
        if self.fail_query:
            raise RuntimeError("query embedding failed")
        return self.inner.embed_query(query, profile)

    def get_profile(self) -> EmbeddingProfile:
        return self.inner.get_profile()

    def health_check(self) -> EmbeddingHealth:
        return self.inner.health_check()

    def close(self) -> None:
        self.close_calls += 1


class CountingFactory:
    """Factory that counts provider constructions and returns one instance."""

    def __init__(
        self,
        provider: TrackingProvider | None = None,
        error: Exception | None = None,
    ) -> None:
        self.provider = provider or TrackingProvider()
        self.error = error
        self.calls = 0

    def __call__(self) -> TrackingProvider:
        self.calls += 1
        if self.error is not None:
            raise self.error
        return self.provider


def _settings(tmp_path: Path, *, indexing: bool = False) -> Settings:
    return Settings(
        database_path=tmp_path / "semantic-http.db",
        sqlite_busy_timeout_ms=1000,
        embedding_indexing_enabled=indexing,
    )


def _connection(settings: Settings) -> sqlite3.Connection:
    return connect(settings.database_path, busy_timeout_ms=1000)


def _table_count(settings: Settings, table: str) -> int:
    connection = _connection(settings)
    try:
        row = connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()
        assert row is not None
        return int(row[0])
    finally:
        connection.close()


def _set_channels(
    client: TestClient,
    channels: dict[str, bool],
    *,
    project_id: str = PROJECT,
) -> None:
    response = client.put(
        f"/v1/projects/{project_id}/profile",
        json={"channels": channels},
    )
    assert response.status_code == 200, response.text


def _ingest(
    client: TestClient,
    content: str,
    *,
    key: str,
    project_id: str = PROJECT,
) -> str:
    response = client.post(
        "/v1/memory/ingest",
        json=ingest_payload(
            content=content,
            idempotency_key=key,
            project_id=project_id,
        ),
    )
    assert response.status_code == 201, response.text
    return str(response.json()["memory_id"])


def _promote(settings: Settings, *memory_ids: str) -> None:
    with curator(settings) as service:
        for memory_id in memory_ids:
            service.promote(memory_id, actor="reviewer")


def _memory_ids(body: dict[str, Any]) -> set[str]:
    ids: set[str] = set()
    for items in body["package"]["items_by_section"].values():
        for item in items:
            memory_id = item["provenance"]["memory_id"]
            if memory_id is not None:
                ids.add(str(memory_id))
    return ids


def _channel(body: dict[str, Any], name: str) -> dict[str, Any]:
    diagnostics = body.get("diagnostics", body)
    return next(item for item in diagnostics["channels"] if item["channel"] == name)


def test_context_build_returns_semantic_channel_when_provider_and_indexing_enabled(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path, indexing=True)
    factory = CountingFactory()
    app = create_app(settings, embedding_provider_factory=factory)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        _set_channels(client, SEMANTIC_ONLY)
        memory_id = _ingest(client, "billing retries use exponential backoff", key="sem-1")
        _promote(settings, memory_id)
        assert _table_count(settings, "embedding_vectors") == 1
        assert _table_count(settings, "embedding_cache") == 1

        response = client.post(
            "/v1/context/build",
            json=context_payload(
                query="retry policy for billing backoff",
                channels=SEMANTIC_ONLY,
            ),
        )

    assert response.status_code == 200, response.text
    body = response.json()
    assert _channel(body, "semantic")["used"] is True
    assert _channel(body, "semantic")["candidates"] == 1
    assert _memory_ids(body) == {memory_id}
    items = body["package"]["items_by_section"]["MEMORY"]
    assert "semantic" in items[0]["channel_scores"]


@pytest.mark.parametrize(
    ("factory_error", "expected_status", "expected_reason"),
    [
        (None, "disabled", "disabled"),
        (
            EmbeddingModelUnavailableError("model files missing"),
            "unavailable",
            "model_unavailable",
        ),
        (
            EmbeddingRuntimeUnavailableError("embeddings extra missing"),
            "unavailable",
            "runtime_unavailable",
        ),
        (RuntimeError("loader exploded"), "unavailable", "RuntimeError"),
    ],
    ids=["disabled", "model_missing", "runtime_missing", "load_failed"],
)
def test_context_build_degrades_without_500_when_provider_unavailable(
    tmp_path: Path,
    factory_error: Exception | None,
    expected_status: str,
    expected_reason: str,
) -> None:
    settings = _settings(tmp_path)
    if factory_error is None:

        def factory() -> Any:
            return None

    else:
        factory = CountingFactory(error=factory_error)
    app = create_app(settings, embedding_provider_factory=factory)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        _set_channels(client, SEMANTIC_AND_LEXICAL)
        memory_id = _ingest(client, "wal mode keeps writes durable", key="degrade-1")
        _promote(settings, memory_id)

        response = client.post(
            "/v1/context/build",
            json=context_payload(
                query="wal mode",
                channels=SEMANTIC_AND_LEXICAL,
            ),
        )
        diagnostics = client.get("/diagnostics")

    assert response.status_code == 200, response.text
    body = response.json()
    assert _channel(body, "semantic")["used"] is False
    assert _channel(body, "semantic")["reason"] == "provider_unavailable"
    assert _channel(body, "lexical")["used"] is True
    assert diagnostics.status_code == 200, diagnostics.text
    embeddings = diagnostics.json()["embeddings"]
    assert embeddings["provider_status"] == expected_status
    assert embeddings["provider_reason"] == expected_reason


def test_provider_encode_failure_degrades_and_logs_once(tmp_path: Path) -> None:
    settings = _settings(tmp_path, indexing=True)
    provider = TrackingProvider()
    factory = CountingFactory(provider)
    app = create_app(settings, embedding_provider_factory=factory)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        _set_channels(client, SEMANTIC_AND_LEXICAL)
        memory_id = _ingest(client, "wal mode keeps writes durable", key="encode-fail")
        _promote(settings, memory_id)
        provider.fail_query = True

        with capture_logs() as logs:
            response = client.post(
                "/v1/context/build",
                json=context_payload(query="wal mode", channels=SEMANTIC_AND_LEXICAL),
            )

    assert response.status_code == 200, response.text
    body = response.json()
    assert _channel(body, "semantic")["used"] is False
    assert _channel(body, "semantic")["reason"] == "unavailable:RuntimeError"
    assert _channel(body, "lexical")["used"] is True
    failures = [
        entry
        for entry in logs
        if entry.get("event") == "context.channel_unavailable"
        and entry.get("channel") == "semantic"
    ]
    assert len(failures) == 1
    assert failures[0]["error_class"] == "RuntimeError"
    assert "query embedding failed" not in str(logs)


def test_advisor_evaluate_uses_semantic_channel(tmp_path: Path) -> None:
    settings = _settings(tmp_path, indexing=True)
    factory = CountingFactory()
    app = create_app(settings, embedding_provider_factory=factory)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        _set_channels(client, SEMANTIC_ONLY)
        memory_id = _ingest(
            client,
            "should we adopt sqlite wal journaling for durable writes",
            key="advisor-sem-1",
        )
        _promote(settings, memory_id)

        response = client.post(
            "/v1/advisor/evaluate",
            json=evaluate_payload(question="sqlite wal journaling durable writes"),
        )

    assert response.status_code == 200, response.text
    body = response.json()
    unavailable = {item["channel"] for item in body["diagnostics"]["channels_unavailable"]}
    assert "semantic" not in unavailable
    assert memory_id in {item["locator"] for item in body["citations"]}


def test_ingest_indexes_vectors_only_when_setting_is_enabled(tmp_path: Path) -> None:
    enabled_settings = _settings(tmp_path / "enabled", indexing=True)
    enabled_provider = TrackingProvider()
    enabled_factory = CountingFactory(enabled_provider)
    app = create_app(enabled_settings, embedding_provider_factory=enabled_factory)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        memory_id = _ingest(client, "indexed over http", key="index-on")

    assert memory_id
    assert _table_count(enabled_settings, "embedding_vectors") == 1
    assert _table_count(enabled_settings, "embedding_cache") == 1
    assert enabled_provider.document_calls == [["indexed over http"]]
    assert enabled_factory.calls == 1

    disabled_settings = _settings(tmp_path / "disabled", indexing=False)
    disabled_factory = CountingFactory()
    app = create_app(disabled_settings, embedding_provider_factory=disabled_factory)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        disabled_memory_id = _ingest(client, "not indexed over http", key="index-off")

    assert disabled_memory_id
    assert _table_count(disabled_settings, "embedding_vectors") == 0
    assert _table_count(disabled_settings, "embedding_cache") == 0
    assert disabled_factory.calls == 0


def test_ingest_embedding_failure_keeps_memory_durable(tmp_path: Path) -> None:
    settings = _settings(tmp_path, indexing=True)
    provider = TrackingProvider()
    provider.fail_documents = True
    app = create_app(settings, embedding_provider_factory=CountingFactory(provider))
    with TestClient(app, base_url="http://127.0.0.1") as client:
        with capture_logs() as logs:
            response = client.post(
                "/v1/memory/ingest",
                json=ingest_payload(
                    content="durable despite index failure", idempotency_key="fail"
                ),
            )

        assert response.status_code == 201, response.text
        memory_id = str(response.json()["memory_id"])
        fetched = client.get(
            f"/v1/memory/{memory_id}",
            params={"project_id": PROJECT},
        )

    assert fetched.status_code == 200, fetched.text
    assert fetched.json()["content"] == "durable despite index failure"
    assert _table_count(settings, "memory_items") == 1
    assert _table_count(settings, "memory_fts") == 1
    assert _table_count(settings, "embedding_vectors") == 0
    assert _table_count(settings, "embedding_cache") == 0
    failures = [entry for entry in logs if entry.get("event") == "embedding.index_failed"]
    assert len(failures) == 1
    assert failures[0]["log_level"] == "warning"


def test_provider_loaded_once_across_requests_and_closed_on_shutdown(tmp_path: Path) -> None:
    settings = _settings(tmp_path, indexing=True)
    provider = TrackingProvider()
    factory = CountingFactory(provider)
    app = create_app(settings, embedding_provider_factory=factory)
    assert factory.calls == 0

    with TestClient(app, base_url="http://127.0.0.1") as client:
        assert factory.calls == 0
        _set_channels(client, SEMANTIC_AND_LEXICAL)
        for index in range(3):
            response = client.post(
                "/v1/context/build",
                json=context_payload(
                    query=f"wal mode {index}",
                    channels=SEMANTIC_AND_LEXICAL,
                ),
            )
            assert response.status_code == 200, response.text
        _ingest(client, "indexed once provider", key="once-1")
        evaluate = client.post("/v1/advisor/evaluate", json=evaluate_payload())
        assert evaluate.status_code == 200, evaluate.text
        diagnostics = client.get("/diagnostics")
        assert diagnostics.status_code == 200, diagnostics.text
        assert diagnostics.json()["embeddings"]["provider_status"] == "available"
        assert diagnostics.json()["embeddings"]["provider_reason"] is None
        assert factory.calls == 1
        assert provider.close_calls == 0

    assert factory.calls == 1
    assert provider.close_calls == 1


def test_provider_load_failure_is_logged_once_across_requests(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    factory = CountingFactory(error=EmbeddingModelUnavailableError("missing model"))
    app = create_app(settings, embedding_provider_factory=factory)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        _set_channels(client, SEMANTIC_AND_LEXICAL)
        with capture_logs() as logs:
            first = client.post(
                "/v1/context/build",
                json=context_payload(query="wal mode", channels=SEMANTIC_AND_LEXICAL),
            )
            second = client.post(
                "/v1/context/build",
                json=context_payload(query="wal mode again", channels=SEMANTIC_AND_LEXICAL),
            )

    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert _channel(first.json(), "semantic")["reason"] == "provider_unavailable"
    assert _channel(second.json(), "semantic")["reason"] == "provider_unavailable"
    assert factory.calls == 1
    provider_logs = [
        entry for entry in logs if entry.get("event") == "embeddings.provider_unavailable"
    ]
    assert len(provider_logs) == 1
    assert provider_logs[0]["log_level"] == "warning"
    assert "missing model" not in str(logs)


def test_semantic_results_keep_tenant_and_project_filtering(tmp_path: Path) -> None:
    settings = _settings(tmp_path, indexing=True)
    app = create_app(settings, embedding_provider_factory=CountingFactory())
    with TestClient(app, base_url="http://127.0.0.1") as client:
        _set_channels(client, SEMANTIC_ONLY)
        own = _ingest(client, "wal mode own semantic memory", key="scope-own")
        other_project = _ingest(
            client,
            "wal mode other project semantic memory",
            key="scope-project",
            project_id=OTHER_PROJECT,
        )
        _promote(settings, own, other_project)

        connection = open_database(settings.database_path)
        try:
            provider = FakeEmbeddingProvider()
            embeddings = CachedEmbeddingService(
                provider, SqliteEmbeddingCacheRepository(connection)
            )
            indexer = EmbeddingIndexService(embeddings, SqliteEmbeddingVectorStore(connection))
            other_tenant = seed_memory(
                connection,
                "wal mode other tenant semantic memory",
                tenant_id=OTHER_TENANT,
                project_id=PROJECT,
                embedding_index=indexer,
            )
        finally:
            connection.close()

        response = client.post(
            "/v1/context/build",
            json=context_payload(query="wal mode", channels=SEMANTIC_ONLY),
        )

    assert response.status_code == 200, response.text
    body = response.json()
    assert _memory_ids(body) == {own}
    assert other_project not in response.text
    assert other_tenant not in response.text
    assert "other project semantic memory" not in response.text
    assert "other tenant semantic memory" not in response.text
    assert body["diagnostics"]["scope_violations_dropped"] == 0


def test_provider_is_not_loaded_for_lexical_code_profile_advisor_or_diagnostics(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    factory = CountingFactory()
    app = create_app(settings, embedding_provider_factory=factory)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        _set_channels(client, {"lexical": True, "semantic": False, "code": True})
        profile = client.get(f"/v1/projects/{PROJECT}/profile")
        assert profile.status_code == 200, profile.text
        assert factory.calls == 0

        lexical_only = client.post(
            "/v1/context/build",
            json=context_payload(
                query="wal mode",
                channels={"lexical": True, "semantic": False, "code": False},
            ),
        )
        assert lexical_only.status_code == 200, lexical_only.text
        assert factory.calls == 0

        code_only = client.post(
            "/v1/context/build",
            json=context_payload(
                query="wal mode",
                channels={"lexical": False, "semantic": False, "code": True},
            ),
        )
        assert code_only.status_code == 200, code_only.text
        assert factory.calls == 0

        advisor = client.post("/v1/advisor/evaluate", json=evaluate_payload())
        assert advisor.status_code == 200, advisor.text
        assert factory.calls == 0

        diagnostics = client.get("/diagnostics")
        assert diagnostics.status_code == 200, diagnostics.text
        assert diagnostics.json()["embeddings"]["provider_status"] == "not_loaded"
        assert diagnostics.json()["embeddings"]["provider_reason"] is None
        assert factory.calls == 0

        _set_channels(client, SEMANTIC_ONLY)
        semantic = client.post(
            "/v1/context/build",
            json=context_payload(query="wal mode", channels=SEMANTIC_ONLY),
        )
        assert semantic.status_code == 200, semantic.text
        assert factory.calls == 1

        loaded = client.get("/diagnostics")
        assert loaded.status_code == 200, loaded.text
        assert loaded.json()["embeddings"]["provider_status"] == "available"
        assert factory.calls == 1


def test_vector_store_open_failure_logs_once_and_reports_degraded_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path, indexing=True)
    factory = CountingFactory()
    app = create_app(settings, embedding_provider_factory=factory)

    def failing_vector_store(connection: Any) -> Any:
        del connection
        raise sqlite3.OperationalError("no such module: vector0")

    monkeypatch.setattr(dependencies_module, "SqliteEmbeddingVectorStore", failing_vector_store)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        _set_channels(client, SEMANTIC_AND_LEXICAL)
        with capture_logs() as logs:
            memory_id = _ingest(client, "wal mode keeps writes durable", key="vec-fail")
            _promote(settings, memory_id)
            first = client.post(
                "/v1/context/build",
                json=context_payload(query="wal mode", channels=SEMANTIC_AND_LEXICAL),
            )
            second = client.post(
                "/v1/context/build",
                json=context_payload(query="wal mode again", channels=SEMANTIC_AND_LEXICAL),
            )
            diagnostics = client.get("/diagnostics")

    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    first_semantic = _channel(first.json(), "semantic")
    assert first_semantic["used"] is False
    assert first_semantic["reason"] == "unavailable:EmbeddingVectorStoreUnavailableError"
    assert _channel(first.json(), "lexical")["used"] is True
    assert diagnostics.status_code == 200, diagnostics.text
    embeddings = diagnostics.json()["embeddings"]
    assert embeddings["provider_status"] == "available"
    assert embeddings["provider_reason"] == "vector_store_unavailable"
    assert _table_count(settings, "memory_items") == 1
    assert _table_count(settings, "embedding_vectors") == 0
    failures = [
        entry for entry in logs if entry.get("event") == "embeddings.vector_store_unavailable"
    ]
    assert len(failures) == 1
    assert failures[0]["error_class"] == "OperationalError"
    assert "no such module" not in str(logs)
    assert factory.calls == 1


def test_state_reports_loading_without_blocking_during_slow_load() -> None:
    provider = TrackingProvider()
    started = threading.Event()
    release = threading.Event()

    def factory() -> TrackingProvider:
        started.set()
        assert release.wait(timeout=10)
        return provider

    runtime = EmbeddingProviderRuntime(factory=factory)
    with ThreadPoolExecutor(max_workers=2) as pool:
        loading = pool.submit(runtime.get_provider)
        assert started.wait(timeout=5)
        reader = pool.submit(runtime.state)
        try:
            observed = reader.result(timeout=2)
        except TimeoutError:
            release.set()
            loading.result(timeout=10)
            reader.result(timeout=10)
            pytest.fail("state() blocked while the provider factory was running")
        assert observed == EmbeddingProviderState(status="loading")
        release.set()
        assert loading.result(timeout=10) is provider
        assert runtime.state() == EmbeddingProviderState(status="available")
    runtime.close()
    assert provider.close_calls == 1


def test_concurrent_get_provider_waits_for_single_load() -> None:
    provider = TrackingProvider()
    calls = 0
    lock = threading.Lock()
    started = threading.Event()
    release = threading.Event()

    def factory() -> TrackingProvider:
        nonlocal calls
        with lock:
            calls += 1
        started.set()
        assert release.wait(timeout=10)
        return provider

    runtime = EmbeddingProviderRuntime(factory=factory)
    with ThreadPoolExecutor(max_workers=8) as pool:
        first = pool.submit(runtime.get_provider)
        assert started.wait(timeout=5)
        others = [pool.submit(runtime.get_provider) for _ in range(7)]
        release.set()
        results = [first.result(timeout=10)] + [item.result(timeout=10) for item in others]

    assert calls == 1
    assert results == [provider] * 8
    runtime.close()
    assert provider.close_calls == 1


def test_provider_load_failure_is_cached_and_logged_once() -> None:
    factory = CountingFactory(error=EmbeddingModelUnavailableError("missing model files"))
    runtime = EmbeddingProviderRuntime(factory=factory)
    with capture_logs() as logs:
        assert runtime.get_provider() is None
        assert runtime.get_provider() is None
        state = runtime.state()

    assert factory.calls == 1
    assert state == EmbeddingProviderState(status="unavailable", reason="model_unavailable")
    failures = [entry for entry in logs if entry.get("event") == "embeddings.provider_unavailable"]
    assert len(failures) == 1
    assert "missing model files" not in str(logs)


def test_close_during_load_releases_provider_after_load() -> None:
    provider = TrackingProvider()
    started = threading.Event()
    release = threading.Event()

    def factory() -> TrackingProvider:
        started.set()
        assert release.wait(timeout=10)
        return provider

    runtime = EmbeddingProviderRuntime(factory=factory)
    with ThreadPoolExecutor(max_workers=2) as pool:
        loading = pool.submit(runtime.get_provider)
        assert started.wait(timeout=5)
        closed = pool.submit(runtime.close)
        try:
            closed.result(timeout=2)
        except TimeoutError:
            release.set()
            loading.result(timeout=10)
            closed.result(timeout=10)
            pytest.fail("close() blocked while the provider factory was running")
        release.set()
        assert loading.result(timeout=10) is None
        assert runtime.state() == EmbeddingProviderState(status="unavailable", reason="closed")

    assert provider.close_calls == 1
    runtime.close()
    assert provider.close_calls == 1
    assert runtime.get_provider() is None
    assert runtime.state() == EmbeddingProviderState(status="unavailable", reason="closed")


class FatalLoadError(BaseException):
    """BaseException used to prove waiters are released on any load failure."""


def test_base_exception_in_factory_releases_waiters_and_marks_unavailable() -> None:
    started = threading.Event()
    release = threading.Event()
    loader_errors: list[BaseException] = []
    waiter_results: list[object] = []

    def factory() -> TrackingProvider:
        started.set()
        assert release.wait(timeout=10)
        raise FatalLoadError("fatal")

    runtime = EmbeddingProviderRuntime(factory=factory)

    def load() -> None:
        try:
            runtime.get_provider()
        except BaseException as exc:
            loader_errors.append(exc)

    def wait_for_provider() -> None:
        waiter_results.append(runtime.get_provider())

    loader = threading.Thread(target=load, daemon=True)
    loader.start()
    assert started.wait(timeout=5)
    waiters = [threading.Thread(target=wait_for_provider, daemon=True) for _ in range(2)]
    for thread in waiters:
        thread.start()
    release.set()
    loader.join(timeout=5)
    for thread in waiters:
        thread.join(timeout=5)

    assert not loader.is_alive()
    assert all(not thread.is_alive() for thread in waiters), "waiters blocked forever"
    assert len(loader_errors) == 1
    assert isinstance(loader_errors[0], FatalLoadError)
    assert waiter_results == [None, None]
    assert runtime.state() == EmbeddingProviderState(status="unavailable", reason="FatalLoadError")
    runtime.close()


def test_provider_loads_before_ingest_write_transaction_and_does_not_block_writers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path, indexing=True)
    provider = TrackingProvider()
    started = threading.Event()
    release = threading.Event()
    events: list[str] = []
    responses: list[Any] = []

    def factory() -> TrackingProvider:
        events.append("factory")
        started.set()
        assert release.wait(timeout=10)
        return provider

    original_transaction = SqliteMemoryUnitOfWork.transaction

    def recording_transaction(self: SqliteMemoryUnitOfWork, *args: Any, **kwargs: Any) -> Any:
        events.append("transaction")
        return original_transaction(self, *args, **kwargs)

    monkeypatch.setattr(SqliteMemoryUnitOfWork, "transaction", recording_transaction)
    app = create_app(settings, embedding_provider_factory=factory)
    with TestClient(app, base_url="http://127.0.0.1") as client:

        def ingest_first() -> None:
            responses.append(
                client.post(
                    "/v1/memory/ingest",
                    json=ingest_payload(content="slow indexed ingest", idempotency_key="slow-1"),
                )
            )

        worker = threading.Thread(target=ingest_first, daemon=True)
        worker.start()
        try:
            assert started.wait(timeout=5)
            assert events == ["factory"]
            with memory_connection(settings) as other_connection:
                other_id = seed_memory(other_connection, "concurrent writer memory", key="other-1")
            assert other_id
            assert events[0] == "factory"
        finally:
            release.set()
            worker.join(timeout=10)

        assert not worker.is_alive()
        assert responses and responses[0].status_code == 201, responses
        assert _table_count(settings, "memory_items") == 2
        assert _table_count(settings, "embedding_vectors") == 1


def test_provider_load_failure_still_allows_durable_indexed_ingest(tmp_path: Path) -> None:
    settings = _settings(tmp_path, indexing=True)
    factory = CountingFactory(error=EmbeddingModelUnavailableError("missing model"))
    app = create_app(settings, embedding_provider_factory=factory)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        with capture_logs() as logs:
            response = client.post(
                "/v1/memory/ingest",
                json=ingest_payload(content="durable without provider", idempotency_key="no-prov"),
            )
        diagnostics = client.get("/diagnostics")

    assert response.status_code == 201, response.text
    assert factory.calls == 1
    assert _table_count(settings, "memory_items") == 1
    assert _table_count(settings, "memory_fts") == 1
    assert _table_count(settings, "embedding_vectors") == 0
    assert _table_count(settings, "embedding_cache") == 0
    assert diagnostics.status_code == 200, diagnostics.text
    embeddings = diagnostics.json()["embeddings"]
    assert embeddings["provider_status"] == "unavailable"
    assert embeddings["provider_reason"] == "model_unavailable"
    unavailable_logs = [
        entry for entry in logs if entry.get("event") == "embeddings.provider_unavailable"
    ]
    assert len(unavailable_logs) == 1


def test_transient_vector_store_failure_recovers_after_cooldown_and_clears_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path, indexing=True)
    factory = CountingFactory()
    app = create_app(settings, embedding_provider_factory=factory)
    now = [100.0]
    app.state.vector_store_availability = VectorStoreAvailability(clock=lambda: now[0])
    original_store = dependencies_module.SqliteEmbeddingVectorStore
    attempts = {"count": 0}
    failing = {"enabled": False}

    def flaky_vector_store(connection: Any) -> Any:
        attempts["count"] += 1
        if failing["enabled"]:
            raise RuntimeError("vector store temporarily unavailable")
        return original_store(connection)

    monkeypatch.setattr(dependencies_module, "SqliteEmbeddingVectorStore", flaky_vector_store)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        _set_channels(client, SEMANTIC_AND_LEXICAL)
        memory_id = _ingest(client, "wal mode transient vector failure", key="transient-1")
        _promote(settings, memory_id)
        assert attempts["count"] == 1

        failing["enabled"] = True
        with capture_logs() as logs:
            first = client.post(
                "/v1/context/build",
                json=context_payload(query="wal mode", channels=SEMANTIC_AND_LEXICAL),
            )
            degraded = client.get("/diagnostics")
            attempts_after_failure = attempts["count"]
            during_cooldown = client.post(
                "/v1/context/build",
                json=context_payload(query="wal mode", channels=SEMANTIC_AND_LEXICAL),
            )
            attempts_during_cooldown = attempts["count"]
            now[0] += 31.0
            failing["enabled"] = False
            recovered = client.post(
                "/v1/context/build",
                json=context_payload(query="wal mode", channels=SEMANTIC_AND_LEXICAL),
            )
            after = client.get("/diagnostics")

    assert first.status_code == 200, first.text
    assert _channel(first.json(), "semantic")["reason"] == (
        "unavailable:EmbeddingVectorStoreUnavailableError"
    )
    assert degraded.status_code == 200, degraded.text
    assert degraded.json()["embeddings"]["provider_reason"] == "vector_store_unavailable"
    assert attempts_after_failure == 2
    assert during_cooldown.status_code == 200, during_cooldown.text
    assert _channel(during_cooldown.json(), "semantic")["reason"] == (
        "unavailable:EmbeddingVectorStoreUnavailableError"
    )
    assert attempts_during_cooldown == 2
    assert recovered.status_code == 200, recovered.text
    assert _channel(recovered.json(), "semantic")["used"] is True
    assert _channel(recovered.json(), "semantic")["candidates"] == 1
    assert attempts["count"] == 3
    assert after.status_code == 200, after.text
    assert after.json()["embeddings"]["provider_status"] == "available"
    assert after.json()["embeddings"]["provider_reason"] is None
    failures = [
        entry for entry in logs if entry.get("event") == "embeddings.vector_store_unavailable"
    ]
    assert len(failures) == 1
    assert factory.calls == 1


@pytest.mark.parametrize(
    ("failure_factory", "error_class"),
    [
        (lambda: sqlite3.OperationalError("no such module: vector0"), "OperationalError"),
        (
            lambda: sqlite3.OperationalError(
                f"{vector_extension_path()}.so: cannot open shared object file: "
                "No such file or directory"
            ),
            "OperationalError",
        ),
        (
            lambda: ModuleNotFoundError("No module named 'sqlite_vector'", name="sqlite_vector"),
            "ModuleNotFoundError",
        ),
        (
            lambda: AttributeError(
                "'sqlite3.Connection' object has no attribute 'enable_load_extension'"
            ),
            "AttributeError",
        ),
        (
            lambda: EmbeddingVectorStoreUnavailableError("vector store unavailable"),
            "EmbeddingVectorStoreUnavailableError",
        ),
    ],
)
def test_vector_store_availability_permanent_extension_failure_stays_latched(
    failure_factory: Any, error_class: str
) -> None:
    now = [100.0]
    availability = VectorStoreAvailability(clock=lambda: now[0])
    with capture_logs() as logs:
        availability.record_failure(failure_factory())
        assert availability.available() is False
        assert availability.should_attempt() is False
        now[0] += 3600.0
        assert availability.should_attempt() is False
        availability.record_failure(failure_factory())
    assert availability.available() is False
    failures = [
        entry for entry in logs if entry.get("event") == "embeddings.vector_store_unavailable"
    ]
    assert len(failures) == 1
    assert failures[0]["error_class"] == error_class


@pytest.mark.parametrize(
    "failure_factory",
    [
        lambda: OSError(errno.EMFILE, "Too many open files"),
        lambda: OSError(errno.ENOSPC, "No space left on device"),
        lambda: sqlite3.OperationalError("disk I/O error"),
        lambda: sqlite3.OperationalError("unable to open database file"),
    ],
    ids=["emfile", "enospc", "disk-io", "unable-to-open-database"],
)
def test_vector_store_availability_resource_and_io_errors_recover_after_cooldown(
    failure_factory: Any,
) -> None:
    now = [100.0]
    availability = VectorStoreAvailability(clock=lambda: now[0])
    with capture_logs() as logs:
        availability.record_failure(failure_factory())
        assert availability.available() is False
        assert availability.should_attempt() is False
        now[0] += 29.0
        assert availability.should_attempt() is False
        now[0] += 1.0
        assert availability.should_attempt() is True
        availability.record_failure(failure_factory())
        assert availability.should_attempt() is False
        now[0] += 1.0
        availability.record_success()
        assert availability.available() is True
        assert availability.should_attempt() is True
    failures = [
        entry for entry in logs if entry.get("event") == "embeddings.vector_store_unavailable"
    ]
    assert len(failures) == 1


def test_vector_store_availability_transient_failure_logs_once_per_transition() -> None:
    now = [100.0]
    availability = VectorStoreAvailability(clock=lambda: now[0])
    failure = RuntimeError("temporary vector store failure")
    with capture_logs() as logs:
        availability.record_failure(failure)
        assert availability.available() is False
        assert availability.should_attempt() is False
        now[0] += 10.0
        assert availability.should_attempt() is False
        availability.record_failure(failure)
        assert (
            len(
                [
                    entry
                    for entry in logs
                    if entry.get("event") == "embeddings.vector_store_unavailable"
                ]
            )
            == 1
        )
        now[0] += 31.0
        assert availability.should_attempt() is True
        availability.record_failure(failure)
        assert (
            len(
                [
                    entry
                    for entry in logs
                    if entry.get("event") == "embeddings.vector_store_unavailable"
                ]
            )
            == 1
        )
        availability.record_success()
        assert availability.available() is True
        assert availability.should_attempt() is True
        availability.record_failure(failure)
        assert (
            len(
                [
                    entry
                    for entry in logs
                    if entry.get("event") == "embeddings.vector_store_unavailable"
                ]
            )
            == 2
        )


def test_embedding_provider_runtime_loads_once_under_concurrency() -> None:
    provider = TrackingProvider()
    calls = 0
    lock = threading.Lock()

    def factory() -> TrackingProvider:
        nonlocal calls
        with lock:
            calls += 1
        return provider

    runtime = EmbeddingProviderRuntime(factory=factory)
    with ThreadPoolExecutor(max_workers=8) as pool:
        loaded = list(pool.map(lambda _: runtime.get_provider(), range(16)))

    assert calls == 1
    assert loaded == [provider] * 16
    runtime.close()
    assert provider.close_calls == 1


@pytest.mark.model
def test_real_onnx_provider_serves_http_semantic_context(tmp_path: Path) -> None:
    manifest = load_manifest()
    directory = manifest_model_dir(manifest)
    if not directory.is_dir():
        pytest.skip("embedding model not downloaded on this machine")
    try:
        provider = OnnxEmbeddingProvider(threads=2)
    except (EmbeddingModelUnavailableError, EmbeddingRuntimeUnavailableError):
        pytest.skip("embedding model or optional extras are not available")

    settings = _settings(tmp_path, indexing=True)
    app = create_app(settings, embedding_provider_factory=lambda: provider)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        _set_channels(client, SEMANTIC_AND_LEXICAL)
        memory_id = _ingest(
            client,
            "Deploy uses WAL mode for durable SQLite writes",
            key="real-model-http",
        )
        _promote(settings, memory_id)
        response = client.post(
            "/v1/context/build",
            json=context_payload(
                query="durable sqlite journaling",
                channels=SEMANTIC_AND_LEXICAL,
            ),
        )

    assert response.status_code == 200, response.text
    body = response.json()
    assert _channel(body, "semantic")["used"] is True
    assert _channel(body, "semantic")["candidates"] >= 1
    assert memory_id in _memory_ids(body)
