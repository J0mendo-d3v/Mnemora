"""TypeScript/TSX/JavaScript/JSX extractor tests (S3, S6, S7, S14, D3, D4, D9)."""

from pathlib import Path
from typing import Any

from code_corpus_support import expected_manifest, materialize_project
from mnemora.code_intel import (
    EXTENSION_LANGUAGES,
    Language,
    ReferenceKind,
    SymbolKind,
)
from mnemora.infra.codeintel.typescript_extractor import TypeScriptExtractor


def _source_files(project_root: Path, skipped: set[str]) -> list[Path]:
    files: list[Path] = []
    for path in sorted(project_root.rglob("*")):
        if path.is_symlink() or not path.is_file():
            continue
        relative = path.relative_to(project_root).as_posix()
        if relative in skipped:
            continue
        parts = relative.split("/")
        if any(part in (".git", ".venv", "node_modules") for part in parts):
            continue
        if path.suffix.lower() in EXTENSION_LANGUAGES:
            files.append(path)
    return files


def _actual_symbols(extractions: list[Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for result in extractions:
        local_to_qualified = {symbol.local_key: symbol.qualified_name for symbol in result.symbols}
        for symbol in result.symbols:
            parent = (
                local_to_qualified[symbol.parent_key] if symbol.parent_key is not None else None
            )
            rows.append(
                {
                    "kind": symbol.kind.value,
                    "qualified_name": symbol.qualified_name,
                    "name": symbol.name,
                    "file": result.relative_path,
                    "start_line": symbol.span.start_line,
                    "parent": parent,
                }
            )
    return rows


def _symbol_key(row: dict[str, Any]) -> tuple[Any, ...]:
    return (
        row["file"],
        row["kind"],
        row["qualified_name"],
        row["name"],
        row["start_line"],
        row["parent"],
    )


def test_corpus_symbols_match_manifest(tmp_path: Path) -> None:
    manifest = expected_manifest("typescript_project")
    project_root = materialize_project("typescript_project", tmp_path)
    skipped = {entry["file"] for entry in manifest["skipped"]}
    extractor = TypeScriptExtractor()
    extractions = []
    for path in _source_files(project_root, skipped):
        relative = path.relative_to(project_root).as_posix()
        source = path.read_bytes()
        extraction = extractor.extract(source, relative)
        assert extractor.extract(source, relative) == extraction
        extractions.append(extraction)

    actual = sorted(_actual_symbols(extractions), key=_symbol_key)
    expected = sorted(manifest["symbols"], key=_symbol_key)
    assert actual == expected

    actual_errors = sorted(
        (
            result.relative_path,
            "PARTIAL" if result.partial else "PARSE_ERROR",
        )
        for result in extractions
        if result.errors
    )
    expected_errors = sorted((entry["file"], entry["status"]) for entry in manifest["errors"])
    assert actual_errors == expected_errors


def test_syntax_error_keeps_earlier_symbols_and_never_raises() -> None:
    extractor = TypeScriptExtractor()
    partial_source = (
        b"export function healthy(): number {\n"
        b"  return 1;\n"
        b"}\n"
        b"\n"
        b"export function damaged(: number {\n"
        b"  return 2;\n"
        b"}\n"
    )
    partial = extractor.extract(partial_source, "src/partial.ts")
    assert partial.partial is True
    assert partial.errors
    assert [(symbol.kind, symbol.qualified_name) for symbol in partial.symbols] == [
        (SymbolKind.MODULE, "src/partial"),
        (SymbolKind.FUNCTION, "src/partial.healthy"),
    ]

    broken = extractor.extract(b"export function broken(: void {\n  return;\n}\n", "src/broken.ts")
    assert broken.partial is False
    assert broken.errors
    assert broken.symbols == ()
    assert broken.references == ()


def test_export_import_and_dynamic_extraction_forms() -> None:
    source = b"""\
import defaultThing, { a as b } from './a';
import * as ns from './ns';
import './side';
import type { Ty } from './types';

export function f(): void {}

export { f as g };
export * from './star';
export { f as h } from './other';
const load = () => import('./dyn');
"""
    # `load` is a local constant at module level; the arrow body holds the dynamic import.
    result = TypeScriptExtractor().extract(source, "src/forms.ts")

    exports = [ref for ref in result.references if ref.kind is ReferenceKind.EXPORTS]
    assert {ref.target for ref in exports} == {"f", "./star", "./other"}
    assert not any(
        ref.kind is ReferenceKind.IMPORTS and ref.target == "./other" for ref in result.references
    )
    imports = [ref for ref in result.references if ref.kind is ReferenceKind.IMPORTS]
    assert {ref.target for ref in imports} == {"./a", "./ns", "./side", "./types"}
    assert all(ref.target != "./star" for ref in imports)

    dynamic_calls = [
        ref
        for ref in result.references
        if ref.kind is ReferenceKind.CALLS and ref.target == "import"
    ]
    assert len(dynamic_calls) == 1
    assert dynamic_calls[0].extra.get("dynamic") == "true"


def test_tsx_jsx_and_docs_are_extracted_without_tag_references() -> None:
    source = b"""\
/** Props for {@link Widget}. */
export interface Props {
  label: string;
}

/** Render a label. */
export function Widget(props: Props) {
  return <section title='x'><span>{props.label}</span></section>;
}
"""
    result = TypeScriptExtractor().extract(source, "src/widget.tsx")
    by_qualified = {symbol.qualified_name: symbol for symbol in result.symbols}
    assert by_qualified["src/widget"].kind is SymbolKind.MODULE
    assert by_qualified["src/widget.Props"].docstring == "Props for {@link Widget}."
    assert by_qualified["src/widget.Widget"].docstring == "Render a label."
    assert by_qualified["src/widget.Widget"].signature is not None
    assert "function Widget" in by_qualified["src/widget.Widget"].signature
    assert result.errors == ()
    assert [ref for ref in result.references if ref.kind is ReferenceKind.REFERENCES] == []
    assert result.language is Language.TSX


def test_nested_function_declarations_are_extracted_under_enclosing_function() -> None:
    source = b"""\
export function createCodeIndexController(deps: Deps): Controller {
  async function registerRoot(root: string): Promise<boolean> {
    return deps.register(root);
  }
  const retryPending = async (root: string): Promise<void> => {
    await registerRoot(root);
  };
  return { retryPending };
}
"""
    result = TypeScriptExtractor().extract(source, "src/index.ts")
    by_qualified = {symbol.qualified_name: symbol for symbol in result.symbols}
    assert "src/index.createCodeIndexController.registerRoot" in by_qualified
    register = by_qualified["src/index.createCodeIndexController.registerRoot"]
    assert register.kind is SymbolKind.FUNCTION
    parent = next(symbol for symbol in result.symbols if symbol.local_key == register.parent_key)
    assert parent.qualified_name == "src/index.createCodeIndexController"
    assert register.span.start_line == 2
    assert result.errors == ()
