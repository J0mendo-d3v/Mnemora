"""Compact budgeted code guide for agents (S4).

Answers a short natural-language intent with at most three recommended modules
or symbols. The primary result comes first together with its read coordinates
(relative path, line range and a ready `read` hint); secondary results follow.
Every item carries only verified evidence: definitive callers from the graph,
the statically proven test blocks of the related-test mapping (S3) and, when
available, the weak co-change hint (S2). Ranking is the existing code
search/explore ranking; this module adds no ranking of its own.

The rendered `text` field fits the requested byte budget exactly. The primary
result and its coordinates are reserved before any optional detail, and whole
items (or whole optional blocks of one item) are dropped instead of cutting
anything mid-item. Dropped results are reported through `shown`/`total` and a
`partial` flag with a reason code. The service is read-only: it never writes,
never executes repository code and keeps the structured endpoints unchanged.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace

from mnemora.code_intel.cochange import CoChangeEvidence, CoChangeService
from mnemora.code_intel.duplicate_helpers import duplicate_helpers_for
from mnemora.code_intel.evidence import encode_evidence_token
from mnemora.code_intel.explore import ranked_search_hits
from mnemora.code_intel.freshness import FreshnessService
from mnemora.code_intel.kinds import SymbolKind
from mnemora.code_intel.queries import CALL_EDGE_KINDS, symbol_view
from mnemora.code_intel.query_ports import (
    DEFAULT_GUIDE_MAX_BYTES,
    GUIDE_MAX_ITEMS,
    GUIDE_PARTIAL_BUDGET,
    GUIDE_PARTIAL_ITEM_LIMIT,
    HARD_MAX_GUIDE_MAX_BYTES,
    MAX_GUIDE_INTENT_CHARS,
    CodeFreshnessInfo,
    CodeGuideCaller,
    CodeGuideItem,
    CodeGuideResponse,
    CodeQueryReadPort,
    CodeQueryValidationError,
    QuerySymbol,
    freshness_info,
)
from mnemora.code_intel.registration import RegisteredProject
from mnemora.code_intel.related_tests import (
    CodeRelatedTest,
    RelatedTestEvidence,
    related_tests_for,
)
from mnemora.code_intel.reuse_rules import (
    MAX_GUIDE_REUSE_RULES,
    REUSE_RULE_STALE_MARKER,
    REUSE_RULE_SYMBOL_MISSING_MARKER,
    CodeReuseRule,
    ReuseRuleReadPort,
)
from mnemora.ingestion.sanitization import contains_secret_like

_GUIDE_CALLER_LIMIT = 3
_GUIDE_TESTS_LIMIT = 3


@dataclass(frozen=True, slots=True)
class GuideQuery:
    """Input for `code.guide`: a short intent plus an optional byte budget."""

    intent: str
    max_bytes: int = DEFAULT_GUIDE_MAX_BYTES


def _validate_intent(intent: str) -> str:
    if len(intent) > MAX_GUIDE_INTENT_CHARS:
        raise CodeQueryValidationError(
            f"intent must be at most {MAX_GUIDE_INTENT_CHARS} characters"
        )
    cleaned = intent.strip()
    if not cleaned:
        raise CodeQueryValidationError("intent must not be blank")
    return cleaned


def _validate_budget(max_bytes: int) -> None:
    if max_bytes < 1 or max_bytes > HARD_MAX_GUIDE_MAX_BYTES:
        raise CodeQueryValidationError(
            f"max_bytes must be between 1 and {HARD_MAX_GUIDE_MAX_BYTES}"
        )


def _safe_text(value: str) -> str:
    """Reuse the code query layer's redaction for every rendered field."""
    return "[REDACTED]" if contains_secret_like(value) else value


def _read_hint(file_path: str, start_line: int, end_line: int) -> str:
    return f"{file_path}:{start_line}-{end_line}"


def _verified_callers(
    read_port: CodeQueryReadPort, project: RegisteredProject, symbol: QuerySymbol
) -> tuple[CodeGuideCaller, ...]:
    """Return definitive incoming callers of `symbol`, deterministically bounded."""
    edges = read_port.incoming_edges(
        symbol.id,
        tenant_id=project.tenant_id,
        project_id=project.project_id,
        edge_kinds=CALL_EDGE_KINDS,
    )
    callers: dict[tuple[str, str, int, int], CodeGuideCaller] = {}
    for edge in edges:
        source = read_port.get_symbol(
            edge.source_id,
            tenant_id=project.tenant_id,
            project_id=project.project_id,
        )
        if source is None or source.id == symbol.id:
            continue
        key = (source.qualified_name, source.file_path, source.start_line, source.end_line)
        callers.setdefault(
            key,
            CodeGuideCaller(
                qualified_name=_safe_text(source.qualified_name),
                file_path=_safe_text(source.file_path),
                start_line=source.start_line,
                end_line=source.end_line,
            ),
        )
    ordered = sorted(
        callers.values(),
        key=lambda item: (
            item.qualified_name,
            item.file_path,
            item.start_line,
            item.end_line,
        ),
    )
    return tuple(ordered[:_GUIDE_CALLER_LIMIT])


