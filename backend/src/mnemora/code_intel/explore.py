"""Structured bounded `code.explore` context packaging (S11, D10)."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from typing import Any

from mnemora.code_intel.explore_anchors import (
    build_anchor_call_paths,
    extract_query_names,
    resolve_anchor_symbols,
)
from mnemora.code_intel.extraction import SourceSpan
from mnemora.code_intel.freshness import STALE, FreshnessService
from mnemora.code_intel.kinds import EdgeKind, SymbolKind
from mnemora.code_intel.paths import validate_relative_path
from mnemora.code_intel.queries import (
    IMPACT_ASSUMPTIONS,
    IMPACT_EDGE_KINDS,
    caller_target_suffixes,
    caller_unresolved_views,
    collect_unresolved,
    symbol_view,
    traverse_graph,
)
from mnemora.code_intel.query_ports import (
    ANCHOR_PATH_FOUND,
    ANCHOR_PATH_NO_DEFINITIVE_PATH,
    ANCHOR_PATH_TRUNCATED,
    DEFAULT_MAX_BYTES,
    DEFAULT_MAX_CHARS,
    DEFAULT_MAX_DEPTH,
    DEFAULT_MAX_EDGES,
    DEFAULT_MAX_NODES,
    DEFAULT_MAX_SNIPPET_LINES,
    DEFAULT_MAX_SNIPPETS,
    DEFAULT_UNRESOLVED_LIMIT,
    ECHO_MAX_QUERY_CHARS,
    HARD_MAX_BYTES,
    HARD_MAX_CHARS,
    HARD_MAX_SNIPPET_LINES,
    HARD_MAX_SNIPPETS,
    MAX_EXPLORE_QUERY_CHARS,
    MAX_FOCUS_PATH_CHARS,
    MAX_FOCUS_PATHS,
    MAX_FOCUS_SYMBOL_CHARS,
    MAX_FOCUS_SYMBOLS,
    MIN_MAX_BYTES,
    MIN_MAX_CHARS,
    CodeCallPath,
    CodeEdgeView,
    CodeEvidence,
    CodeExploreContextLimits,
    CodeExploreResponse,
    CodeFreshnessInfo,
    CodeGraphNode,
    CodeImpactSummary,
    CodeQueryReadPort,
    CodeQueryValidationError,
    CodeRelevantSymbol,
    CodeSnippet,
    CodeSymbolView,
    QuerySearchHit,
    QuerySymbol,
    freshness_info,
    validate_traversal_bounds,
    validate_unresolved_limit,
)
from mnemora.code_intel.registration import RegisteredProject
from mnemora.ingestion.sanitization import contains_secret_like

EXPLORE_EDGE_KINDS: tuple[EdgeKind, ...] = (
    EdgeKind.IMPORTS,
    EdgeKind.EXPORTS,
    EdgeKind.CALLS,
    EdgeKind.REFERENCES,
    EdgeKind.EXTENDS,
    EdgeKind.IMPLEMENTS,
)
_SNIPPET_EXCLUDED_KINDS = frozenset({SymbolKind.MODULE, SymbolKind.FILE, SymbolKind.PROJECT})
_RELEVANT_LIMIT = 30
_SEED_LIMIT = 5
_IMPACT_SEED_LIMIT = 3
_CALL_PATH_LIMIT = 60
_DEPENDENCY_LIMIT = 60
_FTS_CANDIDATE_LIMIT = 40
_BUDGET_FLAG_NAMES = (
    "truncated_nodes",
    "truncated_edges",
    "truncated_depth",
    "truncated_snippets",
    "truncated_chars",
    "truncated_call_paths",
    "truncated_anchors",
    "truncated_anchor_call_paths",
    "truncated_unresolved_callers",
    "truncated_relevant_symbols",
    "truncated_relations",
    "truncated_dependencies",
    "truncated_unresolved_refs",
    "truncated_evidence",
    "truncated_impact",
    "truncated_response_budget",
    "truncated_summary",
)
_DROP_BLOCK_ORDER = (
    "evidence",
    "call_paths",
    "dependencies",
    "snippets",
    "impact",
    "unresolved_refs",
    "relations",
    "relevant_symbols",
    "anchors",
    "anchor_call_paths",
    "unresolved_callers",
)
_BLOCK_KEYS: dict[str, tuple[str, ...]] = {
    "evidence": ("evidence",),
    "call_paths": ("call_paths",),
    "dependencies": ("dependencies",),
    "snippets": ("snippets",),
    "impact": (
        "impact_roots",
        "impact_assumptions",
        "impact_direct",
        "impact_transitive",
        "impact_relations",
    ),
    "unresolved_refs": ("unresolved",),
    "relations": ("relations",),
    "relevant_symbols": ("relevant",),
    "anchors": ("anchors",),
    "anchor_call_paths": ("anchor_call_paths",),
    "unresolved_callers": ("unresolved_callers",),
}
_BLOCK_FLAGS: dict[str, str] = {
    "evidence": "truncated_evidence",
    "call_paths": "truncated_call_paths",
    "dependencies": "truncated_dependencies",
    "snippets": "truncated_snippets",
    "impact": "truncated_impact",
    "unresolved_refs": "truncated_unresolved_refs",
    "relations": "truncated_relations",
    "relevant_symbols": "truncated_relevant_symbols",
    "anchors": "truncated_anchors",
    "anchor_call_paths": "truncated_anchor_call_paths",
    "unresolved_callers": "truncated_unresolved_callers",
}


@dataclass(frozen=True, slots=True)
class ExploreQuery:
    """Input for `code.explore`: query text, optional focus and budgets."""

    query: str
    focus_symbols: tuple[str, ...] = ()
    focus_paths: tuple[str, ...] = ()
    max_depth: int = DEFAULT_MAX_DEPTH
    max_nodes: int = DEFAULT_MAX_NODES
    max_edges: int = DEFAULT_MAX_EDGES
    unresolved_limit: int = DEFAULT_UNRESOLVED_LIMIT
    max_snippets: int = DEFAULT_MAX_SNIPPETS
    max_snippet_lines: int = DEFAULT_MAX_SNIPPET_LINES
    max_chars: int = DEFAULT_MAX_CHARS
    max_bytes: int = DEFAULT_MAX_BYTES


@dataclass(frozen=True, slots=True)
class _RelevantEntry:
    symbol: QuerySymbol
    view: CodeSymbolView
    score: float | None
    focus: bool


def ranked_search_hits(
    read_port: CodeQueryReadPort,
    *,
    query: str,
    tenant_id: str,
    project_id: str,
    limit: int = _FTS_CANDIDATE_LIMIT,
) -> tuple[QuerySearchHit, ...]:
    """Rank FTS candidates deterministically; shared by explore and guide (S11, S4)."""
    hits = read_port.search_symbols(query, tenant_id=tenant_id, project_id=project_id, limit=limit)
    return tuple(
        sorted(hits, key=lambda hit: (-hit.score, hit.symbol.qualified_name, hit.symbol.id))
    )


def _validate_query(query: ExploreQuery) -> str:
    if len(query.query) > MAX_EXPLORE_QUERY_CHARS:
        raise CodeQueryValidationError(
            f"query must be at most {MAX_EXPLORE_QUERY_CHARS} characters"
        )
    cleaned = query.query.strip()
    if not cleaned:
        raise CodeQueryValidationError("query must not be blank")
    validate_traversal_bounds(
        max_depth=query.max_depth,
        max_nodes=query.max_nodes,
        max_edges=query.max_edges,
    )
    validate_unresolved_limit(query.unresolved_limit)
    if query.max_snippets < 1 or query.max_snippets > HARD_MAX_SNIPPETS:
        raise CodeQueryValidationError(f"max_snippets must be between 1 and {HARD_MAX_SNIPPETS}")
    if query.max_snippet_lines < 1 or query.max_snippet_lines > HARD_MAX_SNIPPET_LINES:
        raise CodeQueryValidationError(
            f"max_snippet_lines must be between 1 and {HARD_MAX_SNIPPET_LINES}"
        )
    if query.max_chars < MIN_MAX_CHARS or query.max_chars > HARD_MAX_CHARS:
        raise CodeQueryValidationError(
            f"max_chars must be between {MIN_MAX_CHARS} and {HARD_MAX_CHARS}"
        )
    if query.max_bytes < MIN_MAX_BYTES or query.max_bytes > HARD_MAX_BYTES:
        raise CodeQueryValidationError(
            f"max_bytes must be between {MIN_MAX_BYTES} and {HARD_MAX_BYTES}"
        )
    if len(query.focus_symbols) > MAX_FOCUS_SYMBOLS:
        raise CodeQueryValidationError(
            f"focus_symbols must have at most {MAX_FOCUS_SYMBOLS} entries"
        )
    for focus in query.focus_symbols:
        if not focus.strip():
            raise CodeQueryValidationError("focus_symbols entries must not be blank")
        if len(focus) > MAX_FOCUS_SYMBOL_CHARS:
            raise CodeQueryValidationError(
                f"focus_symbols entries must be at most {MAX_FOCUS_SYMBOL_CHARS} characters"
            )
    if len(query.focus_paths) > MAX_FOCUS_PATHS:
        raise CodeQueryValidationError(f"focus_paths must have at most {MAX_FOCUS_PATHS} entries")
    for path in query.focus_paths:
        if len(path) > MAX_FOCUS_PATH_CHARS:
            raise CodeQueryValidationError(
                f"invalid focus path: path must be at most {MAX_FOCUS_PATH_CHARS} characters"
            )
        try:
            validate_relative_path(path)
        except ValueError as exc:
            raise CodeQueryValidationError(f"invalid focus path: {exc}") from exc
    return cleaned


def _relevant(view: CodeSymbolView, *, score: float | None, focus: bool) -> CodeRelevantSymbol:
    return CodeRelevantSymbol(
        id=view.id,
        tenant_id=view.tenant_id,
        project_id=view.project_id,
        kind=view.kind,
        name=view.name,
        qualified_name=view.qualified_name,
        file_path=view.file_path,
        language=view.language,
        start_line=view.start_line,
        start_column=view.start_column,
        end_line=view.end_line,
        end_column=view.end_column,
        signature=view.signature,
        exported=view.exported,
        score=score,
        focus=focus,
    )


def _edge_identity(edge: CodeEdgeView) -> tuple[object, ...]:
    return (
        edge.edge_kind.value,
        edge.source_id,
        edge.target_id,
        edge.ref_start_line,
        edge.ref_start_column,
        edge.ref_end_line,
        edge.ref_end_column,
    )


def _edge_sort_key(edge: CodeEdgeView) -> tuple[object, ...]:
    return (
        edge.edge_kind.value,
        edge.source_qualified_name,
        edge.target_qualified_name,
        edge.source_id,
        edge.target_id,
        edge.ref_start_line,
        edge.ref_start_column,
        edge.ref_end_line,
        edge.ref_end_column,
    )


def _build_call_paths(
    relations: tuple[CodeEdgeView, ...],
    seeds: list[QuerySymbol],
    node_lookup: dict[str, CodeSymbolView],
    *,
    max_depth: int,
) -> tuple[tuple[CodeCallPath, ...], bool]:
    adjacency: dict[str, list[CodeEdgeView]] = {}
    for edge in relations:
        if edge.edge_kind is not EdgeKind.CALLS:
            continue
        adjacency.setdefault(edge.source_id, []).append(edge)
    for items in adjacency.values():
        items.sort(key=_edge_sort_key)
    names = {symbol_id: view.qualified_name for symbol_id, view in node_lookup.items()}
    paths: list[CodeCallPath] = []
    truncated = False

    def walk(
        current_id: str,
        visited: set[str],
        node_ids: tuple[str, ...],
        edges: tuple[CodeEdgeView, ...],
        depth: int,
    ) -> None:
        nonlocal truncated
        if len(paths) >= _CALL_PATH_LIMIT:
            truncated = True
            return
        if depth >= max_depth:
            return
        for edge in adjacency.get(current_id, ()):
            if edge.target_id in visited:
                continue
            next_ids = (*node_ids, edge.target_id)
            next_edges = (*edges, edge)
            next_visited = {*visited, edge.target_id}
            paths.append(
                CodeCallPath(
                    nodes=tuple(names.get(item, item) for item in next_ids),
                    symbol_ids=next_ids,
                    edges=next_edges,
                )
            )
            if len(paths) >= _CALL_PATH_LIMIT:
                truncated = True
                return
            walk(edge.target_id, next_visited, next_ids, next_edges, depth + 1)

    for seed in seeds:
        if len(paths) >= _CALL_PATH_LIMIT:
            truncated = True
            break
        walk(seed.id, {seed.id}, (seed.id,), (), 0)
    return tuple(paths), truncated


def _json_len(value: Any) -> int:
    return len(json.dumps(value, default=str, separators=(",", ":")).encode("utf-8"))


def _explore_payload(response: CodeExploreResponse) -> dict[str, Any]:
    """Serialize shape matching the additive fields omitted when absent."""
    payload: dict[str, Any] = asdict(response)
    if not payload["anchors"]:
        payload.pop("anchors", None)
    if payload["anchor_path_status"] is None:
        payload.pop("anchor_path_status", None)
    if payload["anchor_call_paths"] is None:
        payload.pop("anchor_call_paths", None)
    if not payload["unresolved_callers"]:
        payload.pop("unresolved_callers", None)
    return payload


def _object_json_size(parts: Sequence[tuple[str, int]]) -> int:
    return 2 + sum(_json_len(key) + 1 + size for key, size in parts) + max(0, len(parts) - 1)


def _build_evidence(relations: Sequence[CodeEdgeView]) -> tuple[CodeEvidence, ...]:
    evidence_by_key: dict[tuple[object, ...], CodeEvidence] = {}
    for edge in relations:
        key = (
            edge.edge_kind.value,
            edge.source_id,
            edge.target_id,
            edge.confidence.value,
            edge.strategy.value,
            edge.evidence_source,
            edge.source_file_path,
            edge.ref_start_line,
            edge.ref_end_line,
            edge.ref_start_column,
            edge.ref_end_column,
        )
        evidence_by_key.setdefault(
            key,
            CodeEvidence(
                relation_kind=edge.edge_kind,
                source=edge.source_qualified_name,
                target=edge.target_qualified_name,
                confidence=edge.confidence,
                strategy=edge.strategy,
                evidence_source=edge.evidence_source,
                file_path=edge.source_file_path,
                ref_start_line=edge.ref_start_line,
                ref_end_line=edge.ref_end_line,
            ),
        )
    return tuple(
        sorted(
            evidence_by_key.values(),
            key=lambda item: (
                item.relation_kind.value,
                item.source,
                item.target,
                item.confidence.value,
                item.strategy.value,
                item.evidence_source,
                item.file_path,
                item.ref_start_line,
                item.ref_end_line,
            ),
        )
    )


def _summary_text(
    cleaned_query: str,
    *,
    relevant_count: int,
    relation_count: int,
    call_path_count: int,
    snippet_count: int,
    fresh: CodeFreshnessInfo,
) -> str:
    freshness_note = (
        f"index freshness is {fresh.status.value}"
        if fresh.is_current
        else f"index freshness is {fresh.status.value}; results may be out of date"
    )
    return (
        f"Found {relevant_count} relevant symbol(s) for query "
        f"'{cleaned_query[:120]}'; {relation_count} relation(s), "
        f"{call_path_count} call path(s), {snippet_count} snippet(s); "
        f"{freshness_note}"
    )


def _apply_response_budget(
    response: CodeExploreResponse,
    *,
    cleaned_query: str,
    max_bytes: int,
    query_truncated: bool,
) -> CodeExploreResponse:
    content: dict[str, list[Any]] = {
        "relevant": list(response.relevant_symbols),
        "relations": list(response.relations),
        "call_paths": list(response.call_paths),
        "anchors": list(response.anchors),
        "anchor_call_paths": list(response.anchor_call_paths or ()),
        "unresolved_callers": list(response.unresolved_callers),
        "dependencies": list(response.dependencies),
        "snippets": list(response.snippets),
        "impact_roots": list(response.impact.roots),
        "impact_direct": list(response.impact.direct),
        "impact_transitive": list(response.impact.transitive),
        "impact_relations": list(response.impact.relations),
        "impact_assumptions": list(response.impact.assumptions),
        "unresolved": list(response.unresolved_refs),
        "evidence": list(response.evidence),
    }
    initial_unresolved_count = len(content["unresolved"])
    limits_template = response.context_limits
    impact_template = response.impact
    fresh_current = response.freshness
    anchor_status = response.anchor_path_status
    flags = {name: bool(getattr(limits_template, name)) for name in _BUDGET_FLAG_NAMES}
    budget_changed = False
    summary_cap: int | None = None
    size_cache: dict[int, tuple[Any, int]] = {}

    def block_empty(name: str, values: Mapping[str, list[Any]]) -> bool:
        if name == "relevant_symbols":
            return not values["relevant"]
        if name == "relations":
            return not values["relations"]
        if name == "call_paths":
            return not values["call_paths"]
        if name == "anchors":
            return not values["anchors"]
        if name == "anchor_call_paths":
            return not values["anchor_call_paths"]
        if name == "unresolved_callers":
            return not values["unresolved_callers"]
        if name == "dependencies":
            return not values["dependencies"]
        if name == "snippets":
            return not values["snippets"]
        if name == "impact":
            return not any(values[key] for key in _BLOCK_KEYS["impact"])
        if name == "unresolved_refs":
            return not values["unresolved"]
        return not values["evidence"]

    initial_nonempty = {name: not block_empty(name, content) for name in _DROP_BLOCK_ORDER}
    initial_anchors_nonempty = initial_nonempty["anchors"]
    initial_anchor_paths_nonempty = initial_nonempty["anchor_call_paths"]

    def anchor_fields(
        values: Mapping[str, list[Any]],
    ) -> tuple[str | None, tuple[CodeCallPath, ...] | None]:
        if anchor_status is None:
            return None, None
        anchors_present = bool(values["anchors"])
        paths_present = bool(values["anchor_call_paths"])
        anchors_dropped = initial_anchors_nonempty and not anchors_present
        paths_dropped = initial_anchor_paths_nonempty and not paths_present
        if anchors_dropped:
            return (
                ANCHOR_PATH_TRUNCATED,
                tuple(values["anchor_call_paths"]) if paths_present else None,
            )
        if paths_dropped or (anchor_status == ANCHOR_PATH_FOUND and not paths_present):
            return ANCHOR_PATH_TRUNCATED, None
        return anchor_status, tuple(values["anchor_call_paths"])

    def item_size(item: Any) -> int:
        key = id(item)
        cached = size_cache.get(key)
        if cached is not None and cached[0] is item:
            return cached[1]
        size = _json_len(asdict(item))
        size_cache[key] = (item, size)
        return size

    def list_size(items: Sequence[object]) -> int:
        if not items:
            return 2
        return 2 + sum(item_size(item) for item in items) + len(items) - 1

    def refresh_evidence() -> None:
        content["evidence"] = list(
            _build_evidence((*content["relations"], *content["impact_relations"]))
        )

    def impact_now(values: Mapping[str, list[Any]]) -> CodeImpactSummary:
        return replace(
            impact_template,
            roots=tuple(values["impact_roots"]),
            direct=tuple(values["impact_direct"]),
            transitive=tuple(values["impact_transitive"]),
            relations=tuple(values["impact_relations"]),
            assumptions=tuple(values["impact_assumptions"]),
            truncated=impact_template.truncated or flags["truncated_impact"],
        )

    def impact_size(values: Mapping[str, list[Any]]) -> int:
        impact = impact_now(values)
        parts: list[tuple[str, int]] = [
            ("roots", _json_len(list(impact.roots))),
            ("direct", list_size(values["impact_direct"])),
            ("transitive", list_size(values["impact_transitive"])),
            ("relations", list_size(values["impact_relations"])),
            ("assumptions", _json_len(list(impact.assumptions))),
            ("truncated", _json_len(impact.truncated)),
            ("truncated_nodes", _json_len(impact.truncated_nodes)),
            ("truncated_edges", _json_len(impact.truncated_edges)),
            ("truncated_depth", _json_len(impact.truncated_depth)),
        ]
        return _object_json_size(parts)

    def build_limits(
        values: Mapping[str, list[Any]], response_bytes: int
    ) -> CodeExploreContextLimits:
        snippets: list[CodeSnippet] = values["snippets"]
        returned_chars = sum(len(snippet.text) for snippet in snippets)
        unresolved_returned = len(values["unresolved"])
        unresolved_budget_shrunk = unresolved_returned < initial_unresolved_count
        unresolved_effective_limit = (
            unresolved_returned if unresolved_budget_shrunk else limits_template.unresolved_limit
        )
        unresolved_truncated = (
            limits_template.unresolved_total > unresolved_effective_limit
            or flags["truncated_unresolved_refs"]
        )
        dropped_blocks = tuple(
            name
            for name in _DROP_BLOCK_ORDER
            if initial_nonempty[name] and block_empty(name, values)
        )
        truncated = any(flags.values()) or query_truncated or unresolved_truncated
        return replace(
            limits_template,
            max_bytes=max_bytes,
            response_bytes=response_bytes,
            returned_edges=len(values["relations"]),
            returned_snippets=len(snippets),
            returned_chars=returned_chars,
            redacted_snippets=sum(1 for snippet in snippets if snippet.redacted),
            stale_snippets=sum(1 for snippet in snippets if snippet.stale),
            truncated=truncated,
            query_truncated=query_truncated,
            unresolved_effective_limit=unresolved_effective_limit,
            unresolved_budget_shrunk=unresolved_budget_shrunk,
            unresolved_truncated=unresolved_truncated,
            dropped_blocks=dropped_blocks,
            **flags,
        )

    def summary_now(values: Mapping[str, list[Any]]) -> str:
        text = _summary_text(
            cleaned_query,
            relevant_count=len(values["relevant"]),
            relation_count=len(values["relations"]),
            call_path_count=len(values["call_paths"]),
            snippet_count=len(values["snippets"]),
            fresh=fresh_current,
        )
        if summary_cap is not None and len(text) > summary_cap:
            return text[:summary_cap]
        return text

    def size_now(overrides: dict[str, list[Any]] | None = None) -> int:
        values = content if overrides is None else {**content, **overrides}
        summary = summary_now(values)
        limits_zero = build_limits(values, 0)
        parts: list[tuple[str, int]] = [
            ("query", _json_len(response.query)),
            ("summary", _json_len(summary)),
            ("relevant_symbols", list_size(values["relevant"])),
            ("relations", list_size(values["relations"])),
            ("call_paths", list_size(values["call_paths"])),
            ("dependencies", list_size(values["dependencies"])),
            ("snippets", list_size(values["snippets"])),
            ("impact", impact_size(values)),
            ("unresolved_refs", list_size(values["unresolved"])),
            ("evidence", list_size(values["evidence"])),
            ("freshness", _json_len(asdict(fresh_current))),
            ("context_limits", _json_len(asdict(limits_zero))),
        ]
        selected_status, selected_paths = anchor_fields(values)
        if values["anchors"]:
            parts.append(("anchors", list_size(values["anchors"])))
        if selected_status is not None:
            parts.append(("anchor_path_status", _json_len(selected_status)))
        if selected_paths is not None:
            parts.append(("anchor_call_paths", list_size(selected_paths)))
        if values["unresolved_callers"]:
            parts.append(("unresolved_callers", list_size(values["unresolved_callers"])))
        base = _object_json_size(parts)
        size = base
        while True:
            adjusted = base + len(str(size)) - 1
            if adjusted == size:
                return size
            size = adjusted

    def mark_budget_changed() -> None:
        nonlocal budget_changed
        budget_changed = True
        flags["truncated_response_budget"] = True

    def shrink_category(key: str, flag_name: str, *, refresh: bool = False) -> None:
        if size_now() <= max_bytes:
            return
        items: list[Any] = content[key]
        if not items:
            return
        flags[flag_name] = True
        mark_budget_changed()
        if size_now({key: []}) > max_bytes:
            content[key] = []
            if refresh:
                refresh_evidence()
            return
        low, high = 0, len(items)
        while low < high:
            middle = (low + high + 1) // 2
            if size_now({key: items[:middle]}) <= max_bytes:
                low = middle
            else:
                high = middle - 1
        content[key] = items[:low]
        if refresh:
            refresh_evidence()

    def trim_snippets() -> None:
        if size_now() <= max_bytes or not content["snippets"]:
            return
        flags["truncated_snippets"] = True
        flags["truncated_chars"] = True
        mark_budget_changed()
        while content["snippets"] and size_now() > max_bytes:
            snippets: list[CodeSnippet] = content["snippets"]
            last = snippets[-1]
            if last.text:
                empty_last = replace(last, text="", truncated=True)
                if size_now({"snippets": [*snippets[:-1], empty_last]}) <= max_bytes:
                    low, high = 0, len(last.text)
                    while low < high:
                        middle = (low + high + 1) // 2
                        candidate = replace(last, text=last.text[:middle], truncated=True)
                        if size_now({"snippets": [*snippets[:-1], candidate]}) <= max_bytes:
                            low = middle
                        else:
                            high = middle - 1
                    if low <= 0:
                        content["snippets"] = snippets[:-1]
                    else:
                        content["snippets"] = [
                            *snippets[:-1],
                            replace(last, text=last.text[:low], truncated=True),
                        ]
                    break
            content["snippets"] = snippets[:-1]

    refresh_evidence()
    shrink_category("relevant", "truncated_relevant_symbols")
    shrink_category("anchors", "truncated_anchors")
    shrink_category("call_paths", "truncated_call_paths")
    shrink_category("anchor_call_paths", "truncated_anchor_call_paths")
    shrink_category("dependencies", "truncated_dependencies")
    shrink_category("relations", "truncated_relations", refresh=True)
    shrink_category("impact_transitive", "truncated_impact")
    shrink_category("impact_direct", "truncated_impact")
    shrink_category("impact_relations", "truncated_impact", refresh=True)
    shrink_category("unresolved_callers", "truncated_unresolved_callers")
    shrink_category("unresolved", "truncated_unresolved_refs")
    shrink_category("evidence", "truncated_evidence")

    if size_now() > max_bytes:
        flags["truncated_summary"] = True
        mark_budget_changed()
        full_summary = _summary_text(
            cleaned_query,
            relevant_count=len(content["relevant"]),
            relation_count=len(content["relations"]),
            call_path_count=len(content["call_paths"]),
            snippet_count=len(content["snippets"]),
            fresh=fresh_current,
        )
        low, high = 1, len(full_summary)
        best = 0
        while low <= high:
            middle = (low + high) // 2
            summary_cap = middle
            if size_now() <= max_bytes:
                best = middle
                low = middle + 1
            else:
                high = middle - 1
        summary_cap = best if best > 0 else 1

    shrink_category("impact_assumptions", "truncated_impact")
    shrink_category("impact_roots", "truncated_impact")

    trim_snippets()

    for block in _DROP_BLOCK_ORDER:
        if size_now() <= max_bytes:
            break
        keys = _BLOCK_KEYS[block]
        if not any(content[key] for key in keys):
            continue
        flags[_BLOCK_FLAGS[block]] = True
        if block == "snippets":
            flags["truncated_chars"] = True
        mark_budget_changed()
        for key in keys:
            content[key] = []
        if block in ("relations", "impact"):
            refresh_evidence()

    if size_now() > max_bytes:
        flags["truncated_summary"] = True
        mark_budget_changed()
        summary_cap = 0
    if size_now() > max_bytes:
        fresh_current = replace(fresh_current, sample_paths=(), reasons=())
    if size_now() > max_bytes and fresh_current.last_run is not None:
        fresh_current = replace(
            fresh_current,
            last_run=replace(fresh_current.last_run, error_summary=None),
        )
    if size_now() > max_bytes and fresh_current.last_run is not None:
        fresh_current = replace(fresh_current, last_run=None)

    final_size = size_now()
    limits = build_limits(content, final_size)
    final_status, final_paths = anchor_fields(content)
    final = CodeExploreResponse(
        query=response.query,
        summary=summary_now(content),
        relevant_symbols=tuple(content["relevant"]),
        relations=tuple(content["relations"]),
        call_paths=tuple(content["call_paths"]),
        dependencies=tuple(content["dependencies"]),
        snippets=tuple(content["snippets"]),
        impact=impact_now(content),
        unresolved_refs=tuple(content["unresolved"]),
        evidence=tuple(content["evidence"]),
        freshness=fresh_current,
        context_limits=limits,
        anchors=tuple(content["anchors"]),
        anchor_path_status=final_status,
        anchor_call_paths=final_paths,
        unresolved_callers=tuple(content["unresolved_callers"]),
    )
    actual_size = _json_len(_explore_payload(final))
    if actual_size != limits.response_bytes:
        response_bytes = actual_size
        for _ in range(2):
            updated = replace(final, context_limits=replace(limits, response_bytes=response_bytes))
            recalculated = _json_len(_explore_payload(updated))
            if recalculated == response_bytes:
                return updated
            response_bytes = recalculated
        return replace(final, context_limits=replace(limits, response_bytes=response_bytes))
    return final


class CodeExploreService:
    """Pure `code.explore` service: FTS -> rank -> bounded graph -> snippets."""

    def __init__(self, *, read_port: CodeQueryReadPort, freshness: FreshnessService) -> None:
        self._read_port = read_port
        self._freshness = freshness

    def explore(self, project: RegisteredProject, query: ExploreQuery) -> CodeExploreResponse:
        """Build a bounded structured context package for a natural-language or id query."""
        cleaned = _validate_query(query)
        query_truncated = len(cleaned) > ECHO_MAX_QUERY_CHARS
        echoed_query = cleaned[:ECHO_MAX_QUERY_CHARS]
        report = self._freshness.check(project)
        fresh = freshness_info(report)

        relevant_cap = max(1, min(_RELEVANT_LIMIT, query.max_nodes))
        entries: list[_RelevantEntry] = []
        seen_ids: set[str] = set()
        truncated_relevant_symbols = False

        def add_entry(symbol: QuerySymbol, *, score: float | None, focus: bool) -> bool:
            nonlocal truncated_relevant_symbols
            if symbol.id in seen_ids:
                return False
            if len(entries) >= relevant_cap:
                truncated_relevant_symbols = True
                return False
            seen_ids.add(symbol.id)
            entries.append(
                _RelevantEntry(
                    symbol=symbol,
                    view=symbol_view(symbol),
                    score=score,
                    focus=focus,
                )
            )
            return True

        for focus in query.focus_symbols:
            cleaned_focus = focus.strip()
            if not cleaned_focus:
                continue
            direct = self._read_port.get_symbol(
                cleaned_focus,
                tenant_id=project.tenant_id,
                project_id=project.project_id,
            )
            if direct is not None:
                add_entry(direct, score=None, focus=True)
                continue
            matches = self._read_port.find_symbols_by_qualified_name(
                cleaned_focus,
                tenant_id=project.tenant_id,
                project_id=project.project_id,
            )
            if not matches:
                matches = self._read_port.find_symbols_by_name(
                    cleaned_focus,
                    tenant_id=project.tenant_id,
                    project_id=project.project_id,
                    limit=5,
                )
            for symbol in matches:
                add_entry(symbol, score=None, focus=True)

        if query.focus_paths:
            for path in query.focus_paths:
                symbols = self._read_port.list_symbols_by_path_prefix(
                    path,
                    tenant_id=project.tenant_id,
                    project_id=project.project_id,
                    limit=min(query.max_nodes, _RELEVANT_LIMIT),
                )
                for symbol in symbols:
                    add_entry(symbol, score=None, focus=True)

        anchor_resolution = resolve_anchor_symbols(
            self._read_port,
            tenant_id=project.tenant_id,
            project_id=project.project_id,
            names=extract_query_names(cleaned),
        )
        anchored_symbols = anchor_resolution.symbols
        for symbol in anchored_symbols:
            add_entry(symbol, score=None, focus=False)

        for hit in ranked_search_hits(
            self._read_port,
            query=cleaned,
            tenant_id=project.tenant_id,
            project_id=project.project_id,
        ):
            add_entry(hit.symbol, score=hit.score, focus=False)

        seed_symbols: list[QuerySymbol] = []
        seed_seen: set[str] = set()
        for symbol in anchored_symbols:
            if symbol.id in seed_seen:
                continue
            seed_seen.add(symbol.id)
            seed_symbols.append(symbol)
        seed_cap = max(_SEED_LIMIT, len(seed_symbols))
        for entry in entries:
            if len(seed_symbols) >= seed_cap:
                break
            if entry.symbol.id in seed_seen:
                continue
            seed_seen.add(entry.symbol.id)
            seed_symbols.append(entry.symbol)
        for seed in list(seed_symbols):
            module = self._read_port.get_module_for_file(
                seed.file_path,
                tenant_id=project.tenant_id,
                project_id=project.project_id,
            )
            if module is not None and all(item.id != module.id for item in seed_symbols):
                seed_symbols.append(module)

        graph = traverse_graph(
            self._read_port,
            project,
            seed_symbols,
            direction="both",
            edge_kinds=EXPLORE_EDGE_KINDS,
            max_depth=query.max_depth,
            max_nodes=query.max_nodes,
            max_edges=query.max_edges,
        )
        node_lookup = {node.symbol.id: node.symbol for node in graph.nodes}
        call_paths, call_paths_truncated = _build_call_paths(
            graph.relations,
            seed_symbols,
            node_lookup,
            max_depth=query.max_depth,
        )
        anchor_call_paths, anchor_call_paths_truncated = build_anchor_call_paths(
            anchored_symbols,
            graph.relations,
            node_lookup,
            max_depth=query.max_depth,
        )
        dependencies_all = tuple(
            edge
            for edge in graph.relations
            if edge.edge_kind in (EdgeKind.IMPORTS, EdgeKind.EXPORTS)
            and edge.source_kind is SymbolKind.MODULE
            and edge.target_kind is SymbolKind.MODULE
        )
        truncated_dependencies = len(dependencies_all) > _DEPENDENCY_LIMIT
        dependencies = dependencies_all[:_DEPENDENCY_LIMIT]

        impact_seeds = [entry.symbol for entry in entries[:_IMPACT_SEED_LIMIT]]
        impact_outcome = traverse_graph(
            self._read_port,
            project,
            impact_seeds,
            direction="incoming",
            edge_kinds=IMPACT_EDGE_KINDS,
            max_depth=query.max_depth,
            max_nodes=query.max_nodes,
            max_edges=query.max_edges,
        )

        node_ids = sorted(
            {node.symbol.id for node in graph.nodes}
            | {node.symbol.id for node in impact_outcome.nodes}
        )
        target_names = tuple(
            sorted({symbol.name for symbol in seed_symbols if symbol.kind is not SymbolKind.MODULE})
        )
        anchor_suffixes = tuple(
            sorted(
                {suffix for symbol in anchored_symbols for suffix in caller_target_suffixes(symbol)}
            )
        )
        unresolved_outcome = collect_unresolved(
            self._read_port,
            project,
            node_ids=node_ids,
            target_names=target_names,
            target_suffixes=anchor_suffixes,
            limit=query.unresolved_limit,
        )
        unresolved_all = unresolved_outcome.references
        unresolved = unresolved_all
        unresolved_callers = (
            caller_unresolved_views(unresolved_outcome, anchor_suffixes) if anchored_symbols else ()
        )
        truncated_unresolved_refs = unresolved_outcome.truncated
        impact_dynamic = sum(
            1 for item in unresolved_all if item.confidence.value == "UNSUPPORTED_DYNAMIC"
        )
        impact_assumptions = list(IMPACT_ASSUMPTIONS)
        if impact_dynamic:
            impact_assumptions.append(
                f"dynamic dispatch unresolved: {impact_dynamic} unsupported dynamic "
                "reference(s) were not followed"
            )
        impact_direct = tuple(node for node in impact_outcome.nodes if node.depth == 1)
        impact_transitive = tuple(node for node in impact_outcome.nodes if node.depth >= 2)
        impact_summary = CodeImpactSummary(
            roots=tuple(symbol.qualified_name for symbol in impact_seeds),
            direct=impact_direct,
            transitive=impact_transitive,
            relations=impact_outcome.relations,
            assumptions=tuple(impact_assumptions),
            truncated=impact_outcome.truncated,
            truncated_nodes=impact_outcome.truncated_nodes,
            truncated_edges=impact_outcome.truncated_edges,
            truncated_depth=impact_outcome.truncated_depth,
        )

        snippets, snippet_stats = self._build_snippets(project, query, entries, graph.nodes)

        evidence = _build_evidence((*graph.relations, *impact_outcome.relations))

        relevant_symbols = tuple(
            _relevant(entry.view, score=entry.score, focus=entry.focus) for entry in entries
        )
        summary = _summary_text(
            echoed_query,
            relevant_count=len(relevant_symbols),
            relation_count=len(graph.relations),
            call_path_count=len(call_paths),
            snippet_count=len(snippets),
            fresh=fresh,
        )
        truncated_nodes = graph.truncated_nodes or impact_outcome.truncated_nodes
        truncated_edges = graph.truncated_edges or impact_outcome.truncated_edges
        truncated_depth = graph.truncated_depth or impact_outcome.truncated_depth
        truncated_snippets = bool(snippet_stats["truncated_snippets"])
        truncated_chars = bool(snippet_stats["truncated_chars"])
        context_limits = CodeExploreContextLimits(
            max_depth=query.max_depth,
            max_nodes=query.max_nodes,
            max_edges=query.max_edges,
            max_snippets=query.max_snippets,
            max_snippet_lines=query.max_snippet_lines,
            max_chars=query.max_chars,
            max_bytes=query.max_bytes,
            returned_nodes=len(graph.nodes),
            returned_edges=len(graph.relations),
            returned_snippets=len(snippets),
            returned_chars=int(snippet_stats["returned_chars"]),
            response_bytes=0,
            redacted_snippets=int(snippet_stats["redacted_snippets"]),
            stale_snippets=int(snippet_stats["stale_snippets"]),
            truncated=any(
                (
                    truncated_nodes,
                    truncated_edges,
                    truncated_depth,
                    truncated_snippets,
                    truncated_chars,
                    call_paths_truncated,
                    anchor_resolution.truncated,
                    anchor_call_paths_truncated,
                    truncated_relevant_symbols,
                    truncated_dependencies,
                    truncated_unresolved_refs,
                )
            ),
            truncated_nodes=truncated_nodes,
            truncated_edges=truncated_edges,
            truncated_depth=truncated_depth,
            truncated_snippets=truncated_snippets,
            truncated_chars=truncated_chars,
            truncated_call_paths=call_paths_truncated,
            truncated_anchors=anchor_resolution.truncated,
            truncated_anchor_call_paths=anchor_call_paths_truncated,
            truncated_unresolved_callers=False,
            truncated_relevant_symbols=truncated_relevant_symbols,
            truncated_relations=False,
            truncated_dependencies=truncated_dependencies,
            truncated_unresolved_refs=truncated_unresolved_refs,
            truncated_evidence=False,
            truncated_impact=False,
            truncated_response_budget=False,
            truncated_summary=False,
            query_truncated=query_truncated,
            unresolved_limit=query.unresolved_limit,
            unresolved_effective_limit=query.unresolved_limit,
            unresolved_budget_shrunk=False,
            unresolved_total=unresolved_outcome.total,
            unresolved_truncated=unresolved_outcome.truncated,
            dropped_blocks=(),
        )
        response = CodeExploreResponse(
            query=echoed_query,
            summary=summary,
            relevant_symbols=relevant_symbols,
            relations=graph.relations,
            call_paths=call_paths,
            dependencies=dependencies,
            snippets=snippets,
            impact=impact_summary,
            unresolved_refs=unresolved,
            evidence=evidence,
            freshness=fresh,
            context_limits=context_limits,
            anchors=tuple(symbol_view(symbol) for symbol in anchored_symbols),
            anchor_path_status=(
                None
                if not anchored_symbols
                else (ANCHOR_PATH_FOUND if anchor_call_paths else ANCHOR_PATH_NO_DEFINITIVE_PATH)
            ),
            anchor_call_paths=anchor_call_paths if anchored_symbols else None,
            unresolved_callers=unresolved_callers,
        )
        return _apply_response_budget(
            response,
            cleaned_query=echoed_query,
            max_bytes=query.max_bytes,
            query_truncated=query_truncated,
        )

    def _build_snippets(
        self,
        project: RegisteredProject,
        query: ExploreQuery,
        entries: list[_RelevantEntry],
        nodes: tuple[CodeGraphNode, ...],
    ) -> tuple[tuple[CodeSnippet, ...], dict[str, int | bool]]:
        candidates: list[CodeSymbolView] = [entry.view for entry in entries]
        ranked_nodes = sorted(
            nodes,
            key=lambda node: (node.depth, node.symbol.qualified_name, node.symbol.id),
        )
        candidates.extend(node.symbol for node in ranked_nodes)
        seen_symbol_ids: set[str] = set()
        seen_spans: set[tuple[str, int, int]] = set()
        snippets: list[CodeSnippet] = []
        returned_chars = 0
        redacted_snippets = 0
        stale_snippets = 0
        truncated_snippets = False
        truncated_chars = False
        for candidate in candidates:
            if candidate.kind in _SNIPPET_EXCLUDED_KINDS:
                continue
            if candidate.id in seen_symbol_ids:
                continue
            span_key = (candidate.file_path, candidate.start_line, candidate.end_line)
            if span_key in seen_spans:
                continue
            if len(snippets) >= query.max_snippets:
                truncated_snippets = True
                break
            if returned_chars >= query.max_chars:
                truncated_chars = True
                break
            seen_symbol_ids.add(candidate.id)
            seen_spans.add(span_key)
            start_line = max(1, candidate.start_line)
            end_line = min(candidate.end_line, start_line + query.max_snippet_lines - 1)
            if end_line < start_line:
                end_line = start_line
            line_truncated = candidate.end_line > end_line
            end_column = 2 if end_line == start_line else 1
            span = SourceSpan(
                start_line=start_line,
                start_column=1,
                end_line=end_line,
                end_column=end_column,
            )
            text = self._freshness.verify_span_text(project, candidate.file_path, span)
            stale = text == STALE
            redacted = not stale and contains_secret_like(text)
            truncated = line_truncated
            if stale:
                snippet_text = STALE
            elif redacted:
                snippet_text = "[REDACTED]"
            else:
                snippet_text = text
            remaining = query.max_chars - returned_chars
            if stale or redacted:
                if len(snippet_text) > remaining:
                    truncated_chars = True
                    truncated_snippets = True
                    break
            elif len(snippet_text) > remaining:
                snippet_text = snippet_text[:remaining]
                truncated = True
                truncated_chars = True
            if stale:
                stale_snippets += 1
            if redacted:
                redacted_snippets += 1
            if line_truncated:
                truncated_snippets = True
            snippets.append(
                CodeSnippet(
                    symbol_id=candidate.id,
                    qualified_name=candidate.qualified_name,
                    path=candidate.file_path,
                    start_line=start_line,
                    end_line=end_line,
                    text=snippet_text,
                    stale=stale,
                    redacted=redacted,
                    truncated=truncated,
                )
            )
            returned_chars += len(snippet_text)
        return tuple(snippets), {
            "returned_chars": returned_chars,
            "redacted_snippets": redacted_snippets,
            "stale_snippets": stale_snippets,
            "truncated_snippets": truncated_snippets,
            "truncated_chars": truncated_chars,
        }
