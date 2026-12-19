"""Failure isolation tests for optional channels and readers (S4, S5; D3)."""

from __future__ import annotations

from datetime import UTC, datetime

from context_engine_support import PROJECT, TENANT
from mnemora.code_intel.freshness import FreshnessStatus
from mnemora.code_intel.kinds import Language
from mnemora.config.pip import ProjectProfile
from mnemora.context_engine import (
    ChannelSelection,
    ContextBuildError,
    ContextEngineService,
    ContextItemKind,
    ContextRequest,
)
from mnemora.context_engine.ports import (
    CodeSymbolCandidate,
    DecisionCandidate,
    MemoryCandidate,
    MemoryProvenance,
)
from mnemora.memory.enums import Confidence, MemoryState

_DETAIL = "secret detail boom"


class _RaisingChannel:
    """Retrieval channel that always raises the given exception class."""

    def __init__(self, error: type[Exception]) -> None:
        self._error = error

    def search(self, request: ContextRequest, *, limit: int) -> tuple[object, ...]:
        raise self._error(_DETAIL)


class _WorkingMemoryChannel:
    """Memory channel returning one in-scope ACTIVE candidate."""

    def search(self, request: ContextRequest, *, limit: int) -> tuple[MemoryCandidate, ...]:
        return (
            MemoryCandidate(
                memory_id="mem-1",
                version_id="ver-1",
                tenant_id=TENANT,
                project_id=PROJECT,
                state=MemoryState.ACTIVE,
                confidence=Confidence.HIGH,
                text="wal mode keeps writes durable",
                score=1.0,
            ),
        )


class _WorkingCodeChannel:
    """Code channel returning one in-scope symbol."""

    def search(self, request: ContextRequest, *, limit: int) -> tuple[CodeSymbolCandidate, ...]:
        return (
            CodeSymbolCandidate(
                symbol_id="sym-1",
                tenant_id=TENANT,
                project_id=PROJECT,
                qualified_name="pkg.mod.User",
                name="User",
                file_path="pkg/mod.py",
                language=Language.PYTHON,
                start_line=1,
                start_column=1,
                end_line=2,
                end_column=1,
                signature="class User",
                score=1.0,
                freshness=FreshnessStatus.SYNCED,
                stale=False,
            ),
        )


class _WorkingProvenance:
    """Provenance reader returning no lineage rows."""

    def provenance_for(self, memory_ids, *, tenant_id: str, project_id: str):
        return {memory_id: MemoryProvenance(memory_id=memory_id) for memory_id in memory_ids}


class _RaisingProvenance:
    """Provenance reader that always raises the given exception class."""

    def __init__(self, error: type[Exception]) -> None:
        self._error = error

    def provenance_for(self, memory_ids, *, tenant_id: str, project_id: str):
        raise self._error(_DETAIL)


class _WorkingDecisions:
    """Decision reader returning one accepted verdict."""

    def list_accepted(self, **kwargs: object) -> tuple[DecisionCandidate, ...]:
        return (
            DecisionCandidate(
                verdict_id="verdict-1",
                tenant_id=TENANT,
                project_id=PROJECT,
                question="Keep WAL?",
                recommendation="recommend a1",
                created_at=datetime(2026, 2, 3, 12, 0, tzinfo=UTC),
            ),
        )


class _RaisingDecisions:
    """Decision reader that always raises the given exception class."""

    def __init__(self, error: type[Exception]) -> None:
        self._error = error

    def list_accepted(self, **kwargs: object) -> tuple[DecisionCandidate, ...]:
        raise self._error(_DETAIL)


class _OpenProfile:
    """Profile reader enabling every retrieval channel."""

    def get(self, tenant_id: str, project_id: str) -> ProjectProfile:
        return ProjectProfile(
            tenant_id=tenant_id,
            project_id=project_id,
            channels=ChannelSelection(lexical=True, semantic=True, code=True),
        )


def _service(**overrides: object) -> ContextEngineService:
    """Build a service with working defaults, overridden per test."""
    wiring: dict[str, object] = {
        "lexical": _WorkingMemoryChannel(),
        "provenance": _WorkingProvenance(),
        "decisions": _WorkingDecisions(),
        "profile": _OpenProfile(),
        "code": _WorkingCodeChannel(),
    }
    wiring.update(overrides)
    return ContextEngineService(**wiring)  # type: ignore[arg-type]


def _request(**overrides: object) -> ContextRequest:
    data: dict[str, object] = {
        "tenant_id": TENANT,
        "project_id": PROJECT,
        "query": "wal mode",
        "channels": {"lexical": True, "semantic": False, "code": True},
    }
    data.update(overrides)
    return ContextRequest(**data)  # type: ignore[arg-type]


