"""HTTP tests for `GET /v1/memory/search` (S7, D7)."""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from memory_api_support import curator, delete_with_consent, payload
from mnemora.api import create_app
from mnemora.config.settings import Settings


@pytest.fixture
def client(tmp_settings: Settings) -> Iterator[TestClient]:
    app = create_app(tmp_settings)
    with TestClient(app, base_url="http://127.0.0.1") as test_client:
        yield test_client


def _ingest(
    client: TestClient,
    content: str,
    *,
    key: str,
    **overrides: object,
) -> str:
    response = client.post(
        "/v1/memory/ingest",
        json=payload(content=content, idempotency_key=key, **overrides),
    )
    assert response.status_code == 201
    memory_id = str(response.json()["memory_id"])
    return memory_id


def test_search_returns_bm25_ordered_active_memories(
    client: TestClient, tmp_settings: Settings
) -> None:
    short = _ingest(client, "wal mode", key="short")
    long = _ingest(client, "wal mode " + "unrelated filler words " * 20, key="long")
    unrelated = _ingest(client, "only unrelated content", key="unrelated")

    candidate_only = client.get(
        "/v1/memory/search", params={"q": "wal mode", "project_id": "proj-1"}
    )
    assert candidate_only.status_code == 200
    assert candidate_only.json() == {"results": []}

    with curator(tmp_settings) as service:
        for memory_id in (short, long, unrelated):
            service.promote(memory_id, actor="reviewer")

    response = client.get("/v1/memory/search", params={"q": "wal mode", "project_id": "proj-1"})

    assert response.status_code == 200
    results = response.json()["results"]
    assert [item["memory_id"] for item in results] == [short, long]
    assert [item["state"] for item in results] == ["ACTIVE", "ACTIVE"]
    assert results[0]["content"] == "wal mode"
    assert results[0]["score"] >= results[1]["score"]


def test_search_states_repeated_filters_and_never_returns_deleted(
    client: TestClient, tmp_settings: Settings
) -> None:
    candidate = _ingest(client, "statefilter candidate", key="candidate")
    active = _ingest(client, "statefilter active", key="active")
    uncertain = _ingest(client, "statefilter uncertain", key="uncertain")
    deprecated = _ingest(client, "statefilter deprecated", key="deprecated")
    deleted = _ingest(client, "statefilter deleted", key="deleted")
    with curator(tmp_settings) as service:
        service.promote(active, actor="reviewer")
        service.mark_uncertain(uncertain, actor="reviewer")
        service.deprecate(deprecated, actor="reviewer")
        service.promote(deleted, actor="reviewer")
        delete_with_consent(service, deleted)

    default_response = client.get(
        "/v1/memory/search", params={"q": "statefilter", "project_id": "proj-1"}
    )
    assert default_response.status_code == 200
    assert [item["memory_id"] for item in default_response.json()["results"]] == [active]

    explicit = client.get(
        "/v1/memory/search",
        params=[
            ("q", "statefilter"),
            ("project_id", "proj-1"),
            ("states", "ACTIVE"),
            ("states", "UNCERTAIN"),
        ],
    )
    assert explicit.status_code == 200
    assert {item["memory_id"] for item in explicit.json()["results"]} == {
        active,
        uncertain,
    }

    deleted_only = client.get(
        "/v1/memory/search",
        params={
            "q": "statefilter",
            "project_id": "proj-1",
            "states": "DELETED",
        },
    )
    assert deleted_only.status_code == 200
    assert deleted_only.json() == {"results": []}
    assert candidate not in {item["memory_id"] for item in explicit.json()["results"]}
    assert deleted not in {item["memory_id"] for item in explicit.json()["results"]}


def test_search_applies_limit_offset_and_validates_query_bounds(
    client: TestClient, tmp_settings: Settings
) -> None:
    created = [
        _ingest(client, f"pagetoken item {index}", key=f"page-{index}") for index in range(3)
    ]
    with curator(tmp_settings) as service:
        for memory_id in created:
            service.promote(memory_id, actor="reviewer")

    first_page = client.get(
        "/v1/memory/search",
        params={
            "q": "pagetoken",
            "project_id": "proj-1",
            "limit": 2,
            "offset": 0,
        },
    )
    second_page = client.get(
        "/v1/memory/search",
        params={
            "q": "pagetoken",
            "project_id": "proj-1",
            "limit": 2,
            "offset": 2,
        },
    )

    assert first_page.status_code == 200
    assert second_page.status_code == 200
    first_ids = [item["memory_id"] for item in first_page.json()["results"]]
    second_ids = [item["memory_id"] for item in second_page.json()["results"]]
    assert len(first_ids) == 2
    assert len(second_ids) == 1
    assert set(first_ids + second_ids) == set(created)


