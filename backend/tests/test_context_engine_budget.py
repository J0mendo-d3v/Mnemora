"""Tests for the UTF-8 byte budget manager (S5; D4)."""

from __future__ import annotations

import json

import pytest

from mnemora.context_engine import (
    HARD_MAX_CONTEXT_BUDGET_BYTES,
    MIN_CONTEXT_BUDGET_BYTES,
    ContextItem,
    ContextItemKind,
    ContextValidationError,
    Provenance,
)
from mnemora.context_engine.budget import (
    BUDGET_OVERHEAD_BYTES,
    DEFAULT_PROTECTED_KINDS,
    ELLIPSIS_MARKER,
    POINTER_REASON_DROPPED,
    POINTER_REASON_SHRUNK,
    BudgetResult,
    ContextBudgetManager,
    measure_item_bytes,
)

DENSE_CORPUS_TEXT = "Regla de contexto ñandú 日本語 🚀 con detalle técnico repetido. "


def _item(
    key: str,
    *,
    kind: ContextItemKind = ContextItemKind.MEMORY,
    text: str = "Use SQLite WAL mode",
    score: float = 0.5,
) -> ContextItem:
    provenance = (
        Provenance(memory_id=key)
        if kind is not ContextItemKind.CODE_SYMBOL
        else Provenance(code_symbol_id=key, path=f"src/{key}.py")
    )
    return ContextItem(
        kind=kind,
        text=text,
        score=score,
        channel_scores={"lexical": score},
        provenance=provenance,
    )


def _dense_corpus(count: int = 40) -> list[ContextItem]:
    kinds = list(ContextItemKind)
    corpus: list[ContextItem] = []
    for index in range(count):
        corpus.append(
            _item(
                f"item-{index:03d}",
                kind=kinds[index % len(kinds)],
                text=f"{DENSE_CORPUS_TEXT * (1 + index % 5)} [{index}]",
                score=round(1.0 - (index % 13) / 20, 4),
            )
        )
    return corpus


