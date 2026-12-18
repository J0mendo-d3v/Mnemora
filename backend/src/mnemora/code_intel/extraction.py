"""Extraction entities: spans, symbols, references and per-file results (S3, S5, S6)."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

from mnemora.code_intel.kinds import (
    Language,
    ReferenceKind,
    SymbolKind,
    language_for_path,
)
from mnemora.code_intel.paths import validate_relative_path


@dataclass(frozen=True, slots=True)
class SourceSpan:
    """Inclusive-exclusive source range with 1-based lines and 1-based columns.

    Extractors convert tree-sitter's 0-based row/column positions into this
    user-facing convention. The span must cover at least one character.
    """

    start_line: int
    start_column: int
    end_line: int
    end_column: int

    def __post_init__(self) -> None:
        if self.start_line < 1 or self.end_line < 1:
            raise ValueError("line numbers are 1-based and must be >= 1")
        if self.start_column < 1 or self.end_column < 1:
            raise ValueError("column numbers are 1-based and must be >= 1")
        if self.end_line < self.start_line:
            raise ValueError("span end line must not precede start line")
        if self.end_line == self.start_line and self.end_column <= self.start_column:
            raise ValueError("span must cover at least one character")


@dataclass(frozen=True, slots=True)
class ExtractionError:
    """A parse or extraction error recorded for a file (S14)."""

    message: str
    span: SourceSpan | None = None

    def __post_init__(self) -> None:
        if not self.message:
            raise ValueError("error message must be non-empty")


@dataclass(frozen=True, slots=True)
class ExtractedSymbol:
    """A symbol found by an extractor in a single file (S5, D3)."""

    local_key: str
    kind: SymbolKind
    name: str
    qualified_name: str
    span: SourceSpan
    signature: str | None = None
    docstring: str | None = None
    parent_key: str | None = None
    exported: bool = False

    def __post_init__(self) -> None:
        if not self.local_key:
            raise ValueError("symbol local_key must be non-empty")
        if not self.name:
            raise ValueError("symbol name must be non-empty")
        if not self.qualified_name:
            raise ValueError("symbol qualified_name must be non-empty")
        if self.parent_key is not None and self.parent_key == self.local_key:
            raise ValueError("symbol parent_key must not reference itself")


@dataclass(frozen=True, slots=True)
class ExtractedReference:
    """A syntactic reference emitted by an extractor before resolution (S3, S6).

    `target` holds a name or a module specifier. `evidence` names the syntactic
    evidence (for example `python:call_expression`) and `extra` carries
    extractor-specific details such as an import alias.
    """

    kind: ReferenceKind
    source_key: str
    target: str
    span: SourceSpan
    evidence: str
    extra: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        if not self.source_key:
            raise ValueError("reference source_key must be non-empty")
        if not self.target:
            raise ValueError("reference target must be non-empty")
        if not self.evidence:
            raise ValueError("reference evidence must be non-empty")
        object.__setattr__(self, "extra", MappingProxyType(dict(self.extra)))
        for key, value in self.extra.items():
            if not key or not value:
                raise ValueError("reference extra keys and values must be non-empty")


@dataclass(frozen=True, slots=True)
class ExtractionResult:
    """All symbols and references extracted from one file (S3, S14)."""

    relative_path: str
    language: Language
    symbols: tuple[ExtractedSymbol, ...] = ()
    references: tuple[ExtractedReference, ...] = ()
    errors: tuple[ExtractionError, ...] = ()
    partial: bool = False
    duplicates_dropped: int = 0
    unsupported_constructs: int = 0

    def __post_init__(self) -> None:
        validate_relative_path(self.relative_path)
        if self.duplicates_dropped < 0:
            raise ValueError("duplicates_dropped must be non-negative")
        if self.unsupported_constructs < 0:
            raise ValueError("unsupported_constructs must be non-negative")
        expected_language = language_for_path(self.relative_path)
        if expected_language is None:
            raise ValueError(f"unsupported language extension for path {self.relative_path!r}")
        if expected_language is not self.language:
            raise ValueError(
                f"language {self.language.value!r} does not match path "
                f"{self.relative_path!r} ({expected_language.value})"
            )

        keys = [symbol.local_key for symbol in self.symbols]
        if len(set(keys)) != len(keys):
            raise ValueError("duplicate symbol local_key in extraction result")
        key_set = set(keys)
        identities = [(symbol.kind, symbol.qualified_name) for symbol in self.symbols]
        if len(set(identities)) != len(identities):
            raise ValueError("duplicate (kind, qualified_name) in extraction result")
        for symbol in self.symbols:
            if symbol.parent_key is not None and symbol.parent_key not in key_set:
                raise ValueError(
                    f"symbol {symbol.qualified_name!r} references unknown parent_key "
                    f"{symbol.parent_key!r}"
                )
        for reference in self.references:
            if reference.source_key not in key_set:
                raise ValueError(
                    f"reference {reference.target!r} references unknown source_key "
                    f"{reference.source_key!r}"
                )
        expected_partial = bool(self.errors) and bool(self.symbols)
        if self.partial != expected_partial:
            raise ValueError(
                "partial must be true exactly when errors exist and symbols were salvaged"
            )
