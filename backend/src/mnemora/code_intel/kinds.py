"""Enumerations and language mapping for the code intelligence domain (S4-S7, D3, D9)."""

from enum import StrEnum
from pathlib import PurePosixPath


class Language(StrEnum):
    """Source languages indexed in V1 (S4)."""

    PYTHON = "python"
    TYPESCRIPT = "typescript"
    TSX = "tsx"
    JAVASCRIPT = "javascript"
    JSX = "jsx"


class SymbolKind(StrEnum):
    """Symbol kinds persisted in `code_symbols` (S5, D3).

    `project` and `file` are structural node kinds owned by the query layer;
    extractors emit `module` as the root symbol of every source file.
    """

    PROJECT = "project"
    FILE = "file"
    MODULE = "module"
    CLASS = "class"
    INTERFACE = "interface"
    FUNCTION = "function"
    METHOD = "method"
    PROPERTY = "property"
    VARIABLE = "variable"
    CONSTANT = "constant"
    TYPE_ALIAS = "type_alias"
    ENUM = "enum"


class EdgeKind(StrEnum):
    """Edge kinds named by S6."""

    CONTAINS = "CONTAINS"
    IMPORTS = "IMPORTS"
    EXPORTS = "EXPORTS"
    CALLS = "CALLS"
    REFERENCES = "REFERENCES"
    EXTENDS = "EXTENDS"
    IMPLEMENTS = "IMPLEMENTS"
    TYPE_OF = "TYPE_OF"
    RETURNS = "RETURNS"
    INSTANTIATES = "INSTANTIATES"
    OVERRIDES = "OVERRIDES"


# D3: V1 only produces these edges. TYPE_OF, RETURNS, INSTANTIATES and OVERRIDES
# are recorded as not implemented instead of being faked.
IMPLEMENTED_EDGE_KINDS: frozenset[EdgeKind] = frozenset(
    {
        EdgeKind.CONTAINS,
        EdgeKind.IMPORTS,
        EdgeKind.EXPORTS,
        EdgeKind.CALLS,
        EdgeKind.REFERENCES,
        EdgeKind.EXTENDS,
        EdgeKind.IMPLEMENTS,
    }
)


class ReferenceKind(StrEnum):
    """Reference kinds emitted by extractors and consumed by resolvers (S6)."""

    CALLS = "CALLS"
    IMPORTS = "IMPORTS"
    EXTENDS = "EXTENDS"
    IMPLEMENTS = "IMPLEMENTS"
    REFERENCES = "REFERENCES"
    EXPORTS = "EXPORTS"


class ResolutionConfidence(StrEnum):
    """Confidence of a reference resolution (S7).

    `RESOLVED_EXACT` binds through a direct definition in the same module/scope or a
    single explicit import/export binding (including aliases and relative paths).
    `RESOLVED_STATIC` resolves deterministically through at least one indirection:
    a barrel/re-export chain, a package re-export, or an inherited member lookup.
    """

    RESOLVED_EXACT = "RESOLVED_EXACT"
    RESOLVED_STATIC = "RESOLVED_STATIC"
    AMBIGUOUS = "AMBIGUOUS"
    UNRESOLVED = "UNRESOLVED"
    UNSUPPORTED_DYNAMIC = "UNSUPPORTED_DYNAMIC"


DEFINITIVE_CONFIDENCES: frozenset[ResolutionConfidence] = frozenset(
    {
        ResolutionConfidence.RESOLVED_EXACT,
        ResolutionConfidence.RESOLVED_STATIC,
    }
)


class ResolutionStrategy(StrEnum):
    """How a reference was resolved (S6 evidence strategy)."""

    # Declared structurally in the same file (CONTAINS, local export declarations).
    DECLARATION = "declaration"
    # Bound to a definition in the same module or lexical scope.
    LOCAL_DEFINITION = "local_definition"
    # Bound through an explicit import/export binding (path, alias, barrel, package).
    IMPORT_RESOLUTION = "import_resolution"
    # Bound through a statically known class, self/cls or base-class member lookup.
    MEMBER_LOOKUP = "member_lookup"
    # Name-only matching. Never valid for a resolved CALLS edge (S6).
    NAME_ONLY = "name_only"


class UnresolvedReason(StrEnum):
    """Deterministic reason codes for references that are not definitive edges (S7, D9)."""

    MODULE_NOT_FOUND = "module_not_found"
    NO_DEFINITION = "no_definition"
    MULTIPLE_CANDIDATES = "multiple_candidates"
    EXTERNAL_DEPENDENCY = "external_dependency"
    TSCONFIG_PATH = "tsconfig_path"
    DYNAMIC_DISPATCH = "dynamic_dispatch"
    UNSUPPORTED_SYNTAX = "unsupported_syntax"
    # A previously resolved target symbol disappeared during a later re-index.
    # Persistence converts the stale edge into this pending unresolved ref.
    TARGET_REMOVED = "target_removed"


# S4 MVP extension map. Keys are lowercase extensions including the leading dot.
EXTENSION_LANGUAGES: dict[str, Language] = {
    ".py": Language.PYTHON,
    ".pyi": Language.PYTHON,
    ".ts": Language.TYPESCRIPT,
    ".mts": Language.TYPESCRIPT,
    ".cts": Language.TYPESCRIPT,
    ".tsx": Language.TSX,
    ".js": Language.JAVASCRIPT,
    ".mjs": Language.JAVASCRIPT,
    ".cjs": Language.JAVASCRIPT,
    ".jsx": Language.JSX,
}


def language_for_path(path: str) -> Language | None:
    """Return the S4 language for a repository-relative path, or None if unsupported."""
    suffix = PurePosixPath(path).suffix.lower()
    return EXTENSION_LANGUAGES.get(suffix)