def _verified_tests(
    read_port: CodeQueryReadPort, project: RegisteredProject, symbol: QuerySymbol
) -> tuple[CodeRelatedTest, ...]:
    """Keep only statically proven test blocks from the related-test mapping."""
    tests = [
        CodeRelatedTest(
            name=_safe_text(item.name),
            path=_safe_text(item.path),
            start_line=item.start_line,
            end_line=item.end_line,
            evidence=item.evidence,
        )
        for item in related_tests_for(read_port, project, symbol)
        if item.evidence is RelatedTestEvidence.VERIFIED
    ]
    return tuple(tests[:_GUIDE_TESTS_LIMIT])


def _evidence_token(
    read_port: CodeQueryReadPort, project: RegisteredProject, symbol: QuerySymbol
) -> str | None:
    """Build the bounded token from the indexed file hash; never file contents.

    The token is optional, so an item that cannot be encoded (invalid line
    coordinates, a hash that is not lowercase hex or a token over the size
    bound) is returned without it instead of failing the whole guide.
    """
    file_sha256 = read_port.get_file_sha256(
        symbol.file_path, tenant_id=project.tenant_id, project_id=project.project_id
    )
    if file_sha256 is None:
        return None
    try:
        return encode_evidence_token(
            project_id=project.project_id,
            path=symbol.file_path,
            start_line=symbol.start_line,
            end_line=symbol.end_line,
            sha256=file_sha256,
        )
    except (UnicodeEncodeError, ValueError, TypeError):
        return None


def _guide_item(
    read_port: CodeQueryReadPort,
    project: RegisteredProject,
    symbol: QuerySymbol,
    *,
    cochange: CoChangeService | None,
    reuse_rules: Sequence[CodeReuseRule] = (),
) -> CodeGuideItem:
    view = symbol_view(symbol)
    is_module = symbol.kind is SymbolKind.MODULE
    evidence: CoChangeEvidence | None = None
    if cochange is not None and not is_module:
        candidate = cochange.evidence_for(project, symbol.file_path)
        if candidate.files:
            evidence = candidate
    return CodeGuideItem(
        qualified_name=_safe_text(view.qualified_name),
        kind=view.kind,
        file_path=_safe_text(view.file_path),
        start_line=view.start_line,
        end_line=view.end_line,
        read_hint=_read_hint(_safe_text(view.file_path), view.start_line, view.end_line),
        evidence_token=_evidence_token(read_port, project, symbol),
        callers=() if is_module else _verified_callers(read_port, project, symbol),
        tests=() if is_module else _verified_tests(read_port, project, symbol),
        co_changed=evidence,
        duplicate_helpers=() if is_module else duplicate_helpers_for(read_port, project, symbol),
        reuse_rules=tuple(reuse_rules),
    )


def _item_lines(item: CodeGuideItem) -> list[str]:
    """Render one item's optional blocks; a block is dropped whole, never cut."""
    lines: list[str] = []
    if item.callers:
        rendered = "; ".join(
            f"{caller.qualified_name} "
            f"{_read_hint(caller.file_path, caller.start_line, caller.end_line)}"
            for caller in item.callers
        )
        lines.append(f"callers: {rendered}")
    if item.tests:
        rendered = "; ".join(
            f"{test.name} {test.path}:{test.start_line}-{test.end_line}" for test in item.tests
        )
        lines.append(f"tests: {rendered}")
    if item.co_changed is not None and item.co_changed.files:
        pairs = ", ".join(
            f"{_safe_text(changed.path)} ({changed.commits})" for changed in item.co_changed.files
        )
        lines.append(f"co-changed (weak): {pairs}")
    if item.duplicate_helpers:
        rendered = "; ".join(
            f"{helper.qualified_name} "
            f"{_read_hint(_safe_text(helper.file_path), helper.start_line, helper.end_line)}"
            for helper in item.duplicate_helpers
        )
        lines.append(f"duplicate ({item.duplicate_helpers[0].label}): {rendered}")
    for rule in item.reuse_rules:
        markers = []
        if rule.stale:
            markers.append(REUSE_RULE_STALE_MARKER)
        if rule.symbol_missing:
            markers.append(REUSE_RULE_SYMBOL_MISSING_MARKER)
        line = f"reuse-rule: {_safe_text(rule.text)}"
        if markers:
            line = " ".join([line, *(f"({marker})" for marker in markers)])
        lines.append(line)
    return lines


