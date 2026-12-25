"""TSX/TS extractor retry for the pinned grammar's `typeof import(...)` ambiguity (S3, S14)."""

from __future__ import annotations

import hashlib
import shutil
from pathlib import Path
from typing import Any

from code_index_support import (
    FixedClock,
    build_services,
    indexed_symbol_rows,
    open_database,
    register_project,
)
from mnemora.code_intel import Language, ReferenceKind, SymbolKind
from mnemora.infra.codeintel.typescript_extractor import TypeScriptExtractor

REPO_ROOT = Path(__file__).resolve().parents[2]
CORPUS_TYPESCRIPT_SRC = (
    Path(__file__).resolve().parent / "fixtures" / "code_corpus" / "typescript_project" / "src"
)
MINIMAL_CONSTRUCT = b"const a = await f<typeof import('x')>();\n"
BROKEN_TSX = b"export const A = () => <div>;\n"


def test_minimal_typed_import_construct_parses_clean_in_ts_and_tsx() -> None:
    extractor = TypeScriptExtractor()
    for relative_path in ("src/a.ts", "src/a.tsx"):
        result = extractor.extract(MINIMAL_CONSTRUCT, relative_path)

        assert result.errors == (), relative_path
        assert result.partial is False
        symbols = {symbol.qualified_name: symbol for symbol in result.symbols}
        assert set(symbols) == {"src/a", "src/a.a"}
        constant = symbols["src/a.a"]
        assert constant.kind is SymbolKind.CONSTANT
        assert constant.signature == "const a = await f<typeof import('x')>()"
        assert (constant.span.start_line, constant.span.start_column) == (1, 1)
        assert (constant.span.end_line, constant.span.end_column) == (1, 41)
        assert [(reference.kind, reference.target) for reference in result.references] == [
            (ReferenceKind.REFERENCES, "f")
        ]


def test_retry_reads_text_and_signatures_from_original_source_bytes() -> None:
    source = b"""\
/** Helper doc. */
export function helper(): number {
  return 1;
}

const literal = "typeof import('s1')";
// typeof import('c1')
const loader = async () => await f<typeof import('target')>();
const typed = f<typeof import('typed')>();

vi.mock('@/server/backend', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/server/backend')>();
  return { ...actual };
});

describe('widget', () => {
  it('renders', () => {
    expect(helper()).toBe(1);
  });
});
"""
    result = TypeScriptExtractor().extract(source, "src/widget.test.tsx")

    assert result.errors == ()
    assert result.partial is False
    symbols = {symbol.qualified_name: symbol for symbol in result.symbols}
    helper = symbols["src/widget.test.helper"]
    assert helper.kind is SymbolKind.FUNCTION
    assert helper.docstring == "Helper doc."
    assert helper.signature == "function helper(): number"
    assert symbols["src/widget.test.literal"].signature == "const literal = \"typeof import('s1')\""
    assert symbols["src/widget.test.loader"].signature == "const loader = async () =>"
    assert symbols["src/widget.test.typed"].signature == "const typed = f<typeof import('typed')>()"
    module_targets = {
        reference.target
        for reference in result.references
        if reference.source_key == "module:src/widget.test"
        and reference.kind is ReferenceKind.CALLS
    }
    assert {"describe", "it", "vi.mock"} <= module_targets


def test_mask_helper_leaves_strings_templates_and_comments_untouched() -> None:
    from mnemora.infra.codeintel.typescript_extractor import _mask_ambiguous_import_types

    source = b"""\
const code = await f<typeof import('target')>();
const single = "typeof import('s1')";
const other = 'typeof import("s2")';
const tpl = `typeof import('t1')`;
// typeof import('c1')
/* typeof import('c2') */
"""
    masked = _mask_ambiguous_import_types(source)

    assert len(masked) == len(source)
    assert masked != source
    assert masked.count(b"typeof aaaaaa(") == 1
    assert b"\"typeof import('s1')\"" in masked
    assert b"'typeof import(\"s2\")'" in masked
    assert b"`typeof import('t1')`" in masked
    assert b"// typeof import('c1')" in masked
    assert b"/* typeof import('c2') */" in masked


def test_construct_text_inside_string_and_comment_with_real_error_is_unchanged() -> None:
    source = (
        b"const text = \"typeof import('s1')\";\n"
        b"// typeof import('c1')\n"
        b"const tpl = `typeof import('t1')`;\n"
        b"export function broken(: void {\n"
        b"  return;\n"
        b"}\n"
    )
    result = TypeScriptExtractor().extract(source, "src/strings.ts")

    assert result.partial is True
    assert [error.message for error in result.errors] == ["typescript syntax error"]
    assert result.errors[0].span is not None
    assert (
        result.errors[0].span.start_line,
        result.errors[0].span.start_column,
        result.errors[0].span.end_line,
        result.errors[0].span.end_column,
    ) == (4, 1, 6, 2)
    assert [symbol.qualified_name for symbol in result.symbols] == [
        "src/strings",
        "src/strings.text",
        "src/strings.tpl",
    ]


def test_retry_only_parses_again_when_the_first_parse_has_errors(
    monkeypatch: Any,
) -> None:
    import mnemora.infra.codeintel.typescript_extractor as extractor_module

    calls: list[bytes] = []
    real_parse = extractor_module.parse

    def recording_parse(language: Language, source: bytes) -> Any:
        calls.append(source)
        return real_parse(language, source)

    monkeypatch.setattr(extractor_module, "parse", recording_parse)

    extractor = TypeScriptExtractor()
    extractor.extract(b"const a = 1;\n", "src/clean.ts")
    assert len(calls) == 1

    calls.clear()
    extractor.extract(MINIMAL_CONSTRUCT, "src/a.tsx")
    assert len(calls) == 2
    assert calls[0] == MINIMAL_CONSTRUCT
    assert len(calls[1]) == len(MINIMAL_CONSTRUCT)
    assert calls[1] != MINIMAL_CONSTRUCT


