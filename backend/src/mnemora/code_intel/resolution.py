"""Resolution entities: project index, definitive edges and unresolved references (S6, S7)."""

from dataclasses import dataclass

from mnemora.code_intel.extraction import SourceSpan
from mnemora.code_intel.kinds import (
    DEFINITIVE_CONFIDENCES,
    IMPLEMENTED_EDGE_KINDS,
    EdgeKind,
    Language,
    ReferenceKind,
    ResolutionConfidence,
    ResolutionStrategy,
    SymbolKind,
    UnresolvedReason,
    language_for_path,
)
from mnemora.code_intel.paths import validate_relative_path

_DEFINITIVE = DEFINITIVE_CONFIDENCES
_NON_DEFINITIVE = frozenset(
    {
        ResolutionConfidence.AMBIGUOUS,
        ResolutionConfidence.UNRESOLVED,
        ResolutionConfidence.UNSUPPORTED_DYNAMIC,
    }
)
_DYNAMIC_REASONS = frozenset(
    {UnresolvedReason.DYNAMIC_DISPATCH, UnresolvedReason.UNSUPPORTED_SYNTAX}
)
_UNRESOLVED_REASONS = frozenset(
    {
        UnresolvedReason.MODULE_NOT_FOUND,
        UnresolvedReason.NO_DEFINITION,
        UnresolvedReason.EXTERNAL_DEPENDENCY,
        UnresolvedReason.TSCONFIG_PATH,
        UnresolvedReason.TARGET_REMOVED,
    }
)


@dataclass(frozen=True, slots=True)
class ResolvedEdge:
    """A definitive structural edge between two symbols (S6, S7, D3).

    A definitive edge always carries the evidence source, the reference location
    and the resolution strategy. S7 forbids converting AMBIGUOUS, UNRESOLVED or
    UNSUPPORTED_DYNAMIC references into definitive edges, and S6 forbids CALLS
    edges produced by name-only matching.
    """

    edge_kind: EdgeKind
    source_symbol_id: str
    target_symbol_id: str
    confidence: ResolutionConfidence
    strategy: ResolutionStrategy
    evidence: str
    reference_span: SourceSpan

    def __post_init__(self) -> None:
        if self.edge_kind not in IMPLEMENTED_EDGE_KINDS:
            raise ValueError(f"edge kind {self.edge_kind.value} is not implemented in V1 (D3)")
        if not self.source_symbol_id:
            raise ValueError("resolved edge source_symbol_id must be non-empty")
        if not self.target_symbol_id:
            raise ValueError("resolved edge target_symbol_id must be non-empty")
        if self.confidence not in _DEFINITIVE:
            raise ValueError(
                f"definitive edge cannot carry confidence {self.confidence.value} (S7)"
            )
        if self.edge_kind is EdgeKind.CALLS and self.strategy is ResolutionStrategy.NAME_ONLY:
            raise ValueError("CALLS edges cannot use name-only resolution (S6)")
        if not self.evidence:
            raise ValueError("resolved edge evidence must be non-empty")


@dataclass(frozen=True, slots=True)
class UnresolvedReference:
    """A reference kept in `code_unresolved_refs` instead of a definitive edge (S7, D9).

    `candidates` lists the ambiguous candidate symbol ids sorted and deduplicated.
    """

    reference_kind: ReferenceKind
    source_symbol_id: str
    target: str
    confidence: ResolutionConfidence
    reason: UnresolvedReason
    strategy: ResolutionStrategy
    evidence: str
    reference_span: SourceSpan
    candidates: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.source_symbol_id:
            raise ValueError("unresolved reference source_symbol_id must be non-empty")
        if not self.target:
            raise ValueError("unresolved reference target must be non-empty")
        if not self.evidence:
            raise ValueError("unresolved reference evidence must be non-empty")
        if self.confidence not in _NON_DEFINITIVE:
            raise ValueError(
                f"unresolved reference cannot carry definitive confidence "
                f"{self.confidence.value} (S7)"
            )
        if len(set(self.candidates)) != len(self.candidates):
            raise ValueError("unresolved reference candidates must be unique")
        if tuple(sorted(self.candidates)) != self.candidates:
            raise ValueError("unresolved reference candidates must be sorted")

        if self.confidence is ResolutionConfidence.AMBIGUOUS:
            if self.reason is not UnresolvedReason.MULTIPLE_CANDIDATES:
                raise ValueError("AMBIGUOUS references must use MULTIPLE_CANDIDATES")
            if len(self.candidates) < 2:
                raise ValueError("AMBIGUOUS references require at least two candidates")
        elif self.confidence is ResolutionConfidence.UNSUPPORTED_DYNAMIC:
            if self.reason not in _DYNAMIC_REASONS:
                raise ValueError("UNSUPPORTED_DYNAMIC references must use a dynamic reason code")
            if self.candidates:
                raise ValueError("UNSUPPORTED_DYNAMIC references carry no candidates")
        else:
            if self.reason not in _UNRESOLVED_REASONS:
                raise ValueError("UNRESOLVED references must use an unresolved reason code")
            if self.candidates and self.reason is not UnresolvedReason.TARGET_REMOVED:
                raise ValueError("UNRESOLVED references carry no candidates")


