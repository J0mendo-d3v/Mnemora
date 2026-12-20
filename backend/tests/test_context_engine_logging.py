"""Structured logging tests for degraded context build stages (S5; D3)."""

from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pytest
import structlog

from mnemora.api.errors import sanitize_log_value as api_sanitize_log_value
from mnemora.code_intel.freshness import FreshnessStatus
from mnemora.code_intel.kinds import Language
from mnemora.config.pip import ProjectProfile
from mnemora.context_engine import (
    CHANNEL_UNAVAILABLE_EVENT,
    ChannelSelection,
    ContextEngineService,
    ContextRequest,
    sanitize_log_value,
)
from mnemora.context_engine.ports import (
    CodeSymbolCandidate,
    DecisionCandidate,
    MemoryCandidate,
    MemoryProvenance,
)
from mnemora.context_engine.service import (
    CHANNEL_CODE,
    CHANNEL_DECISIONS,
    CHANNEL_LEXICAL,
    CHANNEL_PROVENANCE,
    CHANNEL_SEMANTIC,
)
from mnemora.logging import configure_logging
from mnemora.memory.enums import Confidence, MemoryState

TENANT = "tenant-1"
PROJECT = "project-1"
QUERY = "query-marker-9f"
DETAIL = "message-marker-8e"


class _RaisingChannel:
    def __init__(self, error: type[Exception]) -> None:
        self._error = error

    def search(self, request: ContextRequest, *, limit: int) -> tuple[object, ...]:
        raise self._error(DETAIL)


class _WorkingMemoryChannel:
    def search(self, request: ContextRequest, *, limit: int) -> tuple[MemoryCandidate, ...]:
        return (
            MemoryCandidate(
                memory_id="memory-1",
                version_id="version-1",
                tenant_id=request.tenant_id,
                project_id=request.project_id,
                state=MemoryState.ACTIVE,
                confidence=Confidence.HIGH,
                text="neutral note",
                score=1.0,
            ),
        )


class _WorkingCodeChannel:
    def search(self, request: ContextRequest, *, limit: int) -> tuple[CodeSymbolCandidate, ...]:
        return (
            CodeSymbolCandidate(
                symbol_id="symbol-1",
                tenant_id=request.tenant_id,
                project_id=request.project_id,
                qualified_name="pkg.mod.Widget",
                name="Widget",
                file_path="pkg/mod.py",
                language=Language.PYTHON,
                start_line=1,
                start_column=1,
                end_line=2,
                end_column=1,
                signature="class Widget",
                score=1.0,
                freshness=FreshnessStatus.SYNCED,
                stale=False,
            ),
        )


class _WorkingProvenance:
    def provenance_for(self, memory_ids, *, tenant_id: str, project_id: str):
        return {memory_id: MemoryProvenance(memory_id=memory_id) for memory_id in memory_ids}


class _WorkingDecisions:
    def list_accepted(self, **kwargs: object) -> tuple[DecisionCandidate, ...]:
        return (
            DecisionCandidate(
                verdict_id="verdict-1",
                tenant_id=TENANT,
                project_id=PROJECT,
                question="Question?",
                recommendation="Recommendation",
                created_at=datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC),
            ),
        )


class _RaisingDecisions:
    def __init__(self, error: type[Exception]) -> None:
        self._error = error

    def list_accepted(self, **kwargs: object) -> tuple[DecisionCandidate, ...]:
        raise self._error(DETAIL)


class _RaisingProvenance:
    def __init__(self, error: type[Exception]) -> None:
        self._error = error

    def provenance_for(self, memory_ids, *, tenant_id: str, project_id: str):
        raise self._error(DETAIL)


class _OpenProfile:
    def get(self, tenant_id: str, project_id: str) -> ProjectProfile:
        return ProjectProfile(tenant_id=tenant_id, project_id=project_id)


class _AllChannelsProfile:
    def get(self, tenant_id: str, project_id: str) -> ProjectProfile:
        return ProjectProfile(
            tenant_id=tenant_id,
            project_id=project_id,
            channels=ChannelSelection(lexical=True, semantic=True, code=True),
        )


_STAGE_ERRORS: tuple[tuple[str, type[Exception]], ...] = (
    (CHANNEL_LEXICAL, ValueError),
    (CHANNEL_SEMANTIC, KeyError),
    (CHANNEL_CODE, OSError),
    (CHANNEL_PROVENANCE, RuntimeError),
    (CHANNEL_DECISIONS, LookupError),
)


def _exploding_processor(logger: Any, method_name: str, event_dict: dict[str, Any]) -> str:
    raise RuntimeError(DETAIL)


def _configure_exploding_logging() -> None:
    structlog.configure(
        processors=[_exploding_processor],
        logger_factory=structlog.PrintLoggerFactory(),
        cache_logger_on_first_use=False,
    )


def _stage_service(stage: str, error: type[Exception]) -> ContextEngineService:
    if stage == CHANNEL_LEXICAL:
        return _service(lexical=_RaisingChannel(error))
    if stage == CHANNEL_SEMANTIC:
        return _service(semantic=_RaisingChannel(error), profile=_AllChannelsProfile())
    if stage == CHANNEL_CODE:
        return _service(code=_RaisingChannel(error))
    if stage == CHANNEL_PROVENANCE:
        return _service(provenance=_RaisingProvenance(error))
    return _service(decisions=_RaisingDecisions(error))


def _stage_request(
    stage: str, *, tenant_id: str = TENANT, project_id: str = PROJECT
) -> ContextRequest:
    return ContextRequest(
        tenant_id=tenant_id,
        project_id=project_id,
        query=QUERY,
        channels={
            "lexical": True,
            "semantic": stage == CHANNEL_SEMANTIC,
            "code": True,
        },
    )