def _head_line(item: CodeGuideItem, index: int) -> str:
    return f"{index}. {item.qualified_name} [{item.kind.value}] read {item.read_hint}"


def _head_lines(item: CodeGuideItem, index: int) -> list[str]:
    """Render the reserved item unit: head coordinates plus the optional token line."""
    lines = [_head_line(item, index)]
    if item.evidence_token is not None:
        lines.append(f"evidence: {item.evidence_token}")
    return lines


def _header_line(freshness: CodeFreshnessInfo) -> str:
    return f"freshness: {freshness.status.value}"


def _render_text(
    freshness: CodeFreshnessInfo,
    primary: CodeGuideItem | None,
    secondary: Sequence[CodeGuideItem],
) -> str:
    lines = [_header_line(freshness)]
    if primary is not None:
        lines.extend(_head_lines(primary, 1))
        lines.extend(_item_lines(primary))
    for offset, item in enumerate(secondary, start=2):
        lines.extend(_head_lines(item, offset))
        lines.extend(_item_lines(item))
    return "\n".join(lines)


def _fits(
    max_bytes: int,
    freshness: CodeFreshnessInfo,
    items: Sequence[CodeGuideItem],
) -> bool:
    text = _render_text(freshness, items[0] if items else None, items[1:] if items else ())
    return len(text.encode("utf-8")) <= max_bytes


def _restore_optional_blocks(
    max_bytes: int,
    freshness: CodeFreshnessInfo,
    committed: Sequence[CodeGuideItem],
    original: CodeGuideItem,
) -> CodeGuideItem:
    """Add back optional detail whole while the rendering still fits."""
    restored = _head_only(original)
    candidates = (
        replace(restored, evidence_token=original.evidence_token),
        replace(restored, evidence_token=original.evidence_token, callers=original.callers),
        replace(
            restored,
            evidence_token=original.evidence_token,
            callers=original.callers,
            tests=original.tests,
        ),
        replace(
            restored,
            evidence_token=original.evidence_token,
            callers=original.callers,
            tests=original.tests,
            co_changed=original.co_changed,
        ),
        replace(
            restored,
            evidence_token=original.evidence_token,
            callers=original.callers,
            tests=original.tests,
            co_changed=original.co_changed,
            duplicate_helpers=original.duplicate_helpers,
        ),
        replace(
            restored,
            evidence_token=original.evidence_token,
            callers=original.callers,
            tests=original.tests,
            co_changed=original.co_changed,
            duplicate_helpers=original.duplicate_helpers,
            reuse_rules=original.reuse_rules,
        ),
    )
    for trial in candidates:
        if _fits(max_bytes, freshness, [*committed, trial]):
            restored = trial
    return restored


def _head_only(item: CodeGuideItem) -> CodeGuideItem:
    """Reserved unit of one item: head coordinates, no token and no optional blocks."""
    return replace(
        item,
        evidence_token=None,
        callers=(),
        tests=(),
        co_changed=None,
        duplicate_helpers=(),
        reuse_rules=(),
    )


def _dropped_detail(original: CodeGuideItem, kept: CodeGuideItem) -> bool:
    """True when a verified block was cut; omitting the optional token is not a cut."""
    return replace(original, evidence_token=kept.evidence_token) != kept


def _apply_budget(
    *,
    max_bytes: int,
    freshness: CodeFreshnessInfo,
    items: Sequence[CodeGuideItem],
    total: int,
) -> tuple[CodeGuideItem | None, tuple[CodeGuideItem, ...], str | None, bool]:
    """Reserve the primary result first, then drop optional detail and whole items.

    The evidence token is optional: a budget that fits an item head but not its
    token line keeps the item and omits only the token. The answer is partial only
    when a ranked result or a verified detail block was actually cut.
    """
    if len(_header_line(freshness).encode("utf-8")) > max_bytes:
        return None, (), (GUIDE_PARTIAL_BUDGET if total else None), total > 0
    if _fits(max_bytes, freshness, items):
        primary = items[0] if items else None
        secondary = tuple(items[1:])
        if total > len(items):
            return primary, secondary, GUIDE_PARTIAL_ITEM_LIMIT, True
        return primary, secondary, None, False

    final_items: list[CodeGuideItem] = []
    dropped = False
    for item in items:
        if not _fits(max_bytes, freshness, [*final_items, _head_only(item)]):
            dropped = True
            break
        restored = _restore_optional_blocks(max_bytes, freshness, final_items, item)
        if _dropped_detail(item, restored):
            dropped = True
        final_items.append(restored)
    if len(final_items) < len(items) or total > len(items):
        dropped = True
    primary = final_items[0] if final_items else None
    secondary = tuple(final_items[1:])
    if not dropped:
        return primary, secondary, None, False
    return primary, secondary, GUIDE_PARTIAL_BUDGET, True


