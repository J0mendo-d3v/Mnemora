"""Domain tests for the code_intel context (S4-S7, D3, D4)."""

import hashlib

import pytest

from mnemora.code_intel import (
    DEFINITIVE_CONFIDENCES,
    EXTENSION_LANGUAGES,
    IMPLEMENTED_EDGE_KINDS,
    EdgeKind,
    ExtractedReference,
    ExtractedSymbol,
    ExtractionError,
    ExtractionResult,
    IndexedFile,
    IndexedSymbol,
    Language,
    ProjectIndex,
    ReferenceKind,
    ResolutionConfidence,
    ResolutionResult,
    ResolutionStrategy,
    ResolvedEdge,
    SourceSpan,
    SymbolKind,
    UnresolvedReason,
    UnresolvedReference,
    language_for_path,
    symbol_id,
)


def _span(start_line: int = 1, end_line: int = 1) -> SourceSpan:
    return SourceSpan(
        start_line=start_line,
        start_column=1,
        end_line=end_line,
        end_column=10,
    )


def _symbol(key: str = "k1", qualified: str = "app.models.User") -> ExtractedSymbol:
    return ExtractedSymbol(
        local_key=key,
        kind=SymbolKind.CLASS,
        name="User",
        qualified_name=qualified,
        span=_span(),
    )