@dataclass(frozen=True, slots=True)
class IndexedFile:
    """A file known to the project index used during resolution."""

    relative_path: str
    language: Language

    def __post_init__(self) -> None:
        validate_relative_path(self.relative_path)
        expected = language_for_path(self.relative_path)
        if expected is None:
            raise ValueError(f"unsupported language extension for {self.relative_path!r}")
        if expected is not self.language:
            raise ValueError(
                f"language {self.language.value!r} does not match {self.relative_path!r}"
            )


@dataclass(frozen=True, slots=True)
class IndexedSymbol:
    """A symbol known to the project index used during resolution (S8 identity)."""

    symbol_id: str
    relative_path: str
    kind: SymbolKind
    name: str
    qualified_name: str
    parent_symbol_id: str | None = None
    exported: bool = False

    def __post_init__(self) -> None:
        validate_relative_path(self.relative_path)
        if not self.symbol_id:
            raise ValueError("indexed symbol_id must be non-empty")
        if not self.name:
            raise ValueError("indexed symbol name must be non-empty")
        if not self.qualified_name:
            raise ValueError("indexed symbol qualified_name must be non-empty")
        if self.parent_symbol_id is not None and self.parent_symbol_id == self.symbol_id:
            raise ValueError("indexed symbol parent must not be itself")


@dataclass(frozen=True, slots=True)
class ProjectIndex:
    """Index of the project symbols/files available to a resolver (D9).

    Carries the tenant/project identity so resolvers can derive D4 symbol ids for
    the extractions they are resolving.
    """

    tenant_id: str
    project_id: str
    files: tuple[IndexedFile, ...] = ()
    symbols: tuple[IndexedSymbol, ...] = ()

    def __post_init__(self) -> None:
        if not self.tenant_id:
            raise ValueError("project index tenant_id must be non-empty")
        if not self.project_id:
            raise ValueError("project index project_id must be non-empty")
        paths = [item.relative_path for item in self.files]
        if len(set(paths)) != len(paths):
            raise ValueError("project index contains duplicate file paths")
        symbol_ids = [symbol.symbol_id for symbol in self.symbols]
        if len(set(symbol_ids)) != len(symbol_ids):
            raise ValueError("project index contains duplicate symbol ids")
        known_paths = set(paths)
        for symbol in self.symbols:
            if symbol.relative_path not in known_paths:
                raise ValueError(
                    f"project index symbol {symbol.symbol_id!r} references unknown file "
                    f"{symbol.relative_path!r}"
                )


@dataclass(frozen=True, slots=True)
class ResolutionResult:
    """Outcome of resolving a batch of extractions: definitive edges and open refs."""

    edges: tuple[ResolvedEdge, ...] = ()
    unresolved: tuple[UnresolvedReference, ...] = ()

    def __post_init__(self) -> None:
        identities = [
            (edge.edge_kind, edge.source_symbol_id, edge.target_symbol_id) for edge in self.edges
        ]
        if len(set(identities)) != len(identities):
            raise ValueError("resolution result contains duplicate edge identities")
