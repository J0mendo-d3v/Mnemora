"""Deterministic UTF-8 byte budgeting for context items (S5; D4).

One measuring function, `measure_item_bytes`, defines the size of a selected
item: the canonical UTF-8 JSON encoding of the item (sorted keys, compact
separators, non-ASCII kept literal), the same serialization `compute_context_hash`
uses. The selected package size is that sum plus the fixed
`BUDGET_OVERHEAD_BYTES` envelope, and it never exceeds the requested budget.

Selection order is priority order: protected kinds first (input order), then the
remaining items by descending score with a stable item-key tie-break. An item
that does not fit is first shrunk on a code-point (UTF-8 safe) boundary with an
explicit ellipsis marker counted in the measured size; when even the smallest
shrunk form does not fit, that item and every lower-priority item are dropped.
Every dropped or shrunk item yields a recoverable `ContextPointer`.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence

from pydantic import BaseModel, ConfigDict, Field

from mnemora.context_engine.enums import ContextItemKind
from mnemora.context_engine.errors import ContextValidationError
from mnemora.context_engine.models import (
    HARD_MAX_CONTEXT_BUDGET_BYTES,
    MIN_CONTEXT_BUDGET_BYTES,
    BudgetReport,
    ContextItem,
)

BUDGET_OVERHEAD_BYTES = 256
ELLIPSIS_MARKER = "\u2026"
DEFAULT_PROTECTED_KINDS = (ContextItemKind.CONSTRAINT, ContextItemKind.DECISION)
POINTER_REASON_SHRUNK = "text_shrunk_to_fit"
POINTER_REASON_DROPPED = "dropped_budget_exhausted"

_FROZEN = ConfigDict(frozen=True, extra="forbid")


def measure_item_bytes(item: ContextItem) -> int:
    """Return the canonical UTF-8 JSON size in bytes of one context item."""
    payload = item.model_dump(mode="json")
    canonical = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return len(canonical.encode("utf-8"))


class ContextPointer(BaseModel):
    """Recoverable pointer to a dropped or shrunk item (S5, D4)."""

    model_config = _FROZEN

    item_key: str = Field(min_length=1)
    kind: ContextItemKind
    reason: str = Field(min_length=1)
    memory_id: str | None = None
    code_symbol_id: str | None = None
    path: str | None = None


class BudgetResult(BaseModel):
    """Selected items, budget report, truncation flags and recoverable pointers."""

    model_config = _FROZEN

    items: tuple[ContextItem, ...]
    report: BudgetReport
    pointers: tuple[ContextPointer, ...] = ()
    truncated_items: tuple[str, ...] = ()
    shrunk_items: tuple[str, ...] = ()


def item_key(item: ContextItem) -> str:
    """Stable identity for one item: its memory id, symbol id, path or content hash."""
    provenance = item.provenance
    if provenance.memory_id:
        return provenance.memory_id
    if provenance.code_symbol_id:
        return provenance.code_symbol_id
    if provenance.path:
        return provenance.path
    digest = hashlib.sha256(item.text.encode("utf-8")).hexdigest()[:16]
    return f"{item.kind.value}:{digest}"


def _pointer(item: ContextItem, reason: str) -> ContextPointer:
    return ContextPointer(
        item_key=item_key(item),
        kind=item.kind,
        reason=reason,
        memory_id=item.provenance.memory_id,
        code_symbol_id=item.provenance.code_symbol_id,
        path=item.provenance.path,
    )


def _validate_budget_bytes(budget_bytes: int) -> int:
    if budget_bytes < MIN_CONTEXT_BUDGET_BYTES or budget_bytes > HARD_MAX_CONTEXT_BUDGET_BYTES:
        raise ContextValidationError(
            f"budget_bytes must be between {MIN_CONTEXT_BUDGET_BYTES} and "
            f"{HARD_MAX_CONTEXT_BUDGET_BYTES}"
        )
    return budget_bytes


def _priority_order(
    items: Sequence[ContextItem], protected_kinds: set[ContextItemKind]
) -> list[ContextItem]:
    protected = [item for item in items if item.kind in protected_kinds]
    remaining = sorted(
        (item for item in items if item.kind not in protected_kinds),
        key=lambda item: (-item.score, item_key(item)),
    )
    return [*protected, *remaining]


def _shrink_text(item: ContextItem, remaining: int) -> str | None:
    """Return the longest text prefix plus ellipsis that fits, or None when none does."""
    text = item.text
    if not text:
        return None
    low, high = 1, len(text)
    best: str | None = None
    while low <= high:
        middle = (low + high) // 2
        candidate = text[:middle] + ELLIPSIS_MARKER
        if measure_item_bytes(item.model_copy(update={"text": candidate})) <= remaining:
            best = candidate
            low = middle + 1
        else:
            high = middle - 1
    return best


class ContextBudgetManager:
    """Fits context items into a UTF-8 byte budget with recoverable pointers."""

    def fit(
        self,
        items: Sequence[ContextItem],
        budget_bytes: int,
        *,
        protected_kinds: Sequence[ContextItemKind] = DEFAULT_PROTECTED_KINDS,
    ) -> BudgetResult:
        """Select, shrink or drop items so the measured size never exceeds the budget."""
        _validate_budget_bytes(budget_bytes)
        protected = set(protected_kinds)
        remaining = budget_bytes - BUDGET_OVERHEAD_BYTES
        selected: list[ContextItem] = []
        pointers: list[ContextPointer] = []
        truncated: list[str] = []
        shrunk: list[str] = []
        stopped = False

        for item in _priority_order(items, protected):
            key = item_key(item)
            size = measure_item_bytes(item)
            if not stopped and size <= remaining:
                selected.append(item)
                remaining -= size
                continue
            if not stopped:
                shrunk_text = _shrink_text(item, remaining)
                if shrunk_text is not None:
                    fitted = item.model_copy(update={"text": shrunk_text})
                    selected.append(fitted)
                    remaining -= measure_item_bytes(fitted)
                    shrunk.append(key)
                    pointers.append(_pointer(item, POINTER_REASON_SHRUNK))
                    continue
                stopped = True
            truncated.append(key)
            pointers.append(_pointer(item, POINTER_REASON_DROPPED))

        bytes_used = budget_bytes - remaining
        truncated_sections = tuple(
            kind for kind in ContextItemKind if any(p.kind is kind for p in pointers)
        )
        report = BudgetReport(
            budget_bytes=budget_bytes,
            bytes_used=bytes_used,
            token_estimate=bytes_used // 4,
            truncated=bool(pointers),
            truncated_sections=truncated_sections,
            dropped_items=len(truncated),
        )
        return BudgetResult(
            items=tuple(selected),
            report=report,
            pointers=tuple(pointers),
            truncated_items=tuple(truncated),
            shrunk_items=tuple(shrunk),
        )


__all__ = [
    "BUDGET_OVERHEAD_BYTES",
    "DEFAULT_PROTECTED_KINDS",
    "ELLIPSIS_MARKER",
    "POINTER_REASON_DROPPED",
    "POINTER_REASON_SHRUNK",
    "BudgetResult",
    "ContextBudgetManager",
    "ContextPointer",
    "item_key",
    "measure_item_bytes",
]
