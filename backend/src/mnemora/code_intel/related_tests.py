"""Optional verified symbol-to-test mapping for code impact (S3).

Answers one question for an indexed symbol: which test blocks statically call it
(`verified`) and which test blocks only look related by file path or test name
(`path-only`). The mapping is read-only over the symbols and definitive `CALLS`
edges the index already stores; it never parses repository files again.

Evidence rules:

- `verified` requires a definitive `CALLS` edge (`RESOLVED_EXACT` or
  `RESOLVED_STATIC`, never `name_only`) whose source is an indexed test block in
  a test file: a Python `test_*` function, or a `test_*` method of a `Test*`
  class, or a TypeScript/JavaScript function, method or constant whose name
  starts with `test`.
- `path-only` requires a test block whose name carries every token of the symbol
  name, or whose test file path carries the tokens of the symbol's file stem.
- Ambiguous, dynamic and unresolved references are never consulted, so they can
  never produce a `verified` entry; unresolved references never appear at all.
- Entries are ordered (verified first, then path, then line range, then name) and
  bounded to `RELATED_TESTS_MAX_ENTRIES`.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import PurePosixPath
from typing import TYPE_CHECKING

from mnemora.code_intel.kinds import (
    DEFINITIVE_CONFIDENCES,
    EdgeKind,
    Language,
    ResolutionStrategy,
    SymbolKind,
)

if TYPE_CHECKING:
    from mnemora.code_intel.query_ports import (
        CodeQueryReadPort,
        QuerySymbol,
    )
    from mnemora.code_intel.registration import RegisteredProject

RELATED_TESTS_MAX_ENTRIES = 5
_CANDIDATE_SEARCH_LIMIT = 50
_TEST_DIR_NAMES = frozenset({"test", "tests", "__tests__"})
_TEST_FILE_TOKENS = frozenset({"test", "tests", "spec"})
_TS_TEST_BLOCK_KINDS = frozenset({SymbolKind.FUNCTION, SymbolKind.METHOD, SymbolKind.CONSTANT})
_TOKEN_RE = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[0-9]+|[A-Z]+")


class RelatedTestEvidence(StrEnum):
    """How a test block is related to the queried symbol (S3)."""

    VERIFIED = "verified"
    PATH_ONLY = "path-only"


@dataclass(frozen=True, slots=True)
class CodeRelatedTest:
    """One test block statically or heuristically related to a symbol."""

    name: str
    path: str
    start_line: int
    end_line: int
    evidence: RelatedTestEvidence


def _tokens(value: str) -> frozenset[str]:
    return frozenset(token.lower() for token in _TOKEN_RE.findall(value))


def _path_tokens(path: str) -> frozenset[str]:
    raw = re.split(r"[._/]+", path)
    return frozenset(token.lower() for token in raw if token)


def _is_test_file(path: str) -> bool:
    parts = PurePosixPath(path).parts
    if not parts:
        return False
    if any(part.lower() in _TEST_DIR_NAMES for part in parts[:-1]):
        return True
    name_parts = re.split(r"[._]+", parts[-1])
    return any(part.lower() in _TEST_FILE_TOKENS for part in name_parts if part)


def _test_block(
    symbol: QuerySymbol, parent_name: str | None, evidence: RelatedTestEvidence
) -> CodeRelatedTest | None:
    """Return the test block entry for `symbol`, or None if it is not a test block."""
    if not _is_test_file(symbol.file_path):
        return None
    if symbol.language is Language.PYTHON:
        if symbol.kind is SymbolKind.FUNCTION:
            is_block = symbol.name.startswith("test_")
        elif symbol.kind is SymbolKind.METHOD:
            is_block = symbol.name.startswith("test_") and (
                parent_name is not None and parent_name.startswith("Test")
            )
        else:
            is_block = False
    else:
        is_block = symbol.kind in _TS_TEST_BLOCK_KINDS and symbol.name.startswith("test")
    if not is_block:
        return None
    return CodeRelatedTest(
        name=symbol.name,
        path=symbol.file_path,
        start_line=symbol.start_line,
        end_line=symbol.end_line,
        evidence=evidence,
    )


def _heuristic_match(
    symbol: QuerySymbol, block: QuerySymbol, *, module_tokens: frozenset[str]
) -> bool:
    name_tokens = _tokens(symbol.name)
    block_tokens = _tokens(block.name)
    if name_tokens and name_tokens <= block_tokens:
        return True
    file_tokens = _path_tokens(block.file_path)
    return bool(module_tokens) and module_tokens <= file_tokens


def related_tests_for(
    read_port: CodeQueryReadPort,
    project: RegisteredProject,
    symbol: QuerySymbol,
) -> tuple[CodeRelatedTest, ...]:
    """Return bounded test blocks related to `symbol`, verified entries first."""
    symbols: dict[str, QuerySymbol | None] = {symbol.id: symbol}

    def load(symbol_id: str) -> QuerySymbol | None:
        if symbol_id not in symbols:
            symbols[symbol_id] = read_port.get_symbol(
                symbol_id,
                tenant_id=project.tenant_id,
                project_id=project.project_id,
            )
        return symbols[symbol_id]

    def parent_name(item: QuerySymbol) -> str | None:
        if item.parent_symbol_id is None:
            return None
        parent = load(item.parent_symbol_id)
        return None if parent is None else parent.name

    ranked: dict[tuple[str, int, int, str], CodeRelatedTest] = {}

    def record(entry: CodeRelatedTest | None) -> None:
        if entry is None:
            return
        key = (entry.path, entry.start_line, entry.end_line, entry.name)
        current = ranked.get(key)
        if current is None or (
            current.evidence is RelatedTestEvidence.PATH_ONLY
            and entry.evidence is RelatedTestEvidence.VERIFIED
        ):
            ranked[key] = entry

    incoming = read_port.incoming_edges(
        symbol.id,
        tenant_id=project.tenant_id,
        project_id=project.project_id,
        edge_kinds=(EdgeKind.CALLS,),
    )
    for edge in incoming:
        if edge.confidence not in DEFINITIVE_CONFIDENCES:
            continue
        if edge.strategy is ResolutionStrategy.NAME_ONLY:
            continue
        source = load(edge.source_id)
        if source is None or source.id == symbol.id:
            continue
        record(_test_block(source, parent_name(source), RelatedTestEvidence.VERIFIED))

    module_stem = PurePosixPath(symbol.file_path).stem
    module_tokens = _tokens(module_stem)
    queries = [symbol.name]
    if module_stem and module_stem != symbol.name:
        queries.append(module_stem)
    seen_candidates: set[str] = set()
    candidate_kinds: Sequence[SymbolKind] = (
        SymbolKind.FUNCTION,
        SymbolKind.METHOD,
        SymbolKind.CONSTANT,
    )
    for query in queries:
        hits = read_port.search_symbols(
            query,
            tenant_id=project.tenant_id,
            project_id=project.project_id,
            kinds=candidate_kinds,
            limit=_CANDIDATE_SEARCH_LIMIT,
        )
        for hit in hits:
            candidate = hit.symbol
            if candidate.id == symbol.id or candidate.id in seen_candidates:
                continue
            seen_candidates.add(candidate.id)
            if not _heuristic_match(symbol, candidate, module_tokens=module_tokens):
                continue
            record(_test_block(candidate, parent_name(candidate), RelatedTestEvidence.PATH_ONLY))

    ordered = sorted(
        ranked.values(),
        key=lambda entry: (
            0 if entry.evidence is RelatedTestEvidence.VERIFIED else 1,
            entry.path,
            entry.start_line,
            entry.end_line,
            entry.name,
        ),
    )
    return tuple(ordered[:RELATED_TESTS_MAX_ENTRIES])