def test_truly_broken_tsx_file_still_reports_an_error() -> None:
    extractor = TypeScriptExtractor()
    broken = extractor.extract(BROKEN_TSX, "src/A.tsx")
    assert broken.partial is False
    assert [error.message for error in broken.errors] == ["typescript syntax error"]

    combined = extractor.extract(
        MINIMAL_CONSTRUCT + BROKEN_TSX,
        "src/Combined.tsx",
    )
    assert combined.partial is False
    assert [error.message for error in combined.errors] == ["typescript syntax error"]

    broken_with_construct = extractor.extract(
        MINIMAL_CONSTRUCT + b"export function broken(: void {\n  return;\n}\n",
        "src/Combined.ts",
    )
    assert broken_with_construct.partial is False
    assert [error.message for error in broken_with_construct.errors] == ["typescript syntax error"]
    assert broken_with_construct.errors[0].span is not None
    assert (
        broken_with_construct.errors[0].span.start_line,
        broken_with_construct.errors[0].span.start_column,
        broken_with_construct.errors[0].span.end_column,
    ) == (1, 37, 40)


def test_intentional_broken_fixtures_keep_reporting_errors() -> None:
    extractor = TypeScriptExtractor()
    broken = extractor.extract(
        (CORPUS_TYPESCRIPT_SRC / "broken.ts").read_bytes(),
        "src/broken.ts",
    )
    assert broken.partial is False
    assert [error.message for error in broken.errors] == ["typescript syntax error"]
    assert broken.symbols == ()

    partial = extractor.extract(
        (CORPUS_TYPESCRIPT_SRC / "partial.ts").read_bytes(),
        "src/partial.ts",
    )
    assert partial.partial is True
    assert [error.message for error in partial.errors] == ["typescript syntax error"]
    assert [symbol.qualified_name for symbol in partial.symbols] == [
        "src/partial",
        "src/partial.healthy",
    ]


def test_real_failing_files_index_as_indexed_with_symbols_and_test_blocks(
    tmp_path: Path,
) -> None:
    scratch_repo = tmp_path / "repo"
    real_files = (
        "apps/web/src/app/page.test.tsx",
        "integrations/pi-adapter/test/human-credential.test.ts",
    )
    source_bytes: dict[str, bytes] = {}
    for relative_path in real_files:
        original = REPO_ROOT / relative_path
        destination = scratch_repo / relative_path
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(original, destination)
        source_bytes[relative_path] = original.read_bytes()

    registered = register_project(
        scratch_repo,
        project_id="tsx-retry",
        languages=(Language.TYPESCRIPT, Language.TSX),
    )
    connection = open_database(tmp_path / "index.db")
    try:
        indexer, _ = build_services(connection, clock=FixedClock())
        result = indexer.index(registered)
    finally:
        connection.close()

    assert result.status == "SUCCEEDED"
    assert result.counts.errors == 0
    assert result.counts.discovered == len(real_files)

    connection = open_database(tmp_path / "index.db")
    try:
        files = {
            str(row["relative_path"]): (
                str(row["status"]),
                row["error"],
                int(row["size"]),
                str(row["sha256"]),
            )
            for row in connection.execute(
                "SELECT relative_path, status, error, size, sha256 FROM code_files"
            ).fetchall()
        }
        for relative_path, original_bytes in source_bytes.items():
            status, error, size, sha256 = files[relative_path]
            assert status == "INDEXED", (relative_path, status, error)
            assert error is None
            assert size == len(original_bytes)
            assert sha256 == hashlib.sha256(original_bytes).hexdigest()

        symbols = indexed_symbol_rows(connection)
        by_file: dict[str, set[tuple[str, str]]] = {}
        for symbol in symbols:
            by_file.setdefault(str(symbol["file"]), set()).add(
                (str(symbol["kind"]), str(symbol["qualified_name"]))
            )
        assert by_file["apps/web/src/app/page.test.tsx"] >= {
            ("module", "apps/web/src/app/page.test"),
            ("constant", "apps/web/src/app/page.test.mocks"),
            ("function", "apps/web/src/app/page.test.degradedError"),
        }
        assert by_file["integrations/pi-adapter/test/human-credential.test.ts"] >= {
            ("module", "integrations/pi-adapter/test/human-credential.test"),
            ("constant", "integrations/pi-adapter/test/human-credential.test.HUMAN_TOKEN"),
            ("constant", "integrations/pi-adapter/test/human-credential.test.API_TOKEN"),
            ("constant", "integrations/pi-adapter/test/human-credential.test.readPaths"),
            ("constant", "integrations/pi-adapter/test/human-credential.test.scratchDirs"),
            ("function", "integrations/pi-adapter/test/human-credential.test.dataDir"),
            ("function", "integrations/pi-adapter/test/human-credential.test.databaseEnv"),
        }

        unresolved: dict[str, set[str]] = {}
        for row in connection.execute(
            """
            SELECT s.file_path AS file_path, u.name AS name
            FROM code_unresolved_refs u
            JOIN code_symbols s ON s.id = u.source_symbol_id
            """
        ).fetchall():
            unresolved.setdefault(str(row["file_path"]), set()).add(str(row["name"]))
        assert {"describe", "it", "beforeEach", "vi.mock"} <= unresolved[
            "apps/web/src/app/page.test.tsx"
        ]
        assert {"describe", "it", "afterEach", "vi.mock"} <= unresolved[
            "integrations/pi-adapter/test/human-credential.test.ts"
        ]
    finally:
        connection.close()
