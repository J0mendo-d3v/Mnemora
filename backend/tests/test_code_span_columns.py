"""Span column semantics: 1-based code-point columns, BOM and CRLF (S14)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from code_index_support import FixedClock, build_services, open_database, register_project
from mnemora.code_intel import ExtractedSymbol, ExtractionResult
from mnemora.code_intel.kinds import Language, ReferenceKind
from mnemora.infra.codeintel.python_extractor import PythonExtractor
from mnemora.infra.codeintel.typescript_extractor import TypeScriptExtractor


def _by_qualified(result: ExtractionResult) -> dict[str, ExtractedSymbol]:
    return {symbol.qualified_name: symbol for symbol in result.symbols}


def _assert_spans_within_lines(result: ExtractionResult, source: bytes) -> None:
    lines = source.decode("utf-8").split("\n")
    for item in [*result.symbols, *result.references]:
        span = item.span
        assert 1 <= span.start_line <= span.end_line <= len(lines)
        assert 1 <= span.start_column <= len(lines[span.start_line - 1]) + 1
        assert 1 <= span.end_column <= len(lines[span.end_line - 1]) + 1
        if span.start_line == span.end_line:
            assert span.end_column > span.start_column


def test_python_columns_are_code_points_with_unicode_before_and_after_symbols() -> None:
    source = (
        'primero = "café 漢字 😀"; segundo = "ñandú 😀"\n'
        "\n"
        "def saluda(nombre: str) -> str:\n"
        '    return "é" + helper("漢字 😀")\n'
    ).encode()
    result = PythonExtractor().extract(source, "pkg/unicode.py")
    lines = source.decode().split("\n")
    assert result.errors == ()

    by_name = _by_qualified(result)
    segundo = by_name["pkg.unicode.segundo"]
    assert segundo.span.start_line == 1
    assert segundo.span.start_column == lines[0].index("segundo") + 1
    assert segundo.span.end_column == len(lines[0]) + 1

    saluda = by_name["pkg.unicode.saluda"]
    assert saluda.span.start_line == 3
    assert saluda.span.start_column == 1
    assert saluda.span.end_line == 4
    assert saluda.span.end_column == len(lines[3]) + 1

    calls = [
        reference
        for reference in result.references
        if reference.kind is ReferenceKind.CALLS and reference.target == "helper"
    ]
    assert len(calls) == 1
    assert calls[0].span.start_line == 4
    assert calls[0].span.start_column == lines[3].index("helper") + 1
    assert calls[0].span.end_column == len(lines[3]) + 1
    _assert_spans_within_lines(result, source)


def test_typescript_and_tsx_columns_are_code_points_with_unicode_before_and_after() -> None:
    source = (
        'const primero = "café 漢字 😀"; const segundo = (): string => "ñandú 😀";\n'
    ).encode()
    lines = source.decode().split("\n")
    for relative_path, expected_prefix in (
        ("src/unicode.ts", "src/unicode"),
        ("src/unicode.tsx", "src/unicode"),
    ):
        result = TypeScriptExtractor().extract(source, relative_path)
        assert result.errors == ()
        by_name = _by_qualified(result)
        segundo = by_name[f"{expected_prefix}.segundo"]
        assert segundo.span.start_line == 1
        assert segundo.span.start_column == lines[0].index("const segundo") + 1
        assert segundo.span.end_column == len(lines[0]) + 1
        assert by_name[f"{expected_prefix}.primero"].span.start_column == 1
        _assert_spans_within_lines(result, source)


def test_python_multiline_decorated_symbol_with_unicode_middle_lines() -> None:
    source = (
        '@etiqueta("café 漢字 😀")\n'
        "def saluda(nombre: str) -> str:\n"
        '    mensaje = f"¡Hola {nombre}! 漢字 😀"\n'
        '    return "é" + helper(mensaje + "😀")\n'
    ).encode()
    result = PythonExtractor().extract(source, "pkg/decorado.py")
    lines = source.decode().split("\n")
    assert result.errors == ()

    by_name = _by_qualified(result)
    saluda = by_name["pkg.decorado.saluda"]
    assert saluda.span.start_line == 1
    assert saluda.span.start_column == 1
    assert saluda.span.end_line == 4
    assert saluda.span.end_column == len(lines[3]) + 1

    calls = [
        reference
        for reference in result.references
        if reference.kind is ReferenceKind.CALLS and reference.target == "helper"
    ]
    assert len(calls) == 1
    assert calls[0].span.start_column == lines[3].index("helper") + 1
    assert calls[0].span.end_column == len(lines[3]) + 1
    assert lines[2].index("¡Hola") > 0
    _assert_spans_within_lines(result, source)


def test_typescript_multiline_symbol_with_unicode_middle_lines() -> None:
    source = (
        "/** Saluda con acentos café 漢字 😀. */\n"
        "export function saluda(nombre: string): string {\n"
        "  const mensaje = `¡Hola ${nombre}! café 漢字 😀`;\n"
        '  return "é" + helper(mensaje + "😀");\n'
        "}\n"
    ).encode()
    result = TypeScriptExtractor().extract(source, "src/decorado.tsx")
    lines = source.decode().split("\n")
    assert result.errors == ()

    by_name = _by_qualified(result)
    saluda = by_name["src/decorado.saluda"]
    assert saluda.span.start_line == 2
    assert saluda.span.start_column == 1
    assert saluda.span.end_line == 5
    assert saluda.span.end_column == len(lines[4]) + 1

    calls = [
        reference
        for reference in result.references
        if reference.kind is ReferenceKind.CALLS and reference.target == "helper"
    ]
    assert len(calls) == 1
    assert calls[0].span.start_line == 4
    assert calls[0].span.start_column == lines[3].index("helper") + 1
    assert calls[0].span.end_column == lines[3].index(";") + 1
    _assert_spans_within_lines(result, source)


def test_python_and_typescript_crlf_columns_use_code_points() -> None:
    python_source = (
        'primero = "café 漢字 😀"; segundo = "ñ"\r\n'
        "def saluda():\r\n"
        '    return "é" + helper("漢字 😀")\r\n'
    ).encode()
    python_lines = python_source.decode().split("\n")
    python_result = PythonExtractor().extract(python_source, "pkg/crlf.py")
    assert python_result.errors == ()
    python_by_name = _by_qualified(python_result)
    segundo = python_by_name["pkg.crlf.segundo"]
    assert segundo.span.start_line == 1
    assert segundo.span.start_column == python_lines[0].index("segundo") + 1
    assert segundo.span.end_column == (python_lines[0].index("segundo") + len('segundo = "ñ"') + 1)
    saluda = python_by_name["pkg.crlf.saluda"]
    assert saluda.span.end_line == 3
    assert saluda.span.end_column == python_lines[2].index("\r") + 1
    python_call = next(
        reference
        for reference in python_result.references
        if reference.kind is ReferenceKind.CALLS and reference.target == "helper"
    )
    assert python_call.span.start_column == python_lines[2].index("helper") + 1
    assert python_call.span.end_column == python_lines[2].index("\r") + 1
    _assert_spans_within_lines(python_result, python_source)

    ts_source = (
        'const primero = "café 漢字 😀"; function segundo(): string { return "ñ"; }\r\n'
        "function tercera(): string {\r\n"
        '  return "é" + helper("漢字 😀");\r\n'
        "}\r\n"
    ).encode()
    ts_lines = ts_source.decode().split("\n")
    ts_result = TypeScriptExtractor().extract(ts_source, "src/crlf.ts")
    assert ts_result.errors == ()
    ts_by_name = _by_qualified(ts_result)
    ts_segundo = ts_by_name["src/crlf.segundo"]
    assert ts_segundo.span.start_line == 1
    assert ts_segundo.span.start_column == ts_lines[0].index("function segundo") + 1
    assert ts_segundo.span.end_column == ts_lines[0].index("\r") + 1
    ts_tercera = ts_by_name["src/crlf.tercera"]
    assert ts_tercera.span.end_line == 4
    assert ts_tercera.span.end_column == ts_lines[3].index("\r") + 1
    ts_call = next(
        reference
        for reference in ts_result.references
        if reference.kind is ReferenceKind.CALLS and reference.target == "helper"
    )
    assert ts_call.span.start_line == 3
    assert ts_call.span.start_column == ts_lines[2].index("helper") + 1
    assert ts_call.span.end_column == ts_lines[2].index(";") + 1
    _assert_spans_within_lines(ts_result, ts_source)


def test_python_and_typescript_bom_is_not_counted_in_line_one_columns() -> None:
    python_source = "\ufeffdef saluda(): return 'café 漢字 😀'\n".encode()
    python_lines = python_source.decode().split("\n")
    python_first = python_lines[0].removeprefix("\ufeff")
    python_result = PythonExtractor().extract(python_source, "pkg/bom.py")
    assert python_result.errors == ()
    python_by_name = _by_qualified(python_result)
    assert python_by_name["pkg.bom"].span.start_column == 1
    python_saluda = python_by_name["pkg.bom.saluda"]
    assert python_saluda.span.start_line == 1
    assert python_saluda.span.start_column == 1
    assert python_saluda.span.end_line == 1
    assert python_saluda.span.end_column == len(python_first) + 1
    _assert_spans_within_lines(python_result, python_source)

    ts_source = "\ufeffexport function saluda(): string { return 'café 漢字 😀'; }\n".encode()
    ts_lines = ts_source.decode().split("\n")
    ts_first = ts_lines[0].removeprefix("\ufeff")
    ts_result = TypeScriptExtractor().extract(ts_source, "src/bom.ts")
    assert ts_result.errors == ()
    ts_by_name = _by_qualified(ts_result)
    assert ts_by_name["src/bom"].span.start_column == 1
    ts_saluda = ts_by_name["src/bom.saluda"]
    assert ts_saluda.span.start_line == 1
    assert ts_saluda.span.start_column == 1
    assert ts_saluda.span.end_line == 1
    assert ts_saluda.span.end_column == len(ts_first) + 1
    _assert_spans_within_lines(ts_result, ts_source)


def test_python_and_typescript_tabs_count_as_one_column() -> None:
    python_source = ('class Caja:\n\tdef saluda(self):\n\t\treturn "café 漢字 😀"\n').encode()
    python_lines = python_source.decode().split("\n")
    python_result = PythonExtractor().extract(python_source, "pkg/tabs.py")
    assert python_result.errors == ()
    python_by_name = _by_qualified(python_result)
    assert python_by_name["pkg.tabs.Caja"].span.start_column == 1
    python_method = python_by_name["pkg.tabs.Caja.saluda"]
    assert python_method.span.start_line == 2
    assert python_method.span.start_column == 2
    assert python_method.span.end_line == 3
    assert python_method.span.end_column == len(python_lines[2]) + 1
    _assert_spans_within_lines(python_result, python_source)

    ts_source = (
        'class Caja {\n\tmetodo(): string {\n\t\treturn "café 漢字 😀";\n\t}\n}\n'
    ).encode()
    ts_lines = ts_source.decode().split("\n")
    ts_result = TypeScriptExtractor().extract(ts_source, "src/tabs.tsx")
    assert ts_result.errors == ()
    ts_by_name = _by_qualified(ts_result)
    ts_method = ts_by_name["src/tabs.Caja.metodo"]
    assert ts_method.span.start_line == 2
    assert ts_method.span.start_column == 2
    assert ts_method.span.end_line == 4
    assert ts_method.span.end_column == len(ts_lines[3]) + 1
    _assert_spans_within_lines(ts_result, ts_source)


def _assert_index_spans_within_lines(connection: sqlite3.Connection, root: Path) -> None:
    lines_by_file: dict[str, list[str]] = {}

    def lines_for(file_path: str) -> list[str]:
        if file_path not in lines_by_file:
            lines_by_file[file_path] = (root / file_path).read_bytes().decode("utf-8").split("\n")
        return lines_by_file[file_path]

    symbol_rows = connection.execute(
        "SELECT file_path, start_line, start_column, end_line, end_column FROM code_symbols"
    ).fetchall()
    edge_rows = connection.execute(
        "SELECT s.file_path, e.ref_start_line, e.ref_start_column, "
        "e.ref_end_line, e.ref_end_column FROM code_edges e "
        "JOIN code_symbols s ON s.id = e.source_symbol_id"
    ).fetchall()
    unresolved_rows = connection.execute(
        "SELECT s.file_path, u.ref_start_line, u.ref_start_column, "
        "u.ref_end_line, u.ref_end_column FROM code_unresolved_refs u "
        "JOIN code_symbols s ON s.id = u.source_symbol_id"
    ).fetchall()
    for row in [*symbol_rows, *edge_rows, *unresolved_rows]:
        file_path = str(row[0])
        start_line, start_column, end_line, end_column = (int(value) for value in row[1:])
        lines = lines_for(file_path)
        assert 1 <= start_line <= end_line <= len(lines), (
            file_path,
            start_line,
            end_line,
            len(lines),
        )
        assert 1 <= start_column <= len(lines[start_line - 1]) + 1, (
            file_path,
            start_line,
            start_column,
            len(lines[start_line - 1]),
        )
        assert 1 <= end_column <= len(lines[end_line - 1]) + 1, (
            file_path,
            end_line,
            end_column,
            len(lines[end_line - 1]),
        )
        if start_line == end_line:
            assert end_column > start_column


def test_indexed_unicode_files_store_code_point_columns_within_line_bounds(
    tmp_path: Path,
) -> None:
    root = tmp_path / "repo"
    (root / "pkg").mkdir(parents=True)
    (root / "src").mkdir(parents=True)
    python_unicode = (
        'primero = "café 漢字 😀"; segundo = "ñandú 😀"\n'
        "\n"
        "def saluda(nombre: str) -> str:\n"
        '    return "é" + helper("漢字 😀")\n'
    ).encode()
    python_crlf = (
        '@etiqueta("café 漢字 😀")\r\ndef despedida():\r\n\treturn "é" + helper("漢字 😀")\r\n'
    ).encode()
    (root / "pkg" / "unicode.py").write_bytes(python_unicode)
    (root / "pkg" / "crlf.py").write_bytes(python_crlf)
    (root / "src" / "bom.ts").write_bytes(
        "\ufeffexport function saluda(): string { return 'café 漢字 😀'; }\n".encode()
    )
    (root / "src" / "tabs.tsx").write_bytes(
        (
            'class Caja {\n\tmetodo(): string {\n\t\treturn "é" + helper("café 漢字 😀");\n\t}\n}\n'
        ).encode()
    )

    registered = register_project(
        root,
        project_id="unicode-columns",
        languages=(Language.PYTHON, Language.TYPESCRIPT, Language.TSX),
    )
    connection = open_database(tmp_path / "unicode.db")
    try:
        indexer, _ = build_services(connection, clock=FixedClock())
        result = indexer.index(registered)
        assert result.status == "SUCCEEDED"
        _assert_index_spans_within_lines(connection, root)

        unicode_lines = python_unicode.decode("utf-8").split("\n")
        segundo = connection.execute(
            "SELECT start_column, end_column FROM code_symbols "
            "WHERE qualified_name = 'pkg.unicode.segundo'"
        ).fetchone()
        assert segundo is not None
        assert int(segundo["start_column"]) == unicode_lines[0].index("segundo") + 1
        assert int(segundo["end_column"]) == len(unicode_lines[0]) + 1

        bom_symbol = connection.execute(
            "SELECT start_column FROM code_symbols WHERE qualified_name = 'src/bom.saluda'"
        ).fetchone()
        assert bom_symbol is not None
        assert int(bom_symbol["start_column"]) == 1
    finally:
        connection.close()