def _diagnostic(result, channel: str):  # type: ignore[no-untyped-def]
    return next(entry for entry in result.diagnostics.channels if entry.channel == channel)


def test_semantic_failure_degrades_and_keeps_other_channels() -> None:
    service = _service(semantic=_RaisingChannel(ValueError))
    request = _request(channels={"lexical": True, "semantic": True, "code": True})

    result = service.build_detailed(request)

    semantic = _diagnostic(result, "semantic")
    assert semantic.used is False
    assert semantic.reason == "unavailable:ValueError"
    assert _DETAIL not in (semantic.reason or "")
    sections = result.package.items_by_section
    assert [item.provenance.memory_id for item in sections[ContextItemKind.MEMORY]] == ["mem-1"]
    assert [item.provenance.code_symbol_id for item in sections[ContextItemKind.CODE_SYMBOL]] == [
        "sym-1"
    ]


def test_code_failure_degrades_and_keeps_other_channels() -> None:
    service = _service(code=_RaisingChannel(OSError))

    result = service.build_detailed(_request())

    code = _diagnostic(result, "code")
    assert code.used is False
    assert code.reason == "unavailable:OSError"
    assert ContextItemKind.MEMORY in result.package.items_by_section
    assert ContextItemKind.CODE_SYMBOL not in result.package.items_by_section


def test_provenance_failure_degrades_and_keeps_items() -> None:
    service = _service(provenance=_RaisingProvenance(RuntimeError))

    result = service.build_detailed(_request())

    provenance = _diagnostic(result, "provenance")
    assert provenance.used is False
    assert provenance.reason == "unavailable:RuntimeError"
    sections = result.package.items_by_section
    assert [item.provenance.memory_id for item in sections[ContextItemKind.MEMORY]] == ["mem-1"]
    assert ContextItemKind.EVIDENCE not in sections
    assert ContextItemKind.DECISION in sections


def test_decisions_failure_degrades_and_keeps_items() -> None:
    service = _service(decisions=_RaisingDecisions(LookupError))

    result = service.build_detailed(_request())

    decisions = _diagnostic(result, "decisions")
    assert decisions.used is False
    assert decisions.reason == "unavailable:LookupError"
    sections = result.package.items_by_section
    assert ContextItemKind.MEMORY in sections
    assert ContextItemKind.DECISION not in sections


def test_lexical_failure_degrades_and_keeps_code_channel() -> None:
    service = _service(lexical=_RaisingChannel(RuntimeError))

    result = service.build_detailed(_request())

    lexical = _diagnostic(result, "lexical")
    assert lexical.used is False
    assert lexical.reason == "unavailable:RuntimeError"
    assert ContextItemKind.MEMORY not in result.package.items_by_section
    assert [
        item.provenance.code_symbol_id
        for item in result.package.items_by_section[ContextItemKind.CODE_SYMBOL]
    ] == ["sym-1"]


def test_all_retrieval_channels_failing_raise_a_typed_build_error() -> None:
    service = _service(
        lexical=_RaisingChannel(RuntimeError),
        semantic=_RaisingChannel(ValueError),
        code=_RaisingChannel(OSError),
    )
    request = _request(channels={"lexical": True, "semantic": True, "code": True})

    try:
        service.build_detailed(request)
    except ContextBuildError as exc:
        message = str(exc)
    else:
        raise AssertionError("ContextBuildError was not raised")

    assert "lexical:RuntimeError" in message
    assert "semantic:ValueError" in message
    assert "code:OSError" in message
    assert _DETAIL not in message


def test_sole_enabled_channel_failing_raises_a_typed_build_error() -> None:
    service = _service(code=_RaisingChannel(OSError))
    request = _request(channels={"lexical": False, "semantic": False, "code": True})

    try:
        service.build_detailed(request)
    except ContextBuildError as exc:
        assert "code:OSError" in str(exc)
    else:
        raise AssertionError("ContextBuildError was not raised")


def test_diagnostics_report_every_retrieval_channel_and_reader() -> None:
    service = _service()

    result = service.build_detailed(_request())

    assert [entry.channel for entry in result.diagnostics.channels] == [
        "lexical",
        "semantic",
        "code",
        "provenance",
        "decisions",
    ]
    provenance = _diagnostic(result, "provenance")
    assert provenance.used is True
    decisions = _diagnostic(result, "decisions")
    assert decisions.used is True
    assert decisions.candidates == 1