def test_measure_item_bytes_matches_canonical_json_size() -> None:
    item = _item("memory-1", text="ñ 日本 🚀")
    expected = len(
        json.dumps(
            item.model_dump(mode="json"),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode("utf-8")
    )

    assert measure_item_bytes(item) == expected
    assert measure_item_bytes(_item("memory-1", text="ñ 日本 🚀" * 4)) > expected


def test_fit_selects_a_fitting_corpus_with_accounting() -> None:
    items = [_item("memory-1", score=0.9), _item("memory-2", score=0.8)]
    result = ContextBudgetManager().fit(items, 4096)

    assert isinstance(result, BudgetResult)
    assert list(result.items) == items
    assert result.pointers == ()
    assert result.truncated_items == ()
    assert result.shrunk_items == ()
    expected_bytes = BUDGET_OVERHEAD_BYTES + sum(measure_item_bytes(item) for item in items)
    assert result.report.bytes_used == expected_bytes
    assert result.report.budget_bytes == 4096
    assert result.report.token_estimate == expected_bytes // 4
    assert result.report.token_estimate_is_estimate is True
    assert result.report.truncated is False
    assert result.report.dropped_items == 0


def test_fit_keeps_protected_kinds_first_and_drops_low_scores_first() -> None:
    assert DEFAULT_PROTECTED_KINDS == (
        ContextItemKind.CONSTRAINT,
        ContextItemKind.DECISION,
    )
    low = _item(
        "constraint-low",
        kind=ContextItemKind.CONSTRAINT,
        text="No escribir memoria",
        score=0.1,
    )
    items = [
        _item("memory-high", score=0.99),
        _item("memory-mid", score=0.5),
        low,
        _item("memory-low", score=0.01),
    ]
    one_budget = 4096
    result = ContextBudgetManager().fit(items, one_budget)

    assert result.items[0] == low
    assert [item.provenance.memory_id for item in result.items[1:]] == [
        "memory-high",
        "memory-mid",
        "memory-low",
    ]

    tight_extra = measure_item_bytes(items[0]) + measure_item_bytes(items[1])
    tight = BUDGET_OVERHEAD_BYTES + measure_item_bytes(low) + tight_extra - 1
    tight_result = ContextBudgetManager().fit(items, max(tight, MIN_CONTEXT_BUDGET_BYTES))
    assert ContextItemKind.CONSTRAINT in {item.kind for item in tight_result.items}


def test_fit_stops_at_the_first_remaining_item_that_does_not_fit() -> None:
    high = _item("high", text="A" * 2000, score=0.9)
    blocked = _item("blocked", text="B" * 6000, score=0.8)
    small = _item("small", text="c", score=0.01)
    blocked_min = measure_item_bytes(
        blocked.model_copy(update={"text": blocked.text[:1] + ELLIPSIS_MARKER})
    )
    budget = BUDGET_OVERHEAD_BYTES + measure_item_bytes(high) + blocked_min - 1
    assert budget >= MIN_CONTEXT_BUDGET_BYTES
    assert measure_item_bytes(small) <= budget - BUDGET_OVERHEAD_BYTES - measure_item_bytes(high)

    result = ContextBudgetManager().fit([small, blocked, high], budget)

    assert [item.provenance.memory_id for item in result.items] == ["high"]
    assert result.truncated_items == ("blocked", "small")
    assert result.shrunk_items == ()
    assert result.report.bytes_used == BUDGET_OVERHEAD_BYTES + measure_item_bytes(high)
    assert result.report.bytes_used <= budget
    assert result.report.truncated is True
    assert result.report.dropped_items == 2
    assert result.report.truncated_sections == (ContextItemKind.MEMORY,)
    assert [pointer.item_key for pointer in result.pointers] == ["blocked", "small"]
    assert {pointer.reason for pointer in result.pointers} == {POINTER_REASON_DROPPED}


def test_fit_shrinks_text_on_a_character_boundary_before_dropping() -> None:
    item = _item("big", text="日本語 🚀 " * 400, score=0.9)
    budget = MIN_CONTEXT_BUDGET_BYTES

    result = ContextBudgetManager().fit([item], budget)

    selected = result.items[0]
    remaining = budget - BUDGET_OVERHEAD_BYTES
    assert selected.text != item.text
    assert selected.text.endswith(ELLIPSIS_MARKER)
    assert item.text.startswith(selected.text[: -len(ELLIPSIS_MARKER)])
    assert len(selected.text) < len(item.text)
    assert selected.text.encode("utf-8")
    assert measure_item_bytes(selected) <= remaining
    kept = len(selected.text) - len(ELLIPSIS_MARKER)
    longer = item.model_copy(update={"text": item.text[: kept + 1] + ELLIPSIS_MARKER})
    assert measure_item_bytes(longer) > remaining

    assert result.shrunk_items == ("big",)
    assert result.truncated_items == ()
    assert result.report.truncated is True
    assert result.report.truncated_sections == (ContextItemKind.MEMORY,)
    assert result.report.bytes_used == BUDGET_OVERHEAD_BYTES + measure_item_bytes(selected)
    assert [pointer.reason for pointer in result.pointers] == [POINTER_REASON_SHRUNK]
    assert result.pointers[0].kind is ContextItemKind.MEMORY
    assert result.pointers[0].memory_id == "big"


def test_fit_shrinks_a_protected_item_when_it_alone_exceeds_the_budget() -> None:
    constraint = _item(
        "constraint-big",
        kind=ContextItemKind.CONSTRAINT,
        text="No modificar producción 日本 🚀 " * 300,
        score=0.1,
    )
    budget = MIN_CONTEXT_BUDGET_BYTES

    result = ContextBudgetManager().fit([constraint], budget)

    selected = result.items[0]
    assert selected.kind is ContextItemKind.CONSTRAINT
    assert selected.text.endswith(ELLIPSIS_MARKER)
    assert measure_item_bytes(selected) + BUDGET_OVERHEAD_BYTES <= budget
    assert result.shrunk_items == ("constraint-big",)
    assert result.report.truncated is True
    assert result.pointers[0].reason == POINTER_REASON_SHRUNK


@pytest.mark.parametrize(
    "budget_bytes",
    [
        MIN_CONTEXT_BUDGET_BYTES - 1,
        HARD_MAX_CONTEXT_BUDGET_BYTES + 1,
        0,
        -1,
    ],
)
def test_fit_rejects_invalid_budgets(budget_bytes: int) -> None:
    with pytest.raises(ContextValidationError, match="budget_bytes"):
        ContextBudgetManager().fit([_item("memory-1")], budget_bytes)


def test_fit_handles_an_empty_corpus() -> None:
    result = ContextBudgetManager().fit([], MIN_CONTEXT_BUDGET_BYTES)

    assert result.items == ()
    assert result.pointers == ()
    assert result.truncated_items == ()
    assert result.shrunk_items == ()
    assert result.report.bytes_used == BUDGET_OVERHEAD_BYTES
    assert result.report.truncated is False


def test_fit_reports_pointers_with_kind_id_path_and_reason() -> None:
    corpus = [
        _item("symbol-a", kind=ContextItemKind.CODE_SYMBOL, text="def a(): " * 900, score=0.9),
        _item("symbol-b", kind=ContextItemKind.CODE_SYMBOL, text="def b(): " * 900, score=0.8),
    ]
    result = ContextBudgetManager().fit(corpus, MIN_CONTEXT_BUDGET_BYTES)

    assert len(result.items) == 1
    assert {pointer.item_key: pointer.reason for pointer in result.pointers} == {
        "symbol-a": POINTER_REASON_SHRUNK,
        "symbol-b": POINTER_REASON_DROPPED,
    }
    dropped_key = result.truncated_items[0]
    pointer = next(entry for entry in result.pointers if entry.item_key == dropped_key)
    dropped = next(item for item in corpus if item.provenance.code_symbol_id == pointer.item_key)
    assert pointer.kind is ContextItemKind.CODE_SYMBOL
    assert pointer.code_symbol_id == dropped.provenance.code_symbol_id
    assert pointer.path == dropped.provenance.path
    assert pointer.memory_id is None
    assert result.truncated_items == ("symbol-b",)


def test_fit_honors_custom_protected_kinds() -> None:
    memory = _item("memory-low", kind=ContextItemKind.MEMORY, text="m" * 2000, score=0.01)
    evidence = _item("evidence-high", kind=ContextItemKind.EVIDENCE, text="e" * 2000, score=0.99)
    result = ContextBudgetManager().fit(
        [evidence, memory],
        MIN_CONTEXT_BUDGET_BYTES,
        protected_kinds=(ContextItemKind.MEMORY,),
    )

    assert [item.provenance.memory_id for item in result.items] == ["memory-low"]
    assert result.truncated_items == ("evidence-high",)


BUDGET_SAMPLES = (
    MIN_CONTEXT_BUDGET_BYTES,
    2560,
    3072,
    4096,
    6144,
    8192,
    12288,
    16384,
    24576,
    32768,
    49152,
    65536,
    98304,
    HARD_MAX_CONTEXT_BUDGET_BYTES,
)


@pytest.mark.parametrize("budget_bytes", BUDGET_SAMPLES)
def test_fit_property_invariants_across_budgets_on_dense_multibyte_corpus(
    budget_bytes: int,
) -> None:
    corpus = _dense_corpus()
    manager = ContextBudgetManager()
    result = manager.fit(corpus, budget_bytes)

    def key_of(item: ContextItem) -> str:
        return item.provenance.memory_id or item.provenance.code_symbol_id or ""

    input_keys = [key_of(item) for item in corpus]
    selected_keys = [key_of(item) for item in result.items]
    selected_bytes = BUDGET_OVERHEAD_BYTES + sum(measure_item_bytes(item) for item in result.items)

    assert selected_bytes == result.report.bytes_used <= budget_bytes
    assert result.report.budget_bytes == budget_bytes
    assert result.report.token_estimate == selected_bytes // 4
    assert result.report.dropped_items == len(result.truncated_items)
    assert len(selected_keys) == len(set(selected_keys))
    assert set(selected_keys) <= set(input_keys)
    assert set(result.shrunk_items) <= set(selected_keys)
    assert set(result.truncated_items) <= set(input_keys)
    assert set(selected_keys) | set(result.truncated_items) == set(input_keys)
    assert not set(result.truncated_items) & set(selected_keys)
    assert {pointer.item_key for pointer in result.pointers} == set(result.truncated_items) | set(
        result.shrunk_items
    )
    for item in result.items:
        assert item.text.encode("utf-8")
        assert measure_item_bytes(item) >= 0
    assert result.report.truncated is bool(result.pointers)

    again = manager.fit(corpus, budget_bytes)
    assert again == result

    refit = manager.fit(result.items, budget_bytes)
    assert refit.items == result.items
    assert refit.pointers == ()
    assert refit.truncated_items == ()
    assert refit.shrunk_items == ()
    assert refit.report.bytes_used == result.report.bytes_used
    assert refit.report.truncated is False


def test_fit_keeps_protected_kinds_when_the_corpus_is_large() -> None:
    corpus = _dense_corpus(count=60)
    result = ContextBudgetManager().fit(corpus, MIN_CONTEXT_BUDGET_BYTES)
    protected_kinds = set(DEFAULT_PROTECTED_KINDS)
    protected_input = [item for item in corpus if item.kind in protected_kinds]

    assert result.items
    assert result.items[0].kind in protected_kinds
    assert {item.kind for item in result.items} & protected_kinds
    assert len(result.items) <= len(corpus)
    assert protected_input


def test_fit_fits_the_whole_dense_corpus_at_the_hard_max_budget() -> None:
    corpus = _dense_corpus()
    result = ContextBudgetManager().fit(corpus, budget_bytes=HARD_MAX_CONTEXT_BUDGET_BYTES)

    assert len(result.items) == len(corpus)
    assert result.truncated_items == ()
    assert result.shrunk_items == ()
    assert result.pointers == ()
    assert result.report.truncated is False
    text_by_key = {
        item.provenance.memory_id or item.provenance.code_symbol_id: item.text for item in corpus
    }
    assert {
        item.provenance.memory_id or item.provenance.code_symbol_id: item.text
        for item in result.items
    } == text_by_key
