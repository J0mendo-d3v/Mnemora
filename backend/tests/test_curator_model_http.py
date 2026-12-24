"""Acceptance tests for the OpenAI-compatible curator model HTTP transport (T19a, S15)."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from mnemora.config.curator_model import (
    DEFAULT_CURATOR_MODEL_MAX_TOKENS,
    DEFAULT_CURATOR_MODEL_TIMEOUT_SECONDS,
    CuratorModelSettings,
    build_curator_model,
)
from mnemora.curator.model import (
    DEFAULT_CURATOR_MODEL_PROMPT_VERSION,
    MAX_CURATOR_MODEL_REQUEST_CHARS,
    CuratorModelMemory,
    CuratorModelRelation,
    CuratorModelRequest,
    CuratorModelResponse,
    CuratorModelSecretBlockedError,
    CuratorModelUnavailableError,
    CuratorModelValidationError,
)
from mnemora.curator.model_consent import CuratorModelConsentStore, confirmation_text
from mnemora.curator.model_http import OpenAiCompatibleCuratorModel
from mnemora.memory.enums import MemoryKind

SECRET = "sk-abcdefghijklmnopqrstuvwx"
API_KEY = "fixture-curator-model-key-1234"
_CONSENT = SimpleNamespace(is_confirmed=lambda **kw: True)


@dataclass
class FakeHttp:
    """Captures outgoing requests and returns canned OpenAI-compatible responses."""

    handler: Callable[[httpx.Request], httpx.Response]
    requests: list[httpx.Request] = field(default_factory=list)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.handler(request)


def _chat_response(content: str, *, model: str = "curator-small") -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "id": "chatcmpl-1",
            "object": "chat.completion",
            "model": model,
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": content},
                    "finish_reason": "stop",
                }
            ],
        },
    )


def _request() -> CuratorModelRequest:
    return CuratorModelRequest(
        memory=CuratorModelMemory(
            memory_id="m1",
            content="La base de datos es PostgreSQL",
            memory_type="PROJECT_MEMORY",
            kind="fact",
            topic_key="db-engine",
        ),
        candidates=(
            CuratorModelMemory(
                memory_id="m2",
                content="La base de datos es MySQL",
                memory_type="PROJECT_MEMORY",
                kind="fact",
                topic_key="db-engine",
            ),
        ),
        excerpts=("la base migro a mysql",),
    )


def _model(
    handler: Callable[[httpx.Request], httpx.Response],
    *,
    endpoint: str = "https://curator.example.com/v1/chat/completions",
    api_key: str | None = API_KEY,
    timeout_seconds: float = DEFAULT_CURATOR_MODEL_TIMEOUT_SECONDS,
    max_tokens: int = DEFAULT_CURATOR_MODEL_MAX_TOKENS,
    consent: object | None = None,
) -> tuple[OpenAiCompatibleCuratorModel, FakeHttp]:
    fake = FakeHttp(handler=handler)
    transport = httpx.MockTransport(fake)
    model = OpenAiCompatibleCuratorModel(
        endpoint=endpoint,
        model_id="curator-small",
        api_key=api_key,
        timeout_seconds=timeout_seconds,
        max_tokens=max_tokens,
        consent=consent or _CONSENT,  # type: ignore[arg-type]
        client_factory=lambda: httpx.Client(transport=transport),
    )
    return model, fake


def _valid_content(**overrides: object) -> str:
    payload: dict[str, object] = {
        "relations": [{"memory_id": "m2", "relation": "replaces", "reason": "changed engine"}],
        "kind": "decision",
        "topic_key": "db-engine",
    }
    payload.update(overrides)
    return json.dumps(payload)


def test_request_sends_only_bounded_curated_fields_and_auth_header() -> None:
    model, fake = _model(lambda request: _chat_response(_valid_content()))

    response = model.draft(_request())

    assert isinstance(response, CuratorModelResponse)
    assert response.relations == (
        CuratorModelRelation(memory_id="m2", relation="replaces", reason="changed engine"),
    )
    assert response.kind is MemoryKind.DECISION
    assert response.topic_key == "db-engine"
    assert len(fake.requests) == 1
    sent = fake.requests[0]
    assert sent.method == "POST"
    assert str(sent.url) == "https://curator.example.com/v1/chat/completions"
    assert sent.headers["authorization"] == f"Bearer {API_KEY}"
    body = json.loads(sent.content)
    assert body["model"] == "curator-small"
    assert body["max_tokens"] == DEFAULT_CURATOR_MODEL_MAX_TOKENS
    assert body["temperature"] == 0.0
    assert body["stream"] is False
    assert len(body["messages"]) == 2
    assert body["messages"][0]["role"] == "system"
    assert body["messages"][1]["role"] == "user"
    user_content = body["messages"][1]["content"]
    assert "La base de datos es PostgreSQL" in user_content
    assert "La base de datos es MySQL" in user_content
    assert "la base migro a mysql" in user_content
    assert SECRET not in sent.content.decode()


def test_request_omits_auth_header_when_no_key_is_configured() -> None:
    model, fake = _model(lambda request: _chat_response(_valid_content()), api_key=None)

    model.draft(_request())

    assert "authorization" not in fake.requests[0].headers


def test_secret_in_the_request_blocks_the_call() -> None:
    model, fake = _model(lambda request: _chat_response(_valid_content()))
    request = _request().model_copy(
        update={
            "candidates": (
                CuratorModelMemory(
                    memory_id="m2",
                    content="config DB_PASSWORD=hunter2hunter2",
                    memory_type="PROJECT_MEMORY",
                    kind="fact",
                ),
            )
        }
    )

    with pytest.raises(CuratorModelSecretBlockedError):
        model.draft(request)

    assert fake.requests == []


def test_oversized_request_is_rejected_before_sending() -> None:
    model, fake = _model(lambda request: _chat_response(_valid_content()))
    big = CuratorModelMemory.model_construct(
        memory_id="m1",
        content="x" * MAX_CURATOR_MODEL_REQUEST_CHARS,
        memory_type="PROJECT_MEMORY",
        kind=MemoryKind.FACT,
        topic_key=None,
    )
    request = _request().model_copy(update={"memory": big})

    with pytest.raises(CuratorModelValidationError):
        model.draft(request)

    assert fake.requests == []


def test_timeout_raises_unavailable_and_never_retries() -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        raise httpx.ReadTimeout("timed out", request=request)

    model, _ = _model(handler, timeout_seconds=2.0)

    with pytest.raises(CuratorModelUnavailableError):
        model.draft(_request())

    assert len(calls) == 1


def test_http_error_raises_unavailable_and_never_retries() -> None:
    model, fake = _model(lambda request: httpx.Response(503, json={"error": "overloaded"}))

    with pytest.raises(CuratorModelUnavailableError):
        model.draft(_request())

    assert len(fake.requests) == 1


def test_non_json_body_is_discarded() -> None:
    model, _ = _model(lambda request: httpx.Response(200, text="not json"))

    with pytest.raises(CuratorModelValidationError):
        model.draft(_request())


def test_invalid_response_schema_is_rejected() -> None:
    model, _ = _model(lambda request: _chat_response("not-json-content"))

    with pytest.raises(CuratorModelValidationError):
        model.draft(_request())


def test_response_with_unknown_fields_is_rejected() -> None:
    model, _ = _model(lambda request: _chat_response(_valid_content(extra="unexpected")))

    with pytest.raises(CuratorModelValidationError):
        model.draft(_request())


def test_response_referencing_an_unknown_memory_is_rejected() -> None:
    content = _valid_content(relations=[{"memory_id": "ghost", "relation": "same", "reason": "r"}])
    model, _ = _model(lambda request: _chat_response(content))

    with pytest.raises(CuratorModelValidationError):
        model.draft(_request())


def test_response_with_a_secret_is_rejected() -> None:
    content = _valid_content(relations=[{"memory_id": "m2", "relation": "same", "reason": SECRET}])
    model, _ = _model(lambda request: _chat_response(content))

    with pytest.raises(CuratorModelValidationError):
        model.draft(_request())


def test_http_transport_refuses_to_send_without_consent(tmp_path: Path) -> None:
    consent = CuratorModelConsentStore(tmp_path / "consent.json")
    model, fake = _model(
        lambda request: _chat_response(_valid_content()),
        consent=consent,
    )

    with pytest.raises(CuratorModelUnavailableError):
        model.draft(_request())

    assert fake.requests == []
    profile = model.get_profile()
    consent.confirm(provider=profile.provider_id, model=profile.model_id)
    model.draft(_request())
    assert len(fake.requests) == 1


def test_disclosure_names_excerpts_and_blocks_unbound_confirmation(tmp_path: Path) -> None:
    text = confirmation_text(provider="p", model="m")
    assert "5 evidence excerpts" in text and "500 characters each" in text
    store = CuratorModelConsentStore(tmp_path / "c.json")
    store.confirm(provider="p", model="m")
    store.path.write_text(json.dumps({"confirmations": [{"provider": "p", "model": "m"}]}))
    model, fake = _model(lambda request: _chat_response(_valid_content()), consent=store)
    with pytest.raises(CuratorModelUnavailableError):
        model.draft(_request())
    assert fake.requests == []


def test_http_model_exposes_a_pinned_profile_without_the_api_key() -> None:
    model, _ = _model(lambda request: _chat_response(_valid_content()))

    profile = model.get_profile()

    assert profile.provider_id == "https://curator.example.com/v1/chat/completions"
    assert profile.model_id == "curator-small"
    assert profile.prompt_version == DEFAULT_CURATOR_MODEL_PROMPT_VERSION
    assert profile.max_tokens == DEFAULT_CURATOR_MODEL_MAX_TOKENS
    assert API_KEY not in profile.profile_id
    assert API_KEY not in repr(profile)


def test_request_payload_is_bounded_in_size() -> None:
    model, fake = _model(lambda request: _chat_response(_valid_content()))
    content = "y" * (MAX_CURATOR_MODEL_REQUEST_CHARS + 100)
    request = CuratorModelRequest.model_construct(
        memory=CuratorModelMemory.model_construct(
            memory_id="m1",
            content=content,
            memory_type="PROJECT_MEMORY",
            kind=MemoryKind.FACT,
            topic_key=None,
        ),
        candidates=(),
        excerpts=(),
    )

    with pytest.raises(CuratorModelValidationError):
        model.draft(request)

    assert fake.requests == []


# --- settings and construction ----------------------------------------------


def test_settings_default_to_off() -> None:
    settings = CuratorModelSettings()
    assert settings.endpoint is None
    assert settings.model is None
    assert settings.api_key is None
    assert settings.timeout_seconds == DEFAULT_CURATOR_MODEL_TIMEOUT_SECONDS
    assert settings.max_tokens == DEFAULT_CURATOR_MODEL_MAX_TOKENS
    assert build_curator_model(settings, consent=_CONSENT) is None


def test_settings_require_endpoint_and_model_together() -> None:
    with pytest.raises(ValueError):
        CuratorModelSettings(endpoint="https://curator.example.com/v1/chat/completions")
    with pytest.raises(ValueError):
        CuratorModelSettings(model="curator-small")


def test_settings_reject_non_http_endpoint_and_non_positive_bounds() -> None:
    with pytest.raises(ValueError):
        CuratorModelSettings(endpoint="file:///etc/passwd", model="curator-small")
    with pytest.raises(ValueError):
        CuratorModelSettings(
            endpoint="https://curator.example.com/v1/chat/completions",
            model="curator-small",
            timeout_seconds=0,
        )
    with pytest.raises(ValueError):
        CuratorModelSettings(
            endpoint="https://curator.example.com/v1/chat/completions",
            model="curator-small",
            max_tokens=0,
        )


def test_build_curator_model_returns_none_without_configuration() -> None:
    assert build_curator_model(CuratorModelSettings(), consent=_CONSENT) is None
    configured = CuratorModelSettings(
        endpoint="https://curator.example.com/v1/chat/completions",
        model="curator-small",
        api_key=API_KEY,
    )
    with pytest.raises(TypeError):
        build_curator_model(configured)  # type: ignore[call-arg]
    model = build_curator_model(configured, consent=_CONSENT)
    assert isinstance(model, OpenAiCompatibleCuratorModel)
    assert API_KEY not in repr(model)


def test_settings_never_expose_the_key_in_repr() -> None:
    settings = CuratorModelSettings(
        endpoint="https://curator.example.com/v1/chat/completions",
        model="curator-small",
        api_key=API_KEY,
    )
    assert API_KEY not in repr(settings)
    assert API_KEY not in str(settings)


def test_environment_settings_default_off_and_parse(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from mnemora.config.settings import Settings

    assert Settings.model_fields["curator_model_endpoint"].default is None
    assert Settings(database_path=tmp_path / "off.db").curator_model_endpoint is None
    monkeypatch.setenv(
        "MNEMORA_CURATOR_MODEL_ENDPOINT", "https://curator.example.com/v1/chat/completions"
    )
    monkeypatch.setenv("MNEMORA_CURATOR_MODEL", "curator-small")
    monkeypatch.setenv("MNEMORA_CURATOR_MODEL_API_KEY", API_KEY)
    from_env = Settings(database_path=tmp_path / "on.db")
    assert from_env.curator_model_endpoint == "https://curator.example.com/v1/chat/completions"
    assert from_env.curator_model == "curator-small"
    assert from_env.curator_model_api_key == API_KEY
    assert API_KEY not in repr(from_env)
    assert API_KEY not in str(from_env)
    assert from_env.resolved_curator_model_consent_file == tmp_path / "curator-model-consent.json"
    resolved = from_env.curator_model_settings
    assert resolved.configured is True
    assert resolved.api_key == API_KEY
    assert API_KEY not in repr(resolved)


def test_http_transport_never_stores_the_key_in_the_memory_database(tmp_path: Path) -> None:
    from datetime import UTC, datetime

    from mnemora.curator.model_consent import CuratorModelConsentStore
    from mnemora.curator.model_draft import CURATOR_MODEL_ACTOR, CuratorModelDrafter
    from mnemora.curator.service import CuratorService
    from mnemora.infra.sqlite.connection import connect
    from mnemora.infra.sqlite.memory_uow import SqliteMemoryUnitOfWork
    from mnemora.infra.sqlite.migrations import apply_migrations
    from mnemora.ingestion.gateway import IngestionGateway
    from mnemora.ingestion.observation import Observation
    from mnemora.memory.enums import Confidence, IngestionChannel, MemoryType

    now = datetime(2030, 1, 2, 3, 4, 5, tzinfo=UTC)
    connection = connect(tmp_path / "key-check.db", busy_timeout_ms=1000)
    apply_migrations(connection)
    try:
        curator = CuratorService(SqliteMemoryUnitOfWork(connection), clock=lambda: now)
        gateway = IngestionGateway(curator)

        def ingest(content: str, key: str, *, topic_key: str | None = None) -> str:
            return gateway.ingest(
                Observation(
                    tenant_id="default",
                    project_id="proj-1",
                    memory_type=MemoryType.PROJECT_MEMORY,
                    content=content,
                    actor="developer",
                    session_id="session-1",
                    harness="pi",
                    timestamp=now,
                    event_type="observation",
                    confidence=Confidence.HIGH,
                    source_type="session",
                    artifact_ref=f"artifact-{key}",
                    evidence_refs=(f"artifact-{key}",),
                    evidence_type="artifact",
                    idempotency_key=key,
                    topic_key=topic_key,
                ),
                channel=IngestionChannel.AGENT_ADAPTER,
            ).memory_id

        candidate = ingest("La base de datos es PostgreSQL", "db-1")
        subject = ingest("La base de datos es MySQL", "db-2")
        content = json.dumps(
            {
                "relations": [
                    {"memory_id": candidate, "relation": "replaces", "reason": "changed engine"}
                ],
                "kind": "decision",
                "topic_key": "db-engine",
            }
        )
        model, fake = _model(lambda request: _chat_response(content))
        consent = CuratorModelConsentStore(tmp_path / "consent.json")
        drafter = CuratorModelDrafter(curator, model=model, consent=consent)
        blocked = drafter.draft_for_memory(
            tenant_id="default", project_id="proj-1", memory_id=subject, candidate_ids=(candidate,)
        )
        assert (blocked.fallback_reason, fake.requests) == ("consent_required", [])
        assert blocked.proposals
        assert all(proposal.origin.value == "reflect" for proposal in blocked.proposals)
        assert all(
            profile_id not in proposal.summary
            for proposal in blocked.proposals
            for profile_id in [model.get_profile().profile_id]
        )
        assert blocked.confirmation_required is not None
        profile = model.get_profile()
        consent.confirm(provider=profile.provider_id, model=profile.model_id)
        fresh_candidate = ingest("La base de datos es Oracle", "db-3", topic_key="db-engine")
        fresh_subject = ingest("La base de datos es MySQL", "db-4", topic_key="db-engine")
        fresh_content = json.dumps(
            {
                "relations": [
                    {
                        "memory_id": fresh_candidate,
                        "relation": "replaces",
                        "reason": "changed engine",
                    }
                ],
                "kind": "decision",
                "topic_key": "db-engine",
            }
        )
        fresh_model, fake = _model(lambda request: _chat_response(fresh_content))
        fresh_drafter = CuratorModelDrafter(curator, model=fresh_model, consent=consent)
        result = fresh_drafter.draft_for_memory(
            tenant_id="default",
            project_id="proj-1",
            memory_id=fresh_subject,
            candidate_ids=(fresh_candidate,),
        )

        assert result.used_model is True
        assert len(fake.requests) == 1
        assert fake.requests[0].headers["authorization"] == f"Bearer {API_KEY}"
        assert profile.profile_id in result.proposals[0].summary
        tables = [
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        ]
        for table in tables:
            rows = connection.execute(f"SELECT * FROM {table}").fetchall()
            assert API_KEY not in repr([tuple(row) for row in rows])
        audits = connection.execute(
            "SELECT actor, payload FROM audit_events ORDER BY created_at, rowid"
        ).fetchall()
        model_audits = [row for row in audits if row["actor"] == CURATOR_MODEL_ACTOR]
        assert len(model_audits) == 1
        payload = json.loads(str(model_audits[0]["payload"]))
        assert payload["model_profile"] == profile.profile_id
        assert API_KEY not in str(model_audits[0]["payload"])
        # The confirmation lives outside the memory database.
        assert consent.path.parent == tmp_path
        assert consent.path.name != "key-check.db"
    finally:
        connection.close()
