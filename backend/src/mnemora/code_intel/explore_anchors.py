"""Exact-name extraction, anchoring and anchor call paths for `code.explore` (S4).

The query is scanned for bounded code-like names (camelCase, PascalCase,
snake_case, dotted paths, backticked names and file paths). Each extracted name
is resolved through the C2 symbol lookup first, with the segment-tiered search
only as an exact-segment fallback, so an exact-name seed is never displaced by a
higher-scoring unrelated FTS hit. Anchor call paths are built only from
definitive `CALLS`/`REFERENCES` edges already stored in the graph, bounded by
depth, node count and path count with a deterministic order.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath

from mnemora.code_intel.kinds import (
    DEFINITIVE_CONFIDENCES,
    EdgeKind,
    ResolutionStrategy,
    SymbolKind,
)
from mnemora.code_intel.query_ports import (
    CodeCallPath,
    CodeEdgeView,
    CodeQueryReadPort,
    CodeSymbolView,
    QuerySymbol,
)
from mnemora.code_intel.search_ranking import TIER_SEGMENT_SEQUENCE, search_tier

MAX_ANCHOR_NAMES = 8
MAX_ANCHOR_NAME_CHARS = 256
MAX_ANCHORS = 6
MAX_ANCHOR_CALL_PATHS = 20
MAX_ANCHOR_PATH_NODES = 128
MAX_ANCHOR_MATCHES_PER_NAME = 50
MAX_ANCHOR_SEARCH_CANDIDATES = 10

_NON_DEFINITION_KINDS = frozenset({SymbolKind.MODULE, SymbolKind.FILE, SymbolKind.PROJECT})
_BACKTICK_RE = re.compile(r"`([^`\n]*)`")
_TOKEN_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_./\\-]*")
_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_DOTTED_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+$")
_QUALIFIED_PATH_RE = re.compile(
    r"^[A-Za-z0-9_.-]+(?:[/\\][A-Za-z0-9_.-]+)*\.[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*$"
)
_PATH_RE = re.compile(r"^[A-Za-z0-9_.-]+(?:[/\\][A-Za-z0-9_.-]+)+$")
_KNOWN_SOURCE_SUFFIXES = frozenset(
    {".py", ".pyi", ".ts", ".mts", ".cts", ".tsx", ".js", ".mjs", ".cjs", ".jsx"}
)


@dataclass(frozen=True, slots=True)
class AnchorResolution:
    """Resolved anchored definitions plus whether a bound cut more matches."""

    symbols: tuple[QuerySymbol, ...]
    truncated: bool


def _is_file_path(value: str) -> bool:
    if not _PATH_RE.match(value):
        return False
    suffix = PurePosixPath(value).suffix.lower()
    return suffix in _KNOWN_SOURCE_SUFFIXES or "." not in PurePosixPath(value).name


def _is_code_like_identifier(value: str) -> bool:
    if not _IDENTIFIER_RE.match(value):
        return False
    if "_" in value:
        return True
    if any(character.isupper() for character in value):
        return True
    return any(character.isdigit() for character in value)


def _is_code_like_name(value: str) -> bool:
    if not value or len(value) > MAX_ANCHOR_NAME_CHARS:
        return False
    if any(character.isspace() or ord(character) < 32 for character in value):
        return False
    if _is_file_path(value):
        return True
    if _DOTTED_IDENTIFIER_RE.match(value):
        return True
    if _QUALIFIED_PATH_RE.match(value) and ("." in value or "/" in value):
        return True
    return _is_code_like_identifier(value)


def _clean_token(value: str) -> str:
    return value.strip(".,;:!?()[]{}\"'")


def extract_query_names(query: str) -> tuple[str, ...]:
    """Return bounded code-like names mentioned in the query, in query order."""
    found: list[tuple[int, str]] = []
    backtick_spans: list[tuple[int, int]] = []
    for match in _BACKTICK_RE.finditer(query):
        backtick_spans.append((match.start(), match.end()))
        candidate = match.group(1).strip()
        if _is_code_like_name(candidate):
            found.append((match.start(), candidate))
    for match in _TOKEN_RE.finditer(query):
        start = match.start()
        if any(begin <= start < end for begin, end in backtick_spans):
            continue
        candidate = _clean_token(match.group(0))
        if _is_code_like_name(candidate):
            found.append((start, candidate))
    found.sort(key=lambda item: item[0])
    ordered: list[str] = []
    seen: set[str] = set()
    for _position, candidate in found:
        if candidate in seen:
            continue
        seen.add(candidate)
        ordered.append(candidate)
        if len(ordered) >= MAX_ANCHOR_NAMES:
            break
    return tuple(ordered)


def _is_definition(symbol: QuerySymbol) -> bool:
    return symbol.kind not in _NON_DEFINITION_KINDS


def _qualified_matches_dotted_name(qualified_name: str, name: str) -> bool:
    qualified = qualified_name.casefold()
    candidate = name.casefold()
    if qualified == candidate:
        return True
    if not qualified.endswith(candidate):
        return False
    boundary = len(qualified) - len(candidate) - 1
    return boundary >= 0 and qualified[boundary] in ("/", ".")


def _prefer_definitions(symbols: Sequence[QuerySymbol]) -> list[QuerySymbol]:
    ordered = sorted(symbols, key=lambda item: (item.qualified_name, item.id))
    if any(_is_definition(item) for item in ordered):
        return [item for item in ordered if _is_definition(item)]
    return ordered


def _dedupe_symbols(symbols: Sequence[QuerySymbol]) -> list[QuerySymbol]:
    seen: set[str] = set()
    ordered: list[QuerySymbol] = []
    for symbol in symbols:
        if symbol.id in seen:
            continue
        seen.add(symbol.id)
        ordered.append(symbol)
    return ordered


def _matches_for_name(
    read_port: CodeQueryReadPort,
    *,
    tenant_id: str,
    project_id: str,
    name: str,
) -> list[QuerySymbol]:
    if _is_file_path(name):
        listed = read_port.list_symbols_by_path_prefix(
            name,
            tenant_id=tenant_id,
            project_id=project_id,
            limit=MAX_ANCHOR_MATCHES_PER_NAME,
        )
        return [symbol for symbol in listed if symbol.file_path == name]
    if "." in name:
        matches = list(
            read_port.find_symbols_by_qualified_name(
                name, tenant_id=tenant_id, project_id=project_id
            )
        )
        parts = name.split(".")
        if all(_IDENTIFIER_RE.match(part) for part in parts):
            for symbol in read_port.find_symbols_by_name(
                parts[-1],
                tenant_id=tenant_id,
                project_id=project_id,
                limit=MAX_ANCHOR_MATCHES_PER_NAME,
            ):
                if _qualified_matches_dotted_name(symbol.qualified_name, name):
                    matches.append(symbol)
        return _dedupe_symbols(matches)
    matches = list(
        read_port.find_symbols_by_qualified_name(name, tenant_id=tenant_id, project_id=project_id)
    )
    matches.extend(
        read_port.find_symbols_by_name(
            name,
            tenant_id=tenant_id,
            project_id=project_id,
            limit=MAX_ANCHOR_MATCHES_PER_NAME,
        )
    )
    return _dedupe_symbols(matches)


def resolve_anchor_symbols(
    read_port: CodeQueryReadPort,
    *,
    tenant_id: str,
    project_id: str,
    names: Sequence[str],
    limit: int = MAX_ANCHORS,
) -> AnchorResolution:
    """Resolve exact query names through C2 lookup before falling back to FTS."""
    anchors: list[QuerySymbol] = []
    seen_ids: set[str] = set()
    truncated = False
    for name in names:
        matches = _matches_for_name(
            read_port,
            tenant_id=tenant_id,
            project_id=project_id,
            name=name,
        )
        if not matches:
            hits = read_port.search_symbols(
                name,
                tenant_id=tenant_id,
                project_id=project_id,
                limit=MAX_ANCHOR_SEARCH_CANDIDATES,
            )
            matches = [
                hit.symbol
                for hit in hits
                if search_tier(name, hit.symbol.name, hit.symbol.qualified_name)
                >= TIER_SEGMENT_SEQUENCE
            ]
        for symbol in _prefer_definitions(matches):
            if symbol.id in seen_ids:
                continue
            if len(anchors) >= limit:
                truncated = True
                return AnchorResolution(symbols=tuple(anchors), truncated=truncated)
            seen_ids.add(symbol.id)
            anchors.append(symbol)
    return AnchorResolution(symbols=tuple(anchors), truncated=truncated)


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


def build_anchor_call_paths(
    anchors: Sequence[QuerySymbol],
    relations: Sequence[CodeEdgeView],
    node_lookup: Mapping[str, CodeSymbolView],
    *,
    max_depth: int,
    max_nodes: int = MAX_ANCHOR_PATH_NODES,
    limit: int = MAX_ANCHOR_CALL_PATHS,
) -> tuple[tuple[CodeCallPath, ...], bool]:
    """Build bounded deterministic paths between anchored definitions only."""
    anchor_ids = {symbol.id for symbol in anchors}
    if len(anchor_ids) < 2 or max_depth <= 0:
        return (), False
    adjacency: dict[str, list[CodeEdgeView]] = {}
    for edge in relations:
        if edge.edge_kind not in (EdgeKind.CALLS, EdgeKind.REFERENCES):
            continue
        if edge.confidence not in DEFINITIVE_CONFIDENCES:
            continue
        if edge.strategy is ResolutionStrategy.NAME_ONLY:
            continue
        adjacency.setdefault(edge.source_id, []).append(edge)
    for items in adjacency.values():
        items.sort(key=_edge_sort_key)
    names = {symbol_id: view.qualified_name for symbol_id, view in node_lookup.items()}
    names.update({symbol.id: symbol.qualified_name for symbol in anchors})

    paths: list[CodeCallPath] = []
    seen_paths: set[tuple[str, tuple[str, ...]]] = set()
    expanded = 0
    truncated = False
    for start in anchors:
        if len(paths) >= limit:
            truncated = True
            break
        queue: list[tuple[str, tuple[str, ...], tuple[CodeEdgeView, ...]]] = [
            (start.id, (start.id,), ())
        ]
        cursor = 0
        while cursor < len(queue):
            if len(paths) >= limit:
                truncated = True
                break
            current_id, node_ids, edges = queue[cursor]
            cursor += 1
            if len(edges) >= max_depth:
                continue
            if expanded >= max_nodes:
                truncated = True
                break
            expanded += 1
            for edge in adjacency.get(current_id, ()):
                if edge.target_id in node_ids:
                    continue
                next_ids = (*node_ids, edge.target_id)
                next_edges = (*edges, edge)
                if edge.target_id in anchor_ids and edge.target_id != start.id:
                    key = (start.id, next_ids)
                    if key not in seen_paths:
                        seen_paths.add(key)
                        paths.append(
                            CodeCallPath(
                                nodes=tuple(names.get(item, item) for item in next_ids),
                                symbol_ids=next_ids,
                                edges=next_edges,
                            )
                        )
                        if len(paths) >= limit:
                            truncated = True
                            break
                if len(next_edges) < max_depth:
                    queue.append((edge.target_id, next_ids, next_edges))
    return tuple(paths), truncated


__all__ = [
    "MAX_ANCHORS",
    "MAX_ANCHOR_CALL_PATHS",
    "MAX_ANCHOR_NAMES",
    "MAX_ANCHOR_NAME_CHARS",
    "MAX_ANCHOR_PATH_NODES",
    "AnchorResolution",
    "build_anchor_call_paths",
    "extract_query_names",
    "resolve_anchor_symbols",
]
