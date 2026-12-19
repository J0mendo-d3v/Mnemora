"""Domain tests for the context_engine context (S4, S5, S11; D3, D4)."""

import hashlib
import json

import pytest
from pydantic import ValidationError

from mnemora.code_intel.freshness import FreshnessStatus
from mnemora.code_intel.kinds import Language
from mnemora.context_engine import (
    ALGORITHM_VERSION,
    DEFAULT_CONTEXT_BUDGET_BYTES,
    HARD_MAX_CONTEXT_BUDGET_BYTES,
    MIN_CONTEXT_BUDGET_BYTES,
    BudgetReport,
    ChannelSelection,
    ChannelWeights,
    Citation,
    ContextBuilder,
    ContextItem,
    ContextItemKind,
    ContextPackage,
    ContextRequest,
    ContextValidationError,
    Provenance,
    RrfParams,
    Span,
    compute_context_hash,
)
from mnemora.memory.enums import MemoryState


def _provenance(**overrides: object) -> Provenance:
    data: dict[str, object] = {
        "memory_id": "memory-1",
        "version_id": "version-1",
        "source_ids": ("source-1",),
        "evidence_ids": ("evidence-1",),
    }
    data.update(overrides)
    return Provenance(**data)


def _item(
    kind: ContextItemKind = ContextItemKind.MEMORY,
    text: str = "Use SQLite WAL mode",
    score: float = 0.5,
    channel_scores: dict[str, float] | None = None,
) -> ContextItem:
    return ContextItem(
        kind=kind,
        text=text,
        score=score,
        channel_scores=channel_scores or {"lexical": 0.5},
        provenance=_provenance(),
    )


def _budget(bytes_used: int = 100) -> BudgetReport:
    return BudgetReport(
        budget_bytes=DEFAULT_CONTEXT_BUDGET_BYTES,
        bytes_used=bytes_used,
        token_estimate=bytes_used // 4,
    )


def _package(**overrides: object) -> ContextPackage:
    data: dict[str, object] = {
        "items_by_section": {ContextItemKind.MEMORY: (_item(),)},
        "citations": (
            Citation(
                citation_id="c1",
                kind=ContextItemKind.MEMORY,
                label="memory-1",
            ),
        ),
        "budget": _budget(),
        "recoverable_pointers": ("memory-1",),
        "algorithm_version": ALGORITHM_VERSION,
        "pip_version": 1,
    }
    data.update(overrides)
    package = ContextPackage(**data)
    return ContextPackage(**{**data, "context_hash": compute_context_hash(package)})


def test_context_item_kinds_match_s4_sections() -> None:
    assert [kind.value for kind in ContextItemKind] == [
        "CONSTRAINT",
        "MEMORY",
        "EVIDENCE",
        "CODE_SYMBOL",
        "DECISION",
        "UNCERTAIN_FACT",
    ]


def test_typed_validation_error_is_a_value_error() -> None:
    assert issubclass(ContextValidationError, ValueError)


def test_context_request_defaults_match_d3_and_d4() -> None:
    request = ContextRequest(tenant_id="default", project_id="proj-1", query="wal mode")

    assert request.focus_symbols == ()
    assert request.focus_paths == ()
    assert request.state_filter is MemoryState.ACTIVE
    assert request.source_kinds == ()
    assert request.date_from is None
    assert request.date_to is None
    assert request.languages == ()
    assert request.channels == ChannelSelection()
    assert request.channels.lexical is True
    assert request.channels.semantic is False
    assert request.channels.code is True
    assert request.budget_bytes == DEFAULT_CONTEXT_BUDGET_BYTES == 32 * 1024


def test_context_request_accepts_budget_inclusive_bounds() -> None:
    low = ContextRequest(
        tenant_id="default",
        project_id="proj-1",
        query="q",
        budget_bytes=MIN_CONTEXT_BUDGET_BYTES,
    )
    high = ContextRequest(
        tenant_id="default",
        project_id="proj-1",
        query="q",
        budget_bytes=HARD_MAX_CONTEXT_BUDGET_BYTES,
    )

    assert low.budget_bytes == 2 * 1024
    assert high.budget_bytes == 128 * 1024


@pytest.mark.parametrize(
    "budget_bytes",
    [MIN_CONTEXT_BUDGET_BYTES - 1, HARD_MAX_CONTEXT_BUDGET_BYTES + 1, 0, -1],
)
def test_context_request_rejects_out_of_bounds_budget(budget_bytes: int) -> None:
    with pytest.raises(ValidationError, match="budget_bytes"):
        ContextRequest(
            tenant_id="default",
            project_id="proj-1",
            query="q",
            budget_bytes=budget_bytes,
        )


@pytest.mark.parametrize("state", [MemoryState.DEPRECATED, MemoryState.DELETED])
def test_context_request_never_allows_retired_state_filter(state: MemoryState) -> None:
    with pytest.raises(ValidationError, match="state_filter"):
        ContextRequest(
            tenant_id="default",
            project_id="proj-1",
            query="q",
            state_filter=state,
        )


def test_context_request_rejects_reversed_date_range() -> None:
    with pytest.raises(ValidationError, match="date_from"):
        ContextRequest(
            tenant_id="default",
            project_id="proj-1",
            query="q",
            date_from="2026-02-02T00:00:00+00:00",
            date_to="2026-02-01T00:00:00+00:00",
        )


