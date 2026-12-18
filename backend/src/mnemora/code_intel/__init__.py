"""Code Intelligence Graph context: repository structure and relations (spec 10.2).

Owns only its derived tables; structural relations require syntactic evidence.
The domain imports no tree-sitter, SQLite or web framework modules (S2, D1).
"""

from mnemora.code_intel.extraction import (
    ExtractedReference,
    ExtractedSymbol,
    ExtractionError,
    ExtractionResult,
    SourceSpan,
)
from mnemora.code_intel.freshness import (
    STALE,
    STALE_MARKER,
    FreshnessReport,
    FreshnessService,
    FreshnessStatus,
    HintFileDiscovery,
)
from mnemora.code_intel.ids import length_prefixed_sha256, symbol_id
from mnemora.code_intel.index_ports import (
    Clock,
    CodeDiscovery,
    CodeRepositories,
    CodeUnitOfWork,
    ExtractorRegistry,
    ReplaceCounts,
    ResolverRegistry,
    RunCounts,
    StoredFile,
    StoredRun,
    SystemClock,
)
from mnemora.code_intel.indexer import (
    CodeIndexerService,
    IndexRootDiscoveryError,
    IndexRunBusyError,
    IndexRunKind,
    IndexRunResult,
    IndexRunStatus,
)
from mnemora.code_intel.kinds import (
    DEFINITIVE_CONFIDENCES,
    EXTENSION_LANGUAGES,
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
from mnemora.code_intel.ports import LanguageExtractor, ReferenceResolver
from mnemora.code_intel.resolution import (
    IndexedFile,
    IndexedSymbol,
    ProjectIndex,
    ResolutionResult,
    ResolvedEdge,
    UnresolvedReference,
)

__all__ = [
    "DEFINITIVE_CONFIDENCES",
    "EXTENSION_LANGUAGES",
    "IMPLEMENTED_EDGE_KINDS",
    "STALE",
    "STALE_MARKER",
    "Clock",
    "CodeDiscovery",
    "CodeIndexerService",
    "CodeRepositories",
    "CodeUnitOfWork",
    "EdgeKind",
    "ExtractedReference",
    "ExtractedSymbol",
    "ExtractionError",
    "ExtractionResult",
    "ExtractorRegistry",
    "FreshnessReport",
    "FreshnessService",
    "FreshnessStatus",
    "HintFileDiscovery",
    "IndexRootDiscoveryError",
    "IndexRunBusyError",
    "IndexRunKind",
    "IndexRunResult",
    "IndexRunStatus",
    "IndexedFile",
    "IndexedSymbol",
    "Language",
    "LanguageExtractor",
    "ProjectIndex",
    "ReferenceKind",
    "ReferenceResolver",
    "ReplaceCounts",
    "ResolutionConfidence",
    "ResolutionResult",
    "ResolutionStrategy",
    "ResolvedEdge",
    "ResolverRegistry",
    "RunCounts",
    "SourceSpan",
    "StoredFile",
    "StoredRun",
    "SymbolKind",
    "SystemClock",
    "UnresolvedReason",
    "UnresolvedReference",
    "language_for_path",
    "length_prefixed_sha256",
    "symbol_id",
    "validate_relative_path",
]
