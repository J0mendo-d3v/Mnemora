"""Extraction entities: spans, symbols, references and per-file results (S3, S5, S6)."""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from types import MappingProxyType

from mnemora.code_intel.kinds import (
    Language,
    ReferenceKind,
    SymbolKind,
    language_for_path,
)
from mnemora.code_intel.paths import validate_relative_path

_BOM_BYTES = b"\xef\xbb\xbf"


def code_point_column(line: bytes, byte_column: int, *, first_line: bool = False) -> int:
    """Convert a 0-based UTF-8 byte offset on a line to a 1-based code-point column.

    A UTF-8 BOM at the start of the first line is not counted, so the first
    character after it is column 1; tabs count as one character.
    """
    if first_line and line.startswith(_BOM_BYTES):
        if byte_column <= len(_BOM_BYTES):
            return 1
        byte_column -= len(_BOM_BYTES)
        line = line[len(_BOM_BYTES) :]
    prefix = line[: max(0, byte_column)]
    return len(prefix.decode("utf-8", errors="ignore")) + 1


@dataclass(frozen=True, slots=True)
class SourceSpan:
    """Inclusive-exclusive source range with 1-based lines and 1-based columns.

    Columns are 1-based Unicode code points: extractors convert tree-sitter's
    0-based UTF-8 byte positions, a leading BOM is not counted on line 1, and a
    tab counts as one character. The span must cover at least one character.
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


RATIONALE_MARKERS: tuple[str, ...] = ("WHY", "DECISION", "NOTE")
MAX_RATIONALE_COMMENT_CHARS = 1000
_RATIONALE_RE = re.compile(r"^(WHY|DECISION|NOTE):\s*(.+)$", re.DOTALL)


@dataclass(frozen=True, slots=True)
class ExtractedComment:
    """One marked rationale comment extracted from a source file (S9)."""

    marker: str
    text: str
    qualified_name: str
    span: SourceSpan

    def __post_init__(self) -> None:
        if self.marker not in RATIONALE_MARKERS:
            raise ValueError(f"unsupported rationale marker {self.marker!r}")
        if not self.text or len(self.text) > MAX_RATIONALE_COMMENT_CHARS:
            raise ValueError("rationale comment text must be non-empty and bounded")
        if not self.text.startswith(f"{self.marker}:"):
            raise ValueError("rationale comment text must include its marker")


def _strip_comment_syntax(raw: str, language: "Language") -> str:
    text = raw.strip()
    lines: list[str] = []
    if language.value == "python":
        for line in text.splitlines():
            stripped = line.strip()
            while stripped.startswith("#"):
                stripped = stripped[1:].lstrip()
            if stripped:
                lines.append(stripped)
        return " ".join(" ".join(lines).split())
    if text.startswith("/*"):
        inner = text[2:]
        if inner.endswith("*/"):
            inner = inner[:-2]
        for line in inner.splitlines():
            stripped = line.strip()
            if stripped.startswith("*"):
                stripped = stripped[1:].lstrip()
            if stripped:
                lines.append(stripped)
    else:
        for line in text.splitlines():
            stripped = line.strip()
            while stripped.startswith("//"):
                stripped = stripped[2:].lstrip()
            if stripped:
                lines.append(stripped)
    return " ".join(" ".join(lines).split())


def _enclosing_qualified_name(symbols: Sequence[ExtractedSymbol], span: SourceSpan) -> str:
    matching = [
        symbol
        for symbol in symbols
        if symbol.span.start_line <= span.start_line <= symbol.span.end_line
    ]
    if not matching:
        return ""
    matching.sort(
        key=lambda symbol: (
            symbol.span.end_line - symbol.span.start_line,
            -symbol.span.start_line,
            symbol.span.start_column,
            symbol.qualified_name,
        )
    )
    return matching[0].qualified_name


def collect_rationale_comments(
    raw_comments: Sequence[tuple[str, SourceSpan]],
    *,
    language: "Language",
    symbols: Sequence[ExtractedSymbol],
) -> tuple[ExtractedComment, ...]:
    """Normalize and filter marked rationale comments, attaching their symbol."""
    comments: list[ExtractedComment] = []
    for raw, span in raw_comments:
        normalized = _strip_comment_syntax(raw, language)
        match = _RATIONALE_RE.match(normalized)
        if match is None:
            continue
        if len(normalized) > MAX_RATIONALE_COMMENT_CHARS:
            continue
        comments.append(
            ExtractedComment(
                marker=match.group(1),
                text=normalized,
                qualified_name=_enclosing_qualified_name(symbols, span),
                span=span,
            )
        )
    comments.sort(
        key=lambda comment: (
            comment.span.start_line,
            comment.span.start_column,
            comment.span.end_line,
            comment.span.end_column,
            comment.marker,
            comment.text,
        )
    )
    return tuple(comments)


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
    comments: tuple[ExtractedComment, ...] = ()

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
