"""Pure bounded code queries over the code graph (S10, S11, D10)."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Literal

from mnemora.code_intel.cochange import CoChangeEvidence, CoChangeService
from mnemora.code_intel.duplicate_helpers import duplicate_helpers_for
from mnemora.code_intel.freshness import FreshnessService
from mnemora.code_intel.kinds import (
    IMPLEMENTED_EDGE_KINDS,
    EdgeKind,
    Language,
    SymbolKind,
)
from mnemora.code_intel.paths import validate_relative_path
from mnemora.code_intel.query_ports import (
    DEFAULT_MAX_DEPTH,
    DEFAULT_MAX_EDGES,
    DEFAULT_MAX_NODES,
    DEFAULT_UNRESOLVED_LIMIT,
    CodeEdgeView,
    CodeFreshnessInfo,
    CodeGraphBounds,
    CodeGraphNode,
    CodeGraphResponse,
    CodeImpactResponse,
    CodeQueryReadPort,
    CodeQueryValidationError,
    CodeSearchHit,
    CodeSearchResponse,
    CodeSymbolResponse,
    CodeSymbolView,
    CodeUnresolvedView,
    QueryEdge,
    QuerySymbol,
    QueryUnresolvedRef,
    freshness_info,
    validate_traversal_bounds,
    validate_unresolved_limit,
)
from mnemora.code_intel.registration import RegisteredProject
from mnemora.code_intel.related_tests import related_tests_for
from mnemora.code_intel.search_ranking import MAX_SEARCH_QUERY_CHARS
from mnemora.ingestion.sanitization import contains_secret_like

Direction = Literal["outgoing", "incoming", "both"]

DIRECTIONS = ("outgoing", "incoming", "both")

GRAPH_ASSUMPTIONS: tuple[str, ...] = (
    "relations include only definitive RESOLVED_EXACT and RESOLVED_STATIC edges",
    "ambiguous, unresolved and unsupported dynamic references are listed separately "
    "and never traversed as edges",
)

IMPACT_ASSUMPTIONS: tuple[str, ...] = (
    "impact is computed from definitive CALLS and REFERENCES edges only",
    "dynamic dispatch unresolved: AMBIGUOUS, UNRESOLVED and UNSUPPORTED_DYNAMIC references "
    "are listed separately and never counted as callers or dependents",
)

NEIGHBORHOOD_EDGE_KINDS: tuple[EdgeKind, ...] = tuple(
    sorted(IMPLEMENTED_EDGE_KINDS, key=lambda item: item.value)
)
CALL_EDGE_KINDS: tuple[EdgeKind, ...] = (EdgeKind.CALLS,)
DEPENDENCY_EDGE_KINDS: tuple[EdgeKind, ...] = (EdgeKind.IMPORTS, EdgeKind.EXPORTS)
INHERITANCE_EDGE_KINDS: tuple[EdgeKind, ...] = (EdgeKind.EXTENDS,)
IMPLEMENTATION_EDGE_KINDS: tuple[EdgeKind, ...] = (EdgeKind.IMPLEMENTS,)
IMPACT_EDGE_KINDS: tuple[EdgeKind, ...] = (EdgeKind.CALLS, EdgeKind.REFERENCES)

EdgeIdentity = tuple[str, str, str, int, int, int, int]


@dataclass(frozen=True, slots=True)
class TraversalOutcome:
    """Internal result of one bounded multi-source graph traversal."""

    nodes: tuple[CodeGraphNode, ...]
    relations: tuple[CodeEdgeView, ...]
    truncated_nodes: bool
    truncated_edges: bool
    truncated_depth: bool
    reached_depth: int

    @property
    def truncated(self) -> bool:
        return self.truncated_nodes or self.truncated_edges or self.truncated_depth


@dataclass(frozen=True, slots=True)
class UnresolvedOutcome:
    """Bounded unresolved-reference collection plus its total match count."""

    references: tuple[CodeUnresolvedView, ...]
    total: int
    truncated: bool


def _sanitize_text(value: str | None) -> str | None:
    if value is None:
        return None
    if contains_secret_like(value):
        return "[REDACTED]"
    return value


def symbol_view(symbol: QuerySymbol) -> CodeSymbolView:
    """Convert a raw symbol to its public view, redacting secret-like signatures."""
    return CodeSymbolView(
        id=symbol.id,
        tenant_id=symbol.tenant_id,
        project_id=symbol.project_id,
        kind=symbol.kind,
        name=symbol.name,
        qualified_name=symbol.qualified_name,
        file_path=symbol.file_path,
        language=symbol.language,
        start_line=symbol.start_line,
        start_column=symbol.start_column,
        end_line=symbol.end_line,
        end_column=symbol.end_column,
        signature=_sanitize_text(symbol.signature),
        exported=symbol.exported,
    )


def _search_hit(view: CodeSymbolView, score: float) -> CodeSearchHit:
    return CodeSearchHit(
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
    )


def _edge_identity(edge: QueryEdge) -> EdgeIdentity:
    return (
        edge.source_id,
        edge.target_id,
        edge.edge_kind.value,
        edge.ref_start_line,
        edge.ref_start_column,
        edge.ref_end_line,
        edge.ref_end_column,
    )


def _edge_sort_key(edge: QueryEdge | CodeEdgeView) -> tuple[object, ...]:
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


def _to_edge_view(edge: QueryEdge, depth: int) -> CodeEdgeView:
    return CodeEdgeView(
        edge_kind=edge.edge_kind,
        source_id=edge.source_id,
        source_qualified_name=edge.source_qualified_name,
        source_file_path=edge.source_file_path,
        source_kind=edge.source_kind,
        target_id=edge.target_id,
        target_qualified_name=edge.target_qualified_name,
        target_file_path=edge.target_file_path,
        target_kind=edge.target_kind,
        confidence=edge.confidence,
        strategy=edge.strategy,
        evidence_source=edge.evidence_source,
        ref_start_line=edge.ref_start_line,
        ref_start_column=edge.ref_start_column,
        ref_end_line=edge.ref_end_line,
        ref_end_column=edge.ref_end_column,
        depth=depth,
    )


def _unresolved_view(reference: QueryUnresolvedRef) -> CodeUnresolvedView:
    return CodeUnresolvedView(
        source_id=reference.source_id,
        source_qualified_name=reference.source_qualified_name,
        source_file_path=reference.source_file_path,
        kind=reference.kind,
        name=reference.name,
        confidence=reference.confidence,
        reason=reference.reason,
        candidates=reference.candidates,
        evidence_source=reference.evidence_source,
        strategy=reference.strategy,
        ref_start_line=reference.ref_start_line,
        ref_start_column=reference.ref_start_column,
        ref_end_line=reference.ref_end_line,
        ref_end_column=reference.ref_end_column,
        retry_state=reference.retry_state,
    )


def _fetch_incident_edges(
    read_port: CodeQueryReadPort,
    project: RegisteredProject,
    symbol_id: str,
    direction: Direction,
    edge_kinds: Sequence[EdgeKind],
) -> tuple[QueryEdge, ...]:
    if direction == "outgoing":
        edges = read_port.outgoing_edges(
            symbol_id,
            tenant_id=project.tenant_id,
            project_id=project.project_id,
            edge_kinds=edge_kinds,
        )
        return tuple(sorted(edges, key=_edge_sort_key))
    if direction == "incoming":
        edges = read_port.incoming_edges(
            symbol_id,
            tenant_id=project.tenant_id,
            project_id=project.project_id,
            edge_kinds=edge_kinds,
        )
        return tuple(sorted(edges, key=_edge_sort_key))
    outgoing = read_port.outgoing_edges(
        symbol_id,
        tenant_id=project.tenant_id,
        project_id=project.project_id,
        edge_kinds=edge_kinds,
    )
    incoming = read_port.incoming_edges(
        symbol_id,
        tenant_id=project.tenant_id,
        project_id=project.project_id,
        edge_kinds=edge_kinds,
    )
    merged: dict[EdgeIdentity, QueryEdge] = {}
    for edge in (*outgoing, *incoming):
        merged.setdefault(_edge_identity(edge), edge)
    return tuple(sorted(merged.values(), key=_edge_sort_key))


def _neighbor_id(edge: QueryEdge, current_id: str, direction: Direction) -> str | None:
    if direction == "outgoing":
        return edge.target_id
    if direction == "incoming":
        return edge.source_id
    if edge.source_id == current_id:
        return edge.target_id
    if edge.target_id == current_id:
        return edge.source_id
    return None


def traverse_graph(
    read_port: CodeQueryReadPort,
    project: RegisteredProject,
    seeds: Sequence[QuerySymbol],
    *,
    direction: Direction,
    edge_kinds: Sequence[EdgeKind],
    edge_filter: Callable[[QueryEdge], bool] | None = None,
    max_depth: int = DEFAULT_MAX_DEPTH,
    max_nodes: int = DEFAULT_MAX_NODES,
    max_edges: int = DEFAULT_MAX_EDGES,
) -> TraversalOutcome:
    """Run a deterministic bounded multi-source BFS over definitive edges."""
    validate_traversal_bounds(max_depth=max_depth, max_nodes=max_nodes, max_edges=max_edges)
    if direction not in DIRECTIONS:
        raise CodeQueryValidationError("direction must be outgoing, incoming or both")

    unique_seeds: list[QuerySymbol] = []
    seen_seed_ids: set[str] = set()
    for seed in seeds:
        if seed.id in seen_seed_ids:
            continue
        seen_seed_ids.add(seed.id)
        unique_seeds.append(seed)
    truncated_nodes = len(unique_seeds) > max_nodes
    if truncated_nodes:
        unique_seeds = unique_seeds[:max_nodes]
    if not unique_seeds:
        return TraversalOutcome(
            nodes=(),
            relations=(),
            truncated_nodes=False,
            truncated_edges=False,
            truncated_depth=False,
            reached_depth=0,
        )

    symbols: dict[str, QuerySymbol] = {item.id: item for item in unique_seeds}
    views: dict[str, CodeSymbolView] = {item.id: symbol_view(item) for item in unique_seeds}
    nodes_by_id: dict[str, int] = {item.id: 0 for item in unique_seeds}
    edges_by_id: dict[EdgeIdentity, CodeEdgeView] = {}
    truncated_edges = False
    layer: list[str] = [item.id for item in unique_seeds]

    for depth in range(max_depth):
        if not layer:
            break
        stop = False
        next_layer: list[str] = []
        next_seen: set[str] = set()
        for current_id in layer:
            incident = _fetch_incident_edges(read_port, project, current_id, direction, edge_kinds)
            for edge in incident:
                if edge_filter is not None and not edge_filter(edge):
                    continue
                neighbor_id = _neighbor_id(edge, current_id, direction)
                if neighbor_id is None:
                    continue
                identity = _edge_identity(edge)
                if identity in edges_by_id:
                    continue
                if len(edges_by_id) >= max_edges:
                    truncated_edges = True
                    stop = True
                    break
                neighbor = symbols.get(neighbor_id)
                if neighbor is None:
                    neighbor = read_port.get_symbol(
                        neighbor_id,
                        tenant_id=project.tenant_id,
                        project_id=project.project_id,
                    )
                    if neighbor is None:
                        continue
                    symbols[neighbor_id] = neighbor
                    views[neighbor_id] = symbol_view(neighbor)
                if neighbor_id not in nodes_by_id:
                    if len(nodes_by_id) >= max_nodes:
                        truncated_nodes = True
                        continue
                    nodes_by_id[neighbor_id] = depth + 1
                    if depth + 1 < max_depth and neighbor_id not in next_seen:
                        next_seen.add(neighbor_id)
                        next_layer.append(neighbor_id)
                edges_by_id[identity] = _to_edge_view(edge, depth + 1)
            if stop:
                break
        if stop:
            break
        layer = sorted(
            next_layer,
            key=lambda symbol_id: (views[symbol_id].qualified_name, symbol_id),
        )

    truncated_depth = False
    probe_nodes = sorted(
        (symbol_id for symbol_id, node_depth in nodes_by_id.items() if node_depth == max_depth),
        key=lambda symbol_id: (views[symbol_id].qualified_name, symbol_id),
    )
    for symbol_id in probe_nodes:
        incident = _fetch_incident_edges(read_port, project, symbol_id, direction, edge_kinds)
        for edge in incident:
            if edge_filter is not None and not edge_filter(edge):
                continue
            if _edge_identity(edge) not in edges_by_id:
                truncated_depth = True
                break
        if truncated_depth:
            break

    nodes = tuple(
        sorted(
            (
                CodeGraphNode(depth=node_depth, symbol=views[symbol_id])
                for symbol_id, node_depth in nodes_by_id.items()
            ),
            key=lambda node: (node.depth, node.symbol.qualified_name, node.symbol.id),
        )
    )
    relations = tuple(
        sorted(
            edges_by_id.values(),
            key=lambda edge: (*_edge_sort_key(edge), edge.depth),
        )
    )
    reached_depth = max(nodes_by_id.values()) if nodes_by_id else 0
    return TraversalOutcome(
        nodes=nodes,
        relations=relations,
        truncated_nodes=truncated_nodes,
        truncated_edges=truncated_edges,
        truncated_depth=truncated_depth,
        reached_depth=reached_depth,
    )


def collect_unresolved(
    read_port: CodeQueryReadPort,
    project: RegisteredProject,
    *,
    node_ids: Sequence[str],
    target_names: Sequence[str] = (),
    target_suffixes: Sequence[str] = (),
    limit: int = DEFAULT_UNRESOLVED_LIMIT,
) -> UnresolvedOutcome:
    """Fetch relevant non-definitive references in deterministic order."""
    validate_unresolved_limit(limit)
    unique_ids = tuple(sorted(set(node_ids)))
    unique_names = tuple(sorted(set(target_names)))
    unique_suffixes = tuple(sorted(set(target_suffixes)))
    result = read_port.unresolved_refs(
        tenant_id=project.tenant_id,
        project_id=project.project_id,
        source_symbol_ids=unique_ids,
        candidate_symbol_ids=unique_ids,
        target_names=unique_names,
        target_suffixes=unique_suffixes,
        limit=limit,
    )
    views = [_unresolved_view(reference) for reference in result.references]
    views.sort(
        key=lambda item: (
            item.source_qualified_name,
            item.kind.value,
            item.name,
            item.confidence.value,
            item.reason.value,
            item.ref_start_line,
            item.ref_start_column,
            item.ref_end_line,
            item.ref_end_column,
            item.source_id,
        )
    )
    bounded = tuple(views[:limit])
    return UnresolvedOutcome(
        references=bounded,
        total=result.total,
        truncated=result.total > len(bounded),
    )


def _caller_target_suffixes(symbol: QuerySymbol) -> tuple[str, ...]:
    if symbol.kind is SymbolKind.METHOD:
        return (f".{symbol.name}",)
    return ()


def caller_target_suffixes(symbol: QuerySymbol) -> tuple[str, ...]:
    """Public caller-side unresolved suffix rule shared by callers, impact and explore."""
    return _caller_target_suffixes(symbol)


def _caller_unresolved_views(
    outcome: UnresolvedOutcome, suffixes: Sequence[str]
) -> tuple[CodeUnresolvedView, ...]:
    if not suffixes:
        return ()
    return tuple(
        reference
        for reference in outcome.references
        if any(reference.name.endswith(suffix) for suffix in suffixes)
    )


def caller_unresolved_views(
    outcome: UnresolvedOutcome, suffixes: Sequence[str]
) -> tuple[CodeUnresolvedView, ...]:
    """Public G1 caller-side unresolved filter shared by explore anchoring."""
    return _caller_unresolved_views(outcome, suffixes)


def resolve_symbol(
    read_port: CodeQueryReadPort,
    project: RegisteredProject,
    *,
    symbol_id: str | None,
    qualified_name: str | None,
) -> QuerySymbol | None:
    """Resolve a symbol by id or qualified name, preferring a supplied id."""
    if symbol_id is None and qualified_name is None:
        raise CodeQueryValidationError("provide symbol_id or qualified_name")
    if symbol_id is not None:
        return read_port.get_symbol(
            symbol_id,
            tenant_id=project.tenant_id,
            project_id=project.project_id,
        )
    assert qualified_name is not None
    matches = read_port.find_symbols_by_qualified_name(
        qualified_name,
        tenant_id=project.tenant_id,
        project_id=project.project_id,
    )
    return matches[0] if matches else None


def _module_to_module(edge: QueryEdge) -> bool:
    return edge.source_kind is SymbolKind.MODULE and edge.target_kind is SymbolKind.MODULE


class CodeQueryService:
    """Pure query service layered over `CodeQueryReadPort` and `FreshnessService`."""

    def __init__(
        self,
        *,
        read_port: CodeQueryReadPort,
        freshness: FreshnessService,
        cochange: CoChangeService | None = None,
    ) -> None:
        self._read_port = read_port
        self._freshness = freshness
        self._cochange = cochange

    def _co_change(self, project: RegisteredProject, relative_path: str) -> CoChangeEvidence:
        if self._cochange is None:
            return CoChangeEvidence()
        return self._cochange.evidence_for(project, relative_path)

    def _freshness_info(self, project: RegisteredProject) -> CodeFreshnessInfo:
        return freshness_info(self._freshness.check(project))

    def search(
        self,
        project: RegisteredProject,
        *,
        query: str,
        kinds: Sequence[SymbolKind] = (),
        language: Language | None = None,
        path_prefix: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> CodeSearchResponse:
        """Search symbols via FTS5/BM25 with deterministic filters and pagination."""
        cleaned = query.strip()
        if not cleaned:
            raise CodeQueryValidationError("query must not be blank")
        if len(cleaned) > MAX_SEARCH_QUERY_CHARS:
            raise CodeQueryValidationError(
                f"query must be at most {MAX_SEARCH_QUERY_CHARS} characters"
            )
        if limit < 1 or limit > 100:
            raise CodeQueryValidationError("limit must be between 1 and 100")
        if offset < 0:
            raise CodeQueryValidationError("offset must be non-negative")
        if path_prefix is not None:
            if not path_prefix.strip():
                raise CodeQueryValidationError("path_prefix must not be blank")
            try:
                validate_relative_path(path_prefix)
            except ValueError as exc:
                raise CodeQueryValidationError(f"invalid path_prefix: {exc}") from exc
        bare_kinds = tuple(kinds)
        hits = self._read_port.search_symbols(
            cleaned,
            tenant_id=project.tenant_id,
            project_id=project.project_id,
            kinds=bare_kinds,
            language=language,
            path_prefix=path_prefix,
            limit=limit,
            offset=offset,
        )
        results = tuple(_search_hit(symbol_view(hit.symbol), hit.score) for hit in hits)
        return CodeSearchResponse(
            results=results,
            limit=limit,
            offset=offset,
            kinds=bare_kinds,
            language=language,
            path_prefix=path_prefix,
            freshness=self._freshness_info(project),
        )

    def symbol(
        self,
        project: RegisteredProject,
        *,
        symbol_id: str | None = None,
        qualified_name: str | None = None,
        unresolved_limit: int = DEFAULT_UNRESOLVED_LIMIT,
    ) -> CodeSymbolResponse | None:
        """Return one symbol definition with file, lines and its open references."""
        raw = resolve_symbol(
            self._read_port,
            project,
            symbol_id=symbol_id,
            qualified_name=qualified_name,
        )
        if raw is None:
            return None
        validate_unresolved_limit(unresolved_limit)
        unresolved = collect_unresolved(
            self._read_port,
            project,
            node_ids=(raw.id,),
            target_names=(raw.name, raw.qualified_name),
            limit=unresolved_limit,
        )
        return CodeSymbolResponse(
            symbol=symbol_view(raw),
            unresolved_refs=unresolved.references,
            unresolved_limit=unresolved_limit,
            unresolved_total=unresolved.total,
            unresolved_truncated=unresolved.truncated,
            freshness=self._freshness_info(project),
        )

    def _graph(
        self,
        project: RegisteredProject,
        *,
        root: QuerySymbol,
        direction: Direction,
        edge_kinds: Sequence[EdgeKind],
        edge_filter: Callable[[QueryEdge], bool] | None = None,
        max_depth: int = DEFAULT_MAX_DEPTH,
        max_nodes: int = DEFAULT_MAX_NODES,
        max_edges: int = DEFAULT_MAX_EDGES,
        unresolved_limit: int = DEFAULT_UNRESOLVED_LIMIT,
        target_suffixes: Sequence[str] = (),
    ) -> CodeGraphResponse:
        validate_traversal_bounds(max_depth=max_depth, max_nodes=max_nodes, max_edges=max_edges)
        validate_unresolved_limit(unresolved_limit)
        outcome = traverse_graph(
            self._read_port,
            project,
            (root,),
            direction=direction,
            edge_kinds=edge_kinds,
            edge_filter=edge_filter,
            max_depth=max_depth,
            max_nodes=max_nodes,
            max_edges=max_edges,
        )
        unresolved = collect_unresolved(
            self._read_port,
            project,
            node_ids=tuple(node.symbol.id for node in outcome.nodes),
            target_names=(root.name, root.qualified_name),
            target_suffixes=target_suffixes,
            limit=unresolved_limit,
        )
        return CodeGraphResponse(
            direction=direction,
            edge_kinds=tuple(edge_kinds),
            root=symbol_view(root),
            nodes=outcome.nodes,
            relations=outcome.relations,
            unresolved_refs=unresolved.references,
            unresolved_limit=unresolved_limit,
            unresolved_total=unresolved.total,
            unresolved_truncated=unresolved.truncated,
            assumptions=GRAPH_ASSUMPTIONS,
            bounds=CodeGraphBounds(max_depth=max_depth, max_nodes=max_nodes, max_edges=max_edges),
            truncated=outcome.truncated,
            truncated_nodes=outcome.truncated_nodes,
            truncated_edges=outcome.truncated_edges,
            truncated_depth=outcome.truncated_depth,
            returned_nodes=len(outcome.nodes),
            returned_edges=len(outcome.relations),
            reached_depth=outcome.reached_depth,
            freshness=self._freshness_info(project),
            unresolved_callers=_caller_unresolved_views(unresolved, target_suffixes),
        )

    def callers(
        self,
        project: RegisteredProject,
        *,
        symbol_id: str | None = None,
        qualified_name: str | None = None,
        max_depth: int = DEFAULT_MAX_DEPTH,
        max_nodes: int = DEFAULT_MAX_NODES,
        max_edges: int = DEFAULT_MAX_EDGES,
        unresolved_limit: int = DEFAULT_UNRESOLVED_LIMIT,
    ) -> CodeGraphResponse | None:
        """Traverse incoming CALLS edges bounded by depth/nodes/edges."""
        raw = resolve_symbol(
            self._read_port,
            project,
            symbol_id=symbol_id,
            qualified_name=qualified_name,
        )
        if raw is None:
            return None
        return self._graph(
            project,
            root=raw,
            direction="incoming",
            edge_kinds=CALL_EDGE_KINDS,
            max_depth=max_depth,
            max_nodes=max_nodes,
            max_edges=max_edges,
            unresolved_limit=unresolved_limit,
            target_suffixes=_caller_target_suffixes(raw),
        )

    def callees(
        self,
        project: RegisteredProject,
        *,
        symbol_id: str | None = None,
        qualified_name: str | None = None,
        max_depth: int = DEFAULT_MAX_DEPTH,
        max_nodes: int = DEFAULT_MAX_NODES,
        max_edges: int = DEFAULT_MAX_EDGES,
        unresolved_limit: int = DEFAULT_UNRESOLVED_LIMIT,
    ) -> CodeGraphResponse | None:
        """Traverse outgoing CALLS edges bounded by depth/nodes/edges."""
        raw = resolve_symbol(
            self._read_port,
            project,
            symbol_id=symbol_id,
            qualified_name=qualified_name,
        )
        if raw is None:
            return None
        return self._graph(
            project,
            root=raw,
            direction="outgoing",
            edge_kinds=CALL_EDGE_KINDS,
            max_depth=max_depth,
            max_nodes=max_nodes,
            max_edges=max_edges,
            unresolved_limit=unresolved_limit,
        )

    def dependencies(
        self,
        project: RegisteredProject,
        *,
        symbol_id: str | None = None,
        qualified_name: str | None = None,
        direction: Direction = "outgoing",
        max_depth: int = DEFAULT_MAX_DEPTH,
        max_nodes: int = DEFAULT_MAX_NODES,
        max_edges: int = DEFAULT_MAX_EDGES,
        unresolved_limit: int = DEFAULT_UNRESOLVED_LIMIT,
    ) -> CodeGraphResponse | None:
        """Traverse IMPORTS/EXPORTS module-to-module edges."""
        raw = resolve_symbol(
            self._read_port,
            project,
            symbol_id=symbol_id,
            qualified_name=qualified_name,
        )
        if raw is None:
            return None
        root = raw
        if raw.kind is not SymbolKind.MODULE:
            module = self._read_port.get_module_for_file(
                raw.file_path,
                tenant_id=project.tenant_id,
                project_id=project.project_id,
            )
            if module is not None:
                root = module
        return self._graph(
            project,
            root=root,
            direction=direction,
            edge_kinds=DEPENDENCY_EDGE_KINDS,
            edge_filter=_module_to_module,
            max_depth=max_depth,
            max_nodes=max_nodes,
            max_edges=max_edges,
            unresolved_limit=unresolved_limit,
        )

    def inheritance(
        self,
        project: RegisteredProject,
        *,
        symbol_id: str | None = None,
        qualified_name: str | None = None,
        direction: Direction = "both",
        max_depth: int = DEFAULT_MAX_DEPTH,
        max_nodes: int = DEFAULT_MAX_NODES,
        max_edges: int = DEFAULT_MAX_EDGES,
        unresolved_limit: int = DEFAULT_UNRESOLVED_LIMIT,
    ) -> CodeGraphResponse | None:
        """Traverse EXTENDS edges in the requested direction(s)."""
        raw = resolve_symbol(
            self._read_port,
            project,
            symbol_id=symbol_id,
            qualified_name=qualified_name,
        )
        if raw is None:
            return None
        return self._graph(
            project,
            root=raw,
            direction=direction,
            edge_kinds=INHERITANCE_EDGE_KINDS,
            max_depth=max_depth,
            max_nodes=max_nodes,
            max_edges=max_edges,
            unresolved_limit=unresolved_limit,
        )

    def implementations(
        self,
        project: RegisteredProject,
        *,
        symbol_id: str | None = None,
        qualified_name: str | None = None,
        direction: Direction = "both",
        max_depth: int = DEFAULT_MAX_DEPTH,
        max_nodes: int = DEFAULT_MAX_NODES,
        max_edges: int = DEFAULT_MAX_EDGES,
        unresolved_limit: int = DEFAULT_UNRESOLVED_LIMIT,
    ) -> CodeGraphResponse | None:
        """Traverse IMPLEMENTS edges in the requested direction(s)."""
        raw = resolve_symbol(
            self._read_port,
            project,
            symbol_id=symbol_id,
            qualified_name=qualified_name,
        )
        if raw is None:
            return None
        return self._graph(
            project,
            root=raw,
            direction=direction,
            edge_kinds=IMPLEMENTATION_EDGE_KINDS,
            max_depth=max_depth,
            max_nodes=max_nodes,
            max_edges=max_edges,
            unresolved_limit=unresolved_limit,
        )

    def neighborhood(
        self,
        project: RegisteredProject,
        *,
        symbol_id: str | None = None,
        qualified_name: str | None = None,
        direction: Direction = "both",
        max_depth: int = DEFAULT_MAX_DEPTH,
        max_nodes: int = DEFAULT_MAX_NODES,
        max_edges: int = DEFAULT_MAX_EDGES,
        unresolved_limit: int = DEFAULT_UNRESOLVED_LIMIT,
    ) -> CodeGraphResponse | None:
        """Traverse all definitive edge kinds around a symbol, bounded."""
        raw = resolve_symbol(
            self._read_port,
            project,
            symbol_id=symbol_id,
            qualified_name=qualified_name,
        )
        if raw is None:
            return None
        return self._graph(
            project,
            root=raw,
            direction=direction,
            edge_kinds=NEIGHBORHOOD_EDGE_KINDS,
            max_depth=max_depth,
            max_nodes=max_nodes,
            max_edges=max_edges,
            unresolved_limit=unresolved_limit,
        )

    def impact(
        self,
        project: RegisteredProject,
        *,
        symbol_id: str | None = None,
        qualified_name: str | None = None,
        max_depth: int = DEFAULT_MAX_DEPTH,
        max_nodes: int = DEFAULT_MAX_NODES,
        max_edges: int = DEFAULT_MAX_EDGES,
        unresolved_limit: int = DEFAULT_UNRESOLVED_LIMIT,
    ) -> CodeImpactResponse | None:
        """Return bounded direct/transitive callers and dependents with assumptions."""
        raw = resolve_symbol(
            self._read_port,
            project,
            symbol_id=symbol_id,
            qualified_name=qualified_name,
        )
        if raw is None:
            return None
        validate_traversal_bounds(max_depth=max_depth, max_nodes=max_nodes, max_edges=max_edges)
        validate_unresolved_limit(unresolved_limit)
        outcome = traverse_graph(
            self._read_port,
            project,
            (raw,),
            direction="incoming",
            edge_kinds=IMPACT_EDGE_KINDS,
            max_depth=max_depth,
            max_nodes=max_nodes,
            max_edges=max_edges,
        )
        target_suffixes = _caller_target_suffixes(raw)
        unresolved = collect_unresolved(
            self._read_port,
            project,
            node_ids=tuple(node.symbol.id for node in outcome.nodes),
            target_names=(raw.name, raw.qualified_name),
            target_suffixes=target_suffixes,
            limit=unresolved_limit,
        )
        assumptions = list(IMPACT_ASSUMPTIONS)
        dynamic_count = sum(
            1 for item in unresolved.references if item.confidence.value == "UNSUPPORTED_DYNAMIC"
        )
        if dynamic_count:
            assumptions.append(
                f"dynamic dispatch unresolved: {dynamic_count} unsupported dynamic "
                "reference(s) were not followed"
            )
        direct = tuple(node for node in outcome.nodes if node.depth == 1)
        transitive = tuple(node for node in outcome.nodes if node.depth >= 2)
        return CodeImpactResponse(
            root=symbol_view(raw),
            direct=direct,
            transitive=transitive,
            nodes=outcome.nodes,
            relations=outcome.relations,
            unresolved_refs=unresolved.references,
            unresolved_limit=unresolved_limit,
            unresolved_total=unresolved.total,
            unresolved_truncated=unresolved.truncated,
            assumptions=tuple(assumptions),
            bounds=CodeGraphBounds(max_depth=max_depth, max_nodes=max_nodes, max_edges=max_edges),
            truncated=outcome.truncated,
            truncated_nodes=outcome.truncated_nodes,
            truncated_edges=outcome.truncated_edges,
            truncated_depth=outcome.truncated_depth,
            returned_nodes=len(outcome.nodes),
            returned_edges=len(outcome.relations),
            reached_depth=outcome.reached_depth,
            freshness=self._freshness_info(project),
            co_changed=self._co_change(project, raw.file_path),
            related_tests=related_tests_for(self._read_port, project, raw),
            duplicate_helpers=duplicate_helpers_for(self._read_port, project, raw),
            unresolved_callers=_caller_unresolved_views(unresolved, target_suffixes),
        )