def _render_fitting_text(
    freshness: CodeFreshnessInfo,
    primary: CodeGuideItem | None,
    secondary: Sequence[CodeGuideItem],
    max_bytes: int,
) -> str:
    """Return the rendered text, or an empty text when even the header exceeds budget."""
    text = _render_text(freshness, primary, secondary)
    if len(text.encode("utf-8")) <= max_bytes:
        return text
    return ""


class CodeGuideService:
    """Read-only compact guide service over the existing search/explore ranking."""

    def __init__(
        self,
        *,
        read_port: CodeQueryReadPort,
        freshness: FreshnessService,
        cochange: CoChangeService | None = None,
        reuse_rules: ReuseRuleReadPort | None = None,
    ) -> None:
        self._read_port = read_port
        self._freshness = freshness
        self._cochange = cochange
        self._reuse_rules = reuse_rules

    def guide(self, project: RegisteredProject, query: GuideQuery) -> CodeGuideResponse:
        """Build a compact guide answer that fits the requested byte budget."""
        cleaned = _validate_intent(query.intent)
        _validate_budget(query.max_bytes)
        fresh = freshness_info(self._freshness.check(project))

        ranked = ranked_search_hits(
            self._read_port,
            query=cleaned,
            tenant_id=project.tenant_id,
            project_id=project.project_id,
        )
        symbols: list[QuerySymbol] = []
        seen: set[str] = set()
        for hit in ranked:
            if hit.symbol.id in seen:
                continue
            seen.add(hit.symbol.id)
            symbols.append(hit.symbol)
        total = len(symbols)
        top_symbols = symbols[:GUIDE_MAX_ITEMS]
        rules_by_path: dict[str, tuple[CodeReuseRule, ...]] = {}
        if self._reuse_rules is not None and top_symbols:
            rules_by_path = self._rules_for_files(
                project, tuple(sorted({symbol.file_path for symbol in top_symbols}))
            )
        items = tuple(
            _guide_item(
                self._read_port,
                project,
                symbol,
                cochange=self._cochange,
                reuse_rules=self._rules_for_symbol(rules_by_path.get(symbol.file_path, ()), symbol),
            )
            for symbol in top_symbols
        )
        primary, secondary, reason, partial = _apply_budget(
            max_bytes=query.max_bytes,
            freshness=fresh,
            items=items,
            total=total,
        )
        return CodeGuideResponse(
            primary=primary,
            secondary=secondary,
            shown=(1 if primary is not None else 0) + len(secondary),
            total=total,
            partial=partial,
            partial_reason=reason,
            freshness=fresh,
            text=_render_fitting_text(fresh, primary, secondary, query.max_bytes),
        )

    def _rules_for_files(
        self, project: RegisteredProject, file_paths: tuple[str, ...]
    ) -> dict[str, tuple[CodeReuseRule, ...]]:
        assert self._reuse_rules is not None
        grouped: dict[str, list[CodeReuseRule]] = {}
        for rule in self._reuse_rules.list_reuse_rules(project, file_paths=file_paths):
            grouped.setdefault(rule.relative_path, []).append(rule)
        return {path: tuple(rules) for path, rules in grouped.items()}

    def _rules_for_symbol(
        self, rules: Sequence[CodeReuseRule], symbol: QuerySymbol
    ) -> tuple[CodeReuseRule, ...]:
        """Attach the rules anchored to this symbol or its file, bounded."""
        if symbol.kind is SymbolKind.MODULE:
            return tuple(rules)[:MAX_GUIDE_REUSE_RULES]
        selected = tuple(
            rule for rule in rules if rule.qualified_name in ("", symbol.qualified_name)
        )
        return selected[:MAX_GUIDE_REUSE_RULES]


__all__ = ["CodeGuideService", "GuideQuery"]