def test_context_request_keeps_focus_languages_and_channels() -> None:
    request = ContextRequest(
        tenant_id="default",
        project_id="proj-1",
        query="q",
        focus_symbols=("app.models.User",),
        focus_paths=("app/models.py",),
        source_kinds=("session",),
        languages=(Language.PYTHON,),
        channels=ChannelSelection(lexical=True, semantic=True, code=False),
    )

    assert request.focus_symbols == ("app.models.User",)
    assert request.focus_paths == ("app/models.py",)
    assert request.source_kinds == ("session",)
    assert request.languages == (Language.PYTHON,)
    assert request.channels.semantic is True
    assert request.channels.code is False


def test_rrf_params_defaults_and_bounds() -> None:
    params = RrfParams()

    assert params.k == 60
    assert params.weights == ChannelWeights(lexical=1.0, semantic=1.0, code=1.0)
    assert params.candidate_limit == 50

    with pytest.raises(ValidationError):
        RrfParams(k=0)
    with pytest.raises(ValidationError):
        RrfParams(candidate_limit=0)
    with pytest.raises(ValidationError):
        ChannelWeights(lexical=-0.1)


def test_span_and_code_symbol_provenance_validate_bounds() -> None:
    provenance = Provenance(
        code_symbol_id="symbol-1",
        path="app/models.py",
        span=Span(start_line=3, start_column=1, end_line=8, end_column=10),
        freshness=FreshnessStatus.SYNCED,
    )

    assert provenance.memory_id is None
    assert provenance.code_symbol_id == "symbol-1"
    assert provenance.path == "app/models.py"
    assert provenance.span is not None and provenance.span.end_line == 8
    assert provenance.freshness is FreshnessStatus.SYNCED

    with pytest.raises(ValidationError):
        Span(start_line=0, start_column=1, end_line=1, end_column=2)
    with pytest.raises(ValidationError):
        Span(start_line=5, start_column=1, end_line=2, end_column=2)


def test_budget_report_estimates_tokens_from_bytes_and_flags_estimate() -> None:
    report = BudgetReport(
        budget_bytes=DEFAULT_CONTEXT_BUDGET_BYTES,
        bytes_used=103,
        token_estimate=25,
    )

    assert report.token_estimate == 103 // 4
    assert report.token_estimate_is_estimate is True
    assert report.truncated is False

    with pytest.raises(ValidationError, match="token_estimate"):
        BudgetReport(
            budget_bytes=DEFAULT_CONTEXT_BUDGET_BYTES,
            bytes_used=103,
            token_estimate=104,
        )
    with pytest.raises(ValidationError, match="bytes_used"):
        BudgetReport(
            budget_bytes=DEFAULT_CONTEXT_BUDGET_BYTES,
            bytes_used=DEFAULT_CONTEXT_BUDGET_BYTES + 1,
            token_estimate=(DEFAULT_CONTEXT_BUDGET_BYTES + 1) // 4,
        )


def test_context_package_hash_is_stable_under_key_order() -> None:
    first = _package(
        items_by_section={
            ContextItemKind.MEMORY: (_item(channel_scores={"lexical": 0.7, "semantic": 0.2}),),
        }
    )
    second = _package(
        items_by_section={
            ContextItemKind.MEMORY: (_item(channel_scores={"semantic": 0.2, "lexical": 0.7}),),
        }
    )

    assert first.context_hash == second.context_hash
    assert compute_context_hash(first) == compute_context_hash(second)
    assert len(first.context_hash) == 64
    assert (
        first.context_hash
        == hashlib.sha256(
            json.dumps(
                first.model_dump(mode="json", exclude={"context_hash"}),
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
            ).encode("utf-8")
        ).hexdigest()
    )


def test_context_package_hash_ignores_only_the_hash_field() -> None:
    package = _package()
    placeholder = ContextPackage(
        **{**package.model_dump(exclude={"context_hash"}), "context_hash": "0" * 64}
    )

    assert compute_context_hash(package) == compute_context_hash(placeholder)
    assert (
        ContextPackage(
            **{
                **package.model_dump(exclude={"context_hash"}),
                "context_hash": compute_context_hash(package),
            }
        ).context_hash
        == package.context_hash
    )


def test_context_package_hash_changes_with_content_provenance_and_versions() -> None:
    base = _package()
    variants = [
        _package(items_by_section={ContextItemKind.MEMORY: (_item(text="Other"),)}),
        _package(
            items_by_section={
                ContextItemKind.MEMORY: (
                    ContextItem(
                        kind=ContextItemKind.MEMORY,
                        text="Use SQLite WAL mode",
                        score=0.5,
                        channel_scores={"lexical": 0.5},
                        provenance=_provenance(version_id="version-2"),
                    ),
                ),
            }
        ),
        _package(pip_version=2),
        _package(algorithm_version="context-engine-v2"),
        _package(recoverable_pointers=("memory-2",)),
        _package(
            citations=(
                Citation(
                    citation_id="c1",
                    kind=ContextItemKind.MEMORY,
                    label="memory-2",
                ),
            )
        ),
    ]

    for variant in variants:
        assert variant.context_hash != base.context_hash


def test_context_package_hash_changes_with_section_key_order() -> None:
    first = _package(
        items_by_section={
            ContextItemKind.MEMORY: (_item(),),
            ContextItemKind.CONSTRAINT: (_item(kind=ContextItemKind.CONSTRAINT),),
        }
    )
    second = _package(
        items_by_section={
            ContextItemKind.CONSTRAINT: (_item(kind=ContextItemKind.CONSTRAINT),),
            ContextItemKind.MEMORY: (_item(),),
        }
    )

    assert first.context_hash == second.context_hash


def test_context_models_are_frozen() -> None:
    item = _item()

    with pytest.raises(ValidationError):
        item.text = "changed"


def test_context_builder_port_exposes_build() -> None:
    assert hasattr(ContextBuilder, "build")