@pytest.fixture(autouse=True)
def _isolate_logging() -> Iterator[None]:
    structlog.reset_defaults()
    root = logging.getLogger()
    handlers = list(root.handlers)
    level = root.level
    try:
        yield
    finally:
        root.handlers[:] = handlers
        root.setLevel(level)
        structlog.reset_defaults()


def _events(capsys: pytest.CaptureFixture[str]) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for line in capsys.readouterr().out.splitlines():
        if line.strip():
            events.append(json.loads(line))
    return events


def _service(**overrides: object) -> ContextEngineService:
    wiring: dict[str, object] = {
        "lexical": _WorkingMemoryChannel(),
        "provenance": _WorkingProvenance(),
        "decisions": _WorkingDecisions(),
        "profile": _OpenProfile(),
        "code": _WorkingCodeChannel(),
    }
    wiring.update(overrides)
    return ContextEngineService(**wiring)  # type: ignore[arg-type]


def _request() -> ContextRequest:
    return ContextRequest(
        tenant_id=TENANT,
        project_id=PROJECT,
        query=QUERY,
        channels={"lexical": True, "semantic": False, "code": True},
    )


def test_failed_stages_log_one_warning_per_channel_without_message_or_query(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Each failed stage warns once with class, tenant and project only."""
    configure_logging()
    service = _service(
        lexical=_RaisingChannel(ValueError),
        decisions=_RaisingDecisions(LookupError),
    )

    service.build_detailed(_request())

    events = _events(capsys)
    warnings = [event for event in events if event.get("level") == "warning"]
    assert [event["event"] for event in warnings] == [
        "context.channel_unavailable",
        "context.channel_unavailable",
    ]
    assert [event["channel"] for event in warnings] == ["lexical", "decisions"]
    assert [event["error_class"] for event in warnings] == ["ValueError", "LookupError"]
    assert all(event["tenant_id"] == TENANT for event in warnings)
    assert all(event["project_id"] == PROJECT for event in warnings)
    assert all("exception" not in event for event in warnings)
    raw = json.dumps(events)
    assert DETAIL not in raw
    assert QUERY not in raw


@pytest.mark.parametrize(("stage", "error"), _STAGE_ERRORS)
def test_failed_stage_logs_one_sanitized_warning_for_its_channel(
    stage: str, error: type[Exception], capsys: pytest.CaptureFixture[str]
) -> None:
    """Every stage failing alone warns once with only class and sanitized scope."""
    configure_logging()
    tenant = "tenant\x01-1"
    project = "project\x1f-1"
    service = _stage_service(stage, error)

    result = service.build_detailed(_stage_request(stage, tenant_id=tenant, project_id=project))

    diagnostic = next(entry for entry in result.diagnostics.channels if entry.channel == stage)
    assert diagnostic.used is False
    assert diagnostic.reason == f"unavailable:{error.__name__}"

    events = _events(capsys)
    warnings = [event for event in events if event.get("level") == "warning"]
    assert len(warnings) == 1
    warning = warnings[0]
    assert warning["event"] == CHANNEL_UNAVAILABLE_EVENT
    assert warning["channel"] == stage
    assert warning["error_class"] == error.__name__
    assert warning["tenant_id"] == sanitize_log_value(tenant)
    assert warning["project_id"] == sanitize_log_value(project)
    assert "exception" not in warning
    raw = json.dumps(events)
    assert DETAIL not in raw
    assert QUERY not in raw


@pytest.mark.parametrize(("stage", "error"), _STAGE_ERRORS)
def test_raising_logging_processor_still_degrades_and_completes(
    stage: str, error: type[Exception], capsys: pytest.CaptureFixture[str]
) -> None:
    """A failing logging pipeline never escapes: the stage still degrades."""
    _configure_exploding_logging()
    service = _stage_service(stage, error)

    result = service.build_detailed(_stage_request(stage))

    diagnostic = next(entry for entry in result.diagnostics.channels if entry.channel == stage)
    assert diagnostic.used is False
    assert diagnostic.reason == f"unavailable:{error.__name__}"
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""


def test_successful_build_logs_nothing_at_warning_level(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A build where every enabled stage succeeds emits no warning."""
    configure_logging()
    service = _service()

    service.build_detailed(_request())

    events = _events(capsys)
    assert [event for event in events if event.get("level") == "warning"] == []
    assert [event for event in events if event.get("level") == "error"] == []


def test_channel_failure_traceback_logged_only_at_debug_level(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Tracebacks stay at debug level while warnings carry no exception info."""
    configure_logging(level="DEBUG")
    service = _service(lexical=_RaisingChannel(ValueError))

    service.build_detailed(_request())

    events = _events(capsys)
    warnings = [event for event in events if event.get("level") == "warning"]
    assert len(warnings) == 1
    assert warnings[0]["event"] == "context.channel_unavailable"
    assert warnings[0]["channel"] == "lexical"
    assert "exception" not in warnings[0]
    assert DETAIL not in json.dumps(warnings)

    debug_events = [
        event
        for event in events
        if event.get("level") == "debug" and event.get("event") == "context.channel_unavailable"
    ]
    assert len(debug_events) == 1
    assert "Traceback" in debug_events[0]["exception"]
    assert "ValueError" in debug_events[0]["exception"]


def test_context_log_sanitizer_matches_the_api_sanitizer() -> None:
    """The context engine sanitizer mirrors the API log value sanitizer."""
    samples: tuple[object, ...] = (None, "plain", "proj\x01\n\r\x1fend", "x" * 300)
    for sample in samples:
        assert sanitize_log_value(sample) == api_sanitize_log_value(sample)