@pytest.mark.parametrize(
    ("params", "detail"),
    [
        (
            {"q": "", "project_id": "proj-1"},
            "query.q: String should have at least 1 character",
        ),
        (
            {"q": "   ", "project_id": "proj-1"},
            "query.q: Value error, query must not be blank",
        ),
        (
            {"q": "x" * 257, "project_id": "proj-1"},
            "query.q: String should have at most 256 characters",
        ),
        (
            {"q": "pagetoken", "project_id": "proj-1", "limit": 0},
            "query.limit: Input should be greater than or equal to 1",
        ),
        (
            {"q": "pagetoken", "project_id": "proj-1", "limit": 51},
            "query.limit: Input should be less than or equal to 50",
        ),
        (
            {"q": "pagetoken", "project_id": "proj-1", "offset": -1},
            "query.offset: Input should be greater than or equal to 0",
        ),
    ],
)
def test_search_rejects_invalid_query_parameters_in_error_shape(
    client: TestClient, params: dict[str, object], detail: str
) -> None:
    response = client.get("/v1/memory/search", params=params)

    assert response.status_code == 422
    assert response.json() == {"detail": detail}


def test_search_requires_project_and_isolates_tenant_and_project(
    client: TestClient, tmp_settings: Settings
) -> None:
    missing_project = client.get("/v1/memory/search", params={"q": "isolationtoken"})
    assert missing_project.status_code == 422
    assert missing_project.json() == {"detail": "query.project_id: Field required"}

    same = _ingest(client, "isolationtoken", key="same")
    other_project = _ingest(
        client,
        "isolationtoken",
        key="other-project",
        project_id="proj-2",
    )
    foreign_ingest = client.post(
        "/v1/memory/ingest",
        json=payload(
            content="isolationtoken",
            key="other-tenant",
            tenant_id="tenant-b",
        ),
    )
    assert foreign_ingest.status_code == 403
    assert foreign_ingest.json() == {"detail": "tenant not allowed"}
    with curator(tmp_settings) as service:
        for memory_id in (same, other_project):
            service.promote(memory_id, actor="reviewer")

    default_scope = client.get(
        "/v1/memory/search",
        params={"q": "isolationtoken", "project_id": "proj-1"},
    )
    assert default_scope.status_code == 200
    assert [item["memory_id"] for item in default_scope.json()["results"]] == [same]

    tenant_scope = client.get(
        "/v1/memory/search",
        params={
            "q": "isolationtoken",
            "tenant_id": "tenant-b",
            "project_id": "proj-1",
        },
    )
    assert tenant_scope.status_code == 403
    assert tenant_scope.json() == {"detail": "tenant not allowed"}

    project_scope = client.get(
        "/v1/memory/search",
        params={"q": "isolationtoken", "project_id": "proj-2"},
    )
    assert project_scope.status_code == 200
    assert [item["memory_id"] for item in project_scope.json()["results"]] == [other_project]


def _promoted(client: TestClient, tmp_settings: Settings, content: str, key: str) -> str:
    memory_id = _ingest(client, content, key=key)
    with curator(tmp_settings) as service:
        service.promote(memory_id, actor="reviewer")
    return memory_id


def test_search_natural_language_question_returns_memory(
    client: TestClient, tmp_settings: Settings
) -> None:
    memory = _promoted(
        client,
        tmp_settings,
        "The service retries failed requests with exponential backoff",
        key="natural-language",
    )

    response = client.get(
        "/v1/memory/search",
        params={
            "q": "which service retries failed requests with exponential backoff?",
            "project_id": "proj-1",
        },
    )

    assert response.status_code == 200
    results = response.json()["results"]
    assert [item["memory_id"] for item in results] == [memory]


def test_search_ranks_full_coverage_above_partial_match(
    client: TestClient, tmp_settings: Settings
) -> None:
    both = _promoted(client, tmp_settings, "database tuning notes", key="both")
    partial = _promoted(client, tmp_settings, "database schema notes", key="partial")

    response = client.get(
        "/v1/memory/search",
        params={"q": "database tuning", "project_id": "proj-1"},
    )

    assert response.status_code == 200
    ids = [item["memory_id"] for item in response.json()["results"]]
    assert ids == [both, partial]


def test_search_stop_word_only_query_is_not_empty(
    client: TestClient, tmp_settings: Settings
) -> None:
    memory = _promoted(client, tmp_settings, "la base de datos", key="stop-word-only")

    response = client.get(
        "/v1/memory/search",
        params={"q": "de la que", "project_id": "proj-1"},
    )

    assert response.status_code == 200
    assert [item["memory_id"] for item in response.json()["results"]] == [memory]


def test_search_hostile_punctuation_does_not_error(
    client: TestClient, tmp_settings: Settings
) -> None:
    memory = _promoted(client, tmp_settings, "deploy uses wal mode", key="hostile")

    response = client.get(
        "/v1/memory/search",
        params={
            "q": 'deploy " AND ( OR * NEAR( wal; --',
            "project_id": "proj-1",
        },
    )

    assert response.status_code == 200
    assert [item["memory_id"] for item in response.json()["results"]] == [memory]


def test_search_returns_no_hits_for_unmatched_terms(
    client: TestClient, tmp_settings: Settings
) -> None:
    _promoted(client, tmp_settings, "deploy uses wal mode", key="unmatched")

    response = client.get(
        "/v1/memory/search",
        params={"q": "unmatchedterm", "project_id": "proj-1"},
    )

    assert response.status_code == 200
    assert response.json() == {"results": []}
