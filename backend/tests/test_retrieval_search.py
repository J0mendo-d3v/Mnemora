"""Tests for the retrieval service search channel (S1, S7, S8, D6, D7)."""

import itertools
import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

from memory_api_support import delete_with_consent
from mnemora.curator.service import CuratorService
from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.memory_retrieval import SqliteMemoryRetrievalRepository
from mnemora.infra.sqlite.memory_uow import SqliteMemoryUnitOfWork
from mnemora.infra.sqlite.migrations import apply_migrations
from mnemora.memory.enums import Confidence, MemoryState, MemoryType
from mnemora.memory.ingest import IngestRequest, IngestResult
from mnemora.memory.normalization import content_hash
from mnemora.retrieval.models import SearchQuery
from mnemora.retrieval.service import RetrievalService

NOW = datetime(2026, 2, 3, 4, 5, 6, tzinfo=UTC)
_KEYS = itertools.count(1)


@pytest.fixture
def connection(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    connection = connect(tmp_path / "retrieval.db", busy_timeout_ms=1000)
    apply_migrations(connection)
    try:
        yield connection
    finally:
        connection.close()


@pytest.fixture
def curator(connection: sqlite3.Connection) -> CuratorService:
    return CuratorService(SqliteMemoryUnitOfWork(connection))


@pytest.fixture
def retrieval(connection: sqlite3.Connection) -> RetrievalService:
    return RetrievalService(SqliteMemoryRetrievalRepository(connection))


def _request(content: str, **overrides: object) -> IngestRequest:
    fields: dict[str, object] = {
        "tenant_id": "default",
        "project_id": "proj-1",
        "memory_type": MemoryType.PROJECT_MEMORY,
        "content": content,
        "content_hash": content_hash(content),
        "actor": "developer",
        "session_id": "session-1",
        "harness": "pi",
        "event_type": "observation",
        "confidence": Confidence.HIGH,
        "source_type": "session",
        "artifact_ref": "artifact-1",
        "evidence_type": "artifact",
        "evidence_refs": ("artifact-1",),
        "observed_at": NOW,
        "idempotency_key": f"key-{next(_KEYS)}",
    }
    fields.update(overrides)
    return IngestRequest(**fields)  # type: ignore[arg-type]


def _active(
    curator: CuratorService, content: str, *, key: str | None = None, **overrides: object
) -> IngestResult:
    if key is not None:
        overrides["idempotency_key"] = key
    result = curator.ingest(_request(content, **overrides))
    curator.promote(result.memory_id, actor="reviewer")
    return result


def test_search_returns_active_content_and_ranks_by_bm25(
    curator: CuratorService, retrieval: RetrievalService
) -> None:
    short = _active(curator, "wal mode")
    long = _active(curator, "wal mode " + "unrelated filler words " * 20)
    _active(curator, "only unrelated content")

    results = retrieval.search(
        SearchQuery(tenant_id="default", project_id="proj-1", query="wal mode")
    )

    assert [result.memory_id for result in results] == [short.memory_id, long.memory_id]
    assert results[0].content == "wal mode"
    assert results[0].state is MemoryState.ACTIVE
    assert results[0].score >= results[1].score


def test_search_prefers_exact_phrase_when_bm25_ties(
    curator: CuratorService, retrieval: RetrievalService
) -> None:
    phrase = _active(curator, "alpha beta gamma")
    reordered = _active(curator, "beta alpha delta")

    results = retrieval.search(
        SearchQuery(tenant_id="default", project_id="proj-1", query="alpha beta")
    )

    assert [result.memory_id for result in results] == [phrase.memory_id, reordered.memory_id]


def test_search_matches_across_diacritics(
    curator: CuratorService, retrieval: RetrievalService
) -> None:
    memory = _active(curator, "Configuración de la red local")

    for query in ("configuracion", "configuración", "CONFIGURACION"):
        results = retrieval.search(
            SearchQuery(tenant_id="default", project_id="proj-1", query=query)
        )
        assert [result.memory_id for result in results] == [memory.memory_id]


def test_search_sanitizes_user_text_and_ignores_punctuation_only(
    curator: CuratorService, retrieval: RetrievalService
) -> None:
    memory = _active(curator, "deploy uses wal mode")

    for query in (
        '"deploy" (uses) * wal:',
        "deploy-wal+uses^mode",
        "deploy:uses+wal*",
    ):
        results = retrieval.search(
            SearchQuery(tenant_id="default", project_id="proj-1", query=query)
        )
        assert [result.memory_id for result in results] == [memory.memory_id]

    for query in ("deploy AND (wal OR mode", 'NEAR("unterminated', "deploy NOT wal"):
        results = retrieval.search(
            SearchQuery(tenant_id="default", project_id="proj-1", query=query)
        )
        assert all(result.memory_id == memory.memory_id for result in results)

    for query in ("***", "   ...   ", '""', "AND OR NOT"):
        assert (
            retrieval.search(SearchQuery(tenant_id="default", project_id="proj-1", query=query))
            == []
        )


def test_default_state_filter_is_active_only_and_explicit_states_work(
    curator: CuratorService, retrieval: RetrievalService
) -> None:
    candidate = curator.ingest(_request("statefilter candidate")).memory_id
    active = _active(curator, "statefilter active").memory_id
    uncertain_result = curator.ingest(_request("statefilter uncertain"))
    curator.mark_uncertain(uncertain_result.memory_id, actor="reviewer")
    deprecated_result = curator.ingest(_request("statefilter deprecated"))
    curator.deprecate(deprecated_result.memory_id, actor="reviewer")

    default_results = retrieval.search(
        SearchQuery(tenant_id="default", project_id="proj-1", query="statefilter")
    )
    assert [result.memory_id for result in default_results] == [active]
    assert candidate not in {result.memory_id for result in default_results}
    assert uncertain_result.memory_id not in {result.memory_id for result in default_results}
    assert deprecated_result.memory_id not in {result.memory_id for result in default_results}

    explicit = retrieval.search(
        SearchQuery(
            tenant_id="default",
            project_id="proj-1",
            query="statefilter",
            states=(MemoryState.ACTIVE, MemoryState.UNCERTAIN),
        )
    )
    assert {result.memory_id for result in explicit} == {active, uncertain_result.memory_id}

    delete_with_consent(curator, active)
    assert (
        retrieval.search(SearchQuery(tenant_id="default", project_id="proj-1", query="statefilter"))
        == []
    )
    for states in (
        (MemoryState.DELETED,),
        (MemoryState.ACTIVE, MemoryState.DELETED),
    ):
        deleted_results = retrieval.search(
            SearchQuery(
                tenant_id="default",
                project_id="proj-1",
                query="statefilter",
                states=states,
            )
        )
        assert all(result.state is not MemoryState.DELETED for result in deleted_results)
        assert active not in {result.memory_id for result in deleted_results}


def test_search_isolates_tenant_and_project(
    curator: CuratorService, retrieval: RetrievalService
) -> None:
    same = _active(curator, "isolationtoken", tenant_id="default", project_id="proj-1")
    other_project = _active(curator, "isolationtoken", tenant_id="default", project_id="proj-2")
    other_tenant = _active(curator, "isolationtoken", tenant_id="tenant-b", project_id="proj-1")

    default_project = retrieval.search(
        SearchQuery(tenant_id="default", project_id="proj-1", query="isolationtoken")
    )
    assert [result.memory_id for result in default_project] == [same.memory_id]

    tenant_b = retrieval.search(
        SearchQuery(tenant_id="tenant-b", project_id="proj-1", query="isolationtoken")
    )
    assert [result.memory_id for result in tenant_b] == [other_tenant.memory_id]
    assert other_project.memory_id not in {result.memory_id for result in tenant_b}


def test_search_applies_limit_offset_and_validates_bounds(
    curator: CuratorService, retrieval: RetrievalService
) -> None:
    created = [_active(curator, f"pagetoken item {index}") for index in range(3)]
    expected_ids = {result.memory_id for result in created}

    default_query = SearchQuery(tenant_id="default", project_id="proj-1", query="pagetoken")
    assert default_query.limit == 20
    assert default_query.offset == 0
    assert default_query.states == (MemoryState.ACTIVE,)

    first_page = retrieval.search(
        SearchQuery(tenant_id="default", project_id="proj-1", query="pagetoken", limit=2, offset=0)
    )
    second_page = retrieval.search(
        SearchQuery(tenant_id="default", project_id="proj-1", query="pagetoken", limit=2, offset=2)
    )
    assert len(first_page) == 2
    assert len(second_page) == 1
    assert {result.memory_id for result in first_page + second_page} == expected_ids

    with pytest.raises(ValidationError):
        SearchQuery(tenant_id="default", project_id="proj-1", query="pagetoken", limit=51)
    with pytest.raises(ValidationError):
        SearchQuery(tenant_id="default", project_id="proj-1", query="pagetoken", offset=-1)


def test_delete_removes_memory_from_search(
    curator: CuratorService, retrieval: RetrievalService
) -> None:
    memory = _active(curator, "deletable token")
    query = SearchQuery(tenant_id="default", project_id="proj-1", query="deletable")
    assert [result.memory_id for result in retrieval.search(query)] == [memory.memory_id]

    delete_with_consent(curator, memory.memory_id)

    assert retrieval.search(query) == []


def test_idempotent_replay_and_duplicate_ingest_keep_one_search_hit(
    curator: CuratorService, retrieval: RetrievalService
) -> None:
    first = _active(curator, "idempotent token", key="replay-key")
    replay = curator.ingest(_request("idempotent token", idempotency_key="replay-key"))
    duplicate = curator.ingest(_request("idempotent token", idempotency_key="other-key"))

    assert replay.memory_id == first.memory_id
    assert replay.version_id == first.version_id
    assert replay.created is True
    assert replay.state is MemoryState.CANDIDATE
    assert replay.replayed is True
    assert duplicate.created is False
    results = retrieval.search(
        SearchQuery(tenant_id="default", project_id="proj-1", query="idempotent")
    )
    assert [result.memory_id for result in results] == [first.memory_id]