def test_language_extension_mapping_covers_s4_mvp() -> None:
    expected = {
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
    assert expected == EXTENSION_LANGUAGES
    assert language_for_path("app/models.py") is Language.PYTHON
    assert language_for_path("src/types.d.ts") is Language.TYPESCRIPT
    assert language_for_path("src/App.TSX") is Language.TSX
    assert language_for_path("README.md") is None


def test_symbol_kinds_match_d3_v1_nodes() -> None:
    assert [kind.value for kind in SymbolKind] == [
        "project",
        "file",
        "module",
        "class",
        "interface",
        "function",
        "method",
        "property",
        "variable",
        "constant",
        "type_alias",
        "enum",
    ]
    assert "parameter" not in {kind.value for kind in SymbolKind}


def test_edge_kinds_match_s6_and_implemented_subset_matches_d3() -> None:
    assert [kind.value for kind in EdgeKind] == [
        "CONTAINS",
        "IMPORTS",
        "EXPORTS",
        "CALLS",
        "REFERENCES",
        "EXTENDS",
        "IMPLEMENTS",
        "TYPE_OF",
        "RETURNS",
        "INSTANTIATES",
        "OVERRIDES",
    ]
    assert {
        EdgeKind.CONTAINS,
        EdgeKind.IMPORTS,
        EdgeKind.EXPORTS,
        EdgeKind.CALLS,
        EdgeKind.EXTENDS,
        EdgeKind.IMPLEMENTS,
        EdgeKind.REFERENCES,
    } == IMPLEMENTED_EDGE_KINDS


def test_confidence_names_match_s7() -> None:
    assert [item.value for item in ResolutionConfidence] == [
        "RESOLVED_EXACT",
        "RESOLVED_STATIC",
        "AMBIGUOUS",
        "UNRESOLVED",
        "UNSUPPORTED_DYNAMIC",
    ]
    assert {
        ResolutionConfidence.RESOLVED_EXACT,
        ResolutionConfidence.RESOLVED_STATIC,
    } == DEFINITIVE_CONFIDENCES


def test_source_span_rejects_invalid_ranges() -> None:
    with pytest.raises(ValueError):
        SourceSpan(0, 1, 1, 2)
    with pytest.raises(ValueError):
        SourceSpan(2, 1, 1, 2)
    with pytest.raises(ValueError):
        SourceSpan(1, 5, 1, 5)
    with pytest.raises(ValueError):
        SourceSpan(1, 6, 1, 5)
    with pytest.raises(ValueError):
        SourceSpan(1, 0, 2, 1)
    assert SourceSpan(1, 1, 2, 1).end_line == 2


def test_symbol_id_is_deterministic_length_prefixed_sha256() -> None:
    digest = symbol_id(
        "tenant-1", "project-1", "app/models.py", SymbolKind.CLASS, "app.models.User"
    )
    expected = hashlib.sha256()
    for field in ("tenant-1", "project-1", "app/models.py", "class", "app.models.User"):
        payload = field.encode("utf-8")
        expected.update(len(payload).to_bytes(8, "big"))
        expected.update(payload)
    assert digest == expected.hexdigest()
    # A field boundary cannot be forged by shifting content between fields.
    assert symbol_id("ab", "c", "app/models.py", SymbolKind.CLASS, "X") != symbol_id(
        "a", "bc", "app/models.py", SymbolKind.CLASS, "X"
    )
    # Moving a file produces a different symbol id (D4 delete + add).
    moved = symbol_id("tenant-1", "project-1", "app/user.py", SymbolKind.CLASS, "app.models.User")
    assert moved != digest


def test_symbol_id_rejects_empty_fields_and_bad_paths() -> None:
    with pytest.raises(ValueError):
        symbol_id("", "project-1", "app/models.py", SymbolKind.CLASS, "X")
    with pytest.raises(ValueError):
        symbol_id("tenant-1", "project-1", "../app.py", SymbolKind.CLASS, "X")
    with pytest.raises(ValueError):
        symbol_id("tenant-1", "project-1", "app/models.py", SymbolKind.CLASS, "")


def test_extraction_result_validates_invariants() -> None:
    reference = ExtractedReference(
        kind=ReferenceKind.CALLS,
        source_key="k1",
        target="helper",
        span=_span(),
        evidence="python:call",
    )
    clean = ExtractionResult(
        relative_path="app/models.py",
        language=Language.PYTHON,
        symbols=(_symbol(),),
        references=(reference,),
    )
    assert clean.partial is False
    assert dict(reference.extra) == {}

    with pytest.raises(ValueError):
        ExtractionResult(relative_path="/abs.py", language=Language.PYTHON)
    with pytest.raises(ValueError):
        ExtractionResult(relative_path="app/models.py", language=Language.TYPESCRIPT)
    with pytest.raises(ValueError):
        ExtractionResult(
            relative_path="app/models.py",
            language=Language.PYTHON,
            symbols=(_symbol("a"), _symbol("a")),
        )
    with pytest.raises(ValueError):
        ExtractionResult(
            relative_path="app/models.py",
            language=Language.PYTHON,
            symbols=(_symbol("a"), _symbol("b")),
        )
    with pytest.raises(ValueError):
        ExtractionResult(
            relative_path="app/models.py",
            language=Language.PYTHON,
            symbols=(
                ExtractedSymbol(
                    "k", SymbolKind.CLASS, "U", "app.models.U", _span(), parent_key="missing"
                ),
            ),
        )
    with pytest.raises(ValueError):
        ExtractionResult(
            relative_path="app/models.py",
            language=Language.PYTHON,
            symbols=(_symbol(),),
            references=(
                ExtractedReference(
                    kind=ReferenceKind.CALLS,
                    source_key="missing",
                    target="x",
                    span=_span(),
                    evidence="python:call",
                ),
            ),
        )
    with pytest.raises(ValueError):
        ExtractionResult(
            relative_path="app/models.py",
            language=Language.PYTHON,
            symbols=(_symbol(),),
            errors=(ExtractionError("syntax error"),),
            partial=False,
        )
    with pytest.raises(ValueError):
        ExtractionResult(
            relative_path="app/models.py",
            language=Language.PYTHON,
            symbols=(_symbol(),),
            partial=True,
        )

    with pytest.raises(ValueError):
        ExtractionResult(
            relative_path="app/models.py",
            language=Language.PYTHON,
            unsupported_constructs=-1,
        )
    assert clean.unsupported_constructs == 0

    partial = ExtractionResult(
        relative_path="app/partial.py",
        language=Language.PYTHON,
        symbols=(_symbol(),),
        errors=(ExtractionError("syntax error", _span()),),
        partial=True,
    )
    assert partial.partial is True

    failed = ExtractionResult(
        relative_path="app/broken.py",
        language=Language.PYTHON,
        errors=(ExtractionError("syntax error"),),
    )
    assert failed.partial is False


def test_resolved_edge_validator_enforces_s6_and_s7() -> None:
    base = {
        "edge_kind": EdgeKind.CALLS,
        "source_symbol_id": "a",
        "target_symbol_id": "b",
        "confidence": ResolutionConfidence.RESOLVED_EXACT,
        "strategy": ResolutionStrategy.IMPORT_RESOLUTION,
        "evidence": "python:call",
        "reference_span": _span(),
    }
    assert ResolvedEdge(**base).target_symbol_id == "b"

    with pytest.raises(ValueError):
        ResolvedEdge(**{**base, "confidence": ResolutionConfidence.AMBIGUOUS})
    with pytest.raises(ValueError):
        ResolvedEdge(**{**base, "confidence": ResolutionConfidence.UNRESOLVED})
    with pytest.raises(ValueError):
        ResolvedEdge(**{**base, "confidence": ResolutionConfidence.UNSUPPORTED_DYNAMIC})
    with pytest.raises(ValueError):
        ResolvedEdge(**{**base, "strategy": ResolutionStrategy.NAME_ONLY})
    with pytest.raises(ValueError):
        ResolvedEdge(**{**base, "edge_kind": EdgeKind.TYPE_OF})
    with pytest.raises(ValueError):
        ResolvedEdge(**{**base, "evidence": ""})


def test_unresolved_reference_validator_enforces_s7_reasons() -> None:
    ambiguous = UnresolvedReference(
        reference_kind=ReferenceKind.CALLS,
        source_symbol_id="a",
        target="shared",
        confidence=ResolutionConfidence.AMBIGUOUS,
        reason=UnresolvedReason.MULTIPLE_CANDIDATES,
        strategy=ResolutionStrategy.NAME_ONLY,
        evidence="python:call",
        reference_span=_span(),
        candidates=("id-b", "id-c"),
    )
    assert ambiguous.candidates == ("id-b", "id-c")

    dynamic = UnresolvedReference(
        reference_kind=ReferenceKind.CALLS,
        source_symbol_id="a",
        target="getattr",
        confidence=ResolutionConfidence.UNSUPPORTED_DYNAMIC,
        reason=UnresolvedReason.DYNAMIC_DISPATCH,
        strategy=ResolutionStrategy.NAME_ONLY,
        evidence="python:call",
        reference_span=_span(),
    )
    assert dynamic.candidates == ()

    with pytest.raises(ValueError):
        UnresolvedReference(
            reference_kind=ReferenceKind.CALLS,
            source_symbol_id="a",
            target="x",
            confidence=ResolutionConfidence.RESOLVED_EXACT,
            reason=UnresolvedReason.NO_DEFINITION,
            strategy=ResolutionStrategy.NAME_ONLY,
            evidence="python:call",
            reference_span=_span(),
        )
    with pytest.raises(ValueError):
        UnresolvedReference(
            reference_kind=ReferenceKind.CALLS,
            source_symbol_id="a",
            target="x",
            confidence=ResolutionConfidence.AMBIGUOUS,
            reason=UnresolvedReason.MULTIPLE_CANDIDATES,
            strategy=ResolutionStrategy.NAME_ONLY,
            evidence="python:call",
            reference_span=_span(),
            candidates=("only-one",),
        )
    with pytest.raises(ValueError):
        UnresolvedReference(
            reference_kind=ReferenceKind.CALLS,
            source_symbol_id="a",
            target="x",
            confidence=ResolutionConfidence.UNRESOLVED,
            reason=UnresolvedReason.DYNAMIC_DISPATCH,
            strategy=ResolutionStrategy.NAME_ONLY,
            evidence="python:call",
            reference_span=_span(),
        )


def test_project_index_validates_files_and_symbols() -> None:
    files = (IndexedFile("app/models.py", Language.PYTHON),)
    symbol = IndexedSymbol("sig-1", "app/models.py", SymbolKind.CLASS, "User", "app.models.User")
    index = ProjectIndex("tenant-1", "project-1", files=files, symbols=(symbol,))
    assert index.symbols[0].symbol_id == "sig-1"

    with pytest.raises(ValueError):
        ProjectIndex("", "project-1")
    with pytest.raises(ValueError):
        ProjectIndex("tenant-1", "project-1", files=(files[0], files[0]))
    with pytest.raises(ValueError):
        ProjectIndex(
            "tenant-1",
            "project-1",
            files=files,
            symbols=(symbol, IndexedSymbol("sig-1", "app/models.py", SymbolKind.CLASS, "U", "U")),
        )
    with pytest.raises(ValueError):
        ProjectIndex(
            "tenant-1",
            "project-1",
            files=files,
            symbols=(IndexedSymbol("sig-2", "app/other.py", SymbolKind.CLASS, "O", "O"),),
        )
    with pytest.raises(ValueError):
        IndexedFile("app/models.py", Language.TYPESCRIPT)


def test_resolution_result_rejects_duplicate_edge_identity() -> None:
    edge = ResolvedEdge(
        edge_kind=EdgeKind.CALLS,
        source_symbol_id="a",
        target_symbol_id="b",
        confidence=ResolutionConfidence.RESOLVED_EXACT,
        strategy=ResolutionStrategy.LOCAL_DEFINITION,
        evidence="python:call",
        reference_span=_span(),
    )
    assert ResolutionResult(edges=(edge,)).edges == (edge,)
    with pytest.raises(ValueError):
        ResolutionResult(edges=(edge, edge))
