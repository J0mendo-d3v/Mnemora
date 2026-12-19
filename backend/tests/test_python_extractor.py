"""Python extractor tests: corpus manifest equality and focused AST cases (S3, S6, S14)."""

from pathlib import Path

from code_corpus_support import expected_manifest, materialize_project
from mnemora.code_intel import ExtractionResult, ReferenceKind, SymbolKind
from mnemora.infra.codeintel.python_extractor import PythonExtractor


def _source_files(project_root: Path) -> list[Path]:
    files: list[Path] = []
    for path in sorted(project_root.rglob("*.py")):
        if path.is_symlink() or not path.is_file():
            continue
        relative = path.relative_to(project_root).as_posix()
        if ".venv" in relative.split("/"):
            continue
        files.append(path)
    return files


def _extract_corpus(tmp_path: Path) -> tuple[dict[str, object], dict[str, ExtractionResult]]:
    manifest = expected_manifest("python_project")
    project_root = materialize_project("python_project", tmp_path)
    extractor = PythonExtractor()
    results: dict[str, ExtractionResult] = {}
    for path in _source_files(project_root):
        relative = path.relative_to(project_root).as_posix()
        results[relative] = extractor.extract(path.read_bytes(), relative)
    return manifest, results


def test_corpus_extraction_matches_expected_manifest(tmp_path: Path) -> None:
    manifest, results = _extract_corpus(tmp_path)
    observed_symbols: set[tuple[object, ...]] = set()
    for relative, result in results.items():
        assert result.language.value == "python"
        assert result.relative_path == relative
        keys = {symbol.local_key: symbol.qualified_name for symbol in result.symbols}
        for symbol in result.symbols:
            parent = keys[symbol.parent_key] if symbol.parent_key is not None else None
            observed_symbols.add(
                (
                    symbol.kind.value,
                    symbol.qualified_name,
                    symbol.name,
                    relative,
                    symbol.span.start_line,
                    parent,
                )
            )
    expected_symbols = {
        (
            symbol["kind"],
            symbol["qualified_name"],
            symbol["name"],
            symbol["file"],
            symbol["start_line"],
            symbol["parent"],
        )
        for symbol in manifest["symbols"]
    }
    assert observed_symbols == expected_symbols
    assert len(observed_symbols) == len(manifest["symbols"])

    error_status = {entry["file"]: entry["status"] for entry in manifest["errors"]}
    for relative, result in results.items():
        if relative in error_status:
            assert result.errors, f"{relative} must report parse errors"
            assert result.partial is (error_status[relative] == "PARTIAL")
        else:
            assert not result.errors, f"{relative} parsed cleanly"
            assert result.partial is False


def test_syntax_error_mid_file_keeps_clean_symbols() -> None:
    source = (
        '"""Doc."""\n'
        "\n"
        "def first() -> int:\n"
        '    """First."""\n'
        "    return 1\n"
        "\n"
        "\n"
        "def broken(:\n"
        "    return 2\n"
        "\n"
        "\n"
        "def afterward() -> int:\n"
        '    """After."""\n'
        "    return 3\n"
    )
    result = PythonExtractor().extract(source.encode(), "pkg/mod.py")
    assert result.partial is True
    assert result.errors
    names = [symbol.qualified_name for symbol in result.symbols]
    assert names == ["pkg.mod", "pkg.mod.first", "pkg.mod.afterward"]
    assert all(symbol.name != "broken" for symbol in result.symbols)


def test_file_with_no_salvaged_symbols_reports_parse_error_only() -> None:
    source = '"""Broken."""\n\n\ndef broken(:\n    return 1\n'
    result = PythonExtractor().extract(source.encode(), "pkg/broken.py")
    assert result.errors
    assert result.partial is False
    assert result.symbols == ()


def test_symbol_kinds_nested_classes_spans_signatures_and_docstrings() -> None:
    source = (
        '"""Module doc."""\n'
        "LIMIT = 1\n"
        "lower = 2\n"
        "type Alias = int\n"
        "\n"
        "\n"
        "class Proto(Protocol):\n"
        "    def go(self) -> None:\n"
        "        return None\n"
        "\n"
        "\n"
        "class Kind(Enum):\n"
        '    A = "a"\n'
        "\n"
        "\n"
        "class Outer:\n"
        "    class Inner:\n"
        "        @property\n"
        "        def value(self) -> int:\n"
        '            """Value doc."""\n'
        "            return 1\n"
        "\n"
        "    @decorator\n"
        "    async def run(self) -> None:\n"
        '        """Run doc."""\n'
        "        return None\n"
    )
    lines = source.splitlines()
    result = PythonExtractor().extract(source.encode(), "src/pkg/mod.py")
    by_name = {symbol.qualified_name: symbol for symbol in result.symbols}
    assert {
        qname: (symbol.kind.value, symbol.span.start_line) for qname, symbol in by_name.items()
    } == {
        "pkg.mod": ("module", 1),
        "pkg.mod.LIMIT": ("constant", 2),
        "pkg.mod.lower": ("variable", 3),
        "pkg.mod.Alias": ("type_alias", 4),
        "pkg.mod.Proto": ("interface", 7),
        "pkg.mod.Proto.go": ("method", 8),
        "pkg.mod.Kind": ("enum", 12),
        "pkg.mod.Outer": ("class", 16),
        "pkg.mod.Outer.Inner": ("class", 17),
        "pkg.mod.Outer.Inner.value": ("property", 18),
        "pkg.mod.Outer.run": ("method", 23),
    }
    assert all(name != "pkg.mod.Kind.A" for name in by_name)
    value = by_name["pkg.mod.Outer.Inner.value"]
    assert value.span.start_column == 9
    assert value.span.end_line > value.span.start_line
    assert value.signature == "def value(self) -> int"
    assert value.docstring == "Value doc."
    run = by_name["pkg.mod.Outer.run"]
    assert run.span.start_line == 23
    assert lines[run.span.start_line - 1].strip() == "@decorator"
    assert run.signature == "async def run(self) -> None"
    assert run.docstring == "Run doc."
    assert by_name["pkg.mod"].docstring == "Module doc."
    assert by_name["pkg.mod"].parent_key is None
    assert (
        by_name["pkg.mod.Outer.Inner.value"].parent_key == by_name["pkg.mod.Outer.Inner"].local_key
    )
    assert by_name["pkg.mod.LIMIT"].docstring is None
    assert by_name["pkg.mod.Alias"].docstring is None


def test_import_references_capture_levels_modules_and_aliases() -> None:
    source = (
        "from ..pkg.sub import Target as T\n"
        "from . import sibling\n"
        "from .models import User\n"
        "import a.b as c, d\n"
        "import plain\n"
    )
    result = PythonExtractor().extract(source.encode(), "pkg/sub/mod.py")
    imports = [ref for ref in result.references if ref.kind is ReferenceKind.IMPORTS]
    records = {
        (
            ref.target,
            ref.extra.get("level"),
            ref.extra.get("module"),
            ref.extra.get("imported"),
            ref.extra.get("alias"),
        )
        for ref in imports
    }
    assert records == {
        ("..pkg.sub", "2", "pkg.sub", "Target", "T"),
        (".", "1", None, "sibling", None),
        (".models", "1", "models", "User", None),
        ("a.b", "0", "a.b", None, "c"),
        ("d", "0", "d", None, None),
        ("plain", "0", "plain", None, None),
    }


def test_dynamic_constructs_are_flagged_call_references() -> None:
    source = (
        "import importlib\n"
        "\n"
        "def run(obj: object) -> None:\n"
        '    getattr(obj, "x")\n'
        '    importlib.import_module("pkg.mod")\n'
        '    __import__("pkg.mod")\n'
        '    eval("1")\n'
        '    exec("x = 1")\n'
        "    helper(obj)\n"
    )
    result = PythonExtractor().extract(source.encode(), "pkg/dynamic.py")
    run = next(symbol for symbol in result.symbols if symbol.qualified_name == "pkg.dynamic.run")
    calls = {
        ref.target: ref
        for ref in result.references
        if ref.kind is ReferenceKind.CALLS and ref.source_key == run.local_key
    }
    assert set(calls) >= {
        "getattr",
        "importlib.import_module",
        "__import__",
        "eval",
        "exec",
        "helper",
    }
    for target in ("getattr", "importlib.import_module", "__import__", "eval", "exec"):
        assert calls[target].extra.get("dynamic"), f"{target} must be flagged dynamic"
    assert "dynamic" not in calls["helper"].extra


def test_extraction_is_idempotent_and_returns_fresh_equal_results() -> None:
    source = (
        '"""Doc."""\n'
        "from .other import thing as alias\n"
        "\n"
        "def run() -> None:\n"
        "    alias()\n"
        "    print(alias)\n"
    )
    extractor = PythonExtractor()
    first = extractor.extract(source.encode(), "pkg/mod.py")
    second = extractor.extract(source.encode(), "pkg/mod.py")
    assert first == second
    assert len(first.symbols) == len({symbol.local_key for symbol in first.symbols})
    assert len(first.references) == len(
        {(ref.kind, ref.source_key, ref.target, ref.span, ref.evidence) for ref in first.references}
    )
    assert any(symbol.kind is SymbolKind.MODULE for symbol in first.symbols)


def test_extractor_never_raises_on_invalid_utf8() -> None:
    result = PythonExtractor().extract(b"\xff\xfe\x00def broken(", "pkg/bad.py")
    assert result.errors
    assert result.partial is False or result.symbols


def test_try_except_duplicate_identity_keeps_first_and_counts_drop() -> None:
    source = (
        "from importlib.metadata import version\n"
        "\n"
        "try:\n"
        '    __version__ = version("mnemora-backend")\n'
        "except Exception:\n"
        '    __version__ = "0.0.0"\n'
    )
    result = PythonExtractor().extract(source.encode(), "pkg/__init__.py")
    assert result.errors == ()
    assert result.partial is False
    assert result.duplicates_dropped == 1
    versions = [symbol for symbol in result.symbols if symbol.name == "__version__"]
    assert len(versions) == 1
    assert versions[0].span.start_line == 4


def test_property_setter_duplicate_identity_is_counted_not_an_error() -> None:
    source = (
        "class Worker:\n"
        "    @property\n"
        "    def value(self) -> int:\n"
        "        return self._value\n"
        "\n"
        "    @value.setter\n"
        "    def value(self, new_value: int) -> None:\n"
        "        self._value = new_value\n"
    )
    result = PythonExtractor().extract(source.encode(), "pkg/worker.py")
    assert result.errors == ()
    assert result.partial is False
    assert result.duplicates_dropped == 1
    values = [
        symbol for symbol in result.symbols if symbol.qualified_name == "pkg.worker.Worker.value"
    ]
    assert len(values) == 1
    assert values[0].kind is SymbolKind.PROPERTY
    assert values[0].span.start_line == 2


def test_overload_duplicate_identities_keep_first_and_count_drops() -> None:
    source = (
        "from typing import overload\n"
        "\n"
        "@overload\n"
        "def parse(x: int) -> int: ...\n"
        "\n"
        "@overload\n"
        "def parse(x: str) -> str: ...\n"
        "\n"
        "def parse(x):\n"
        "    return int(x)\n"
    )
    result = PythonExtractor().extract(source.encode(), "pkg/parse.py")
    assert result.errors == ()
    assert result.partial is False
    assert result.duplicates_dropped == 2
    parses = [symbol for symbol in result.symbols if symbol.qualified_name == "pkg.parse.parse"]
    assert len(parses) == 1
    assert parses[0].span.start_line == 3


def test_declaration_signature_stops_at_head_and_excludes_comments() -> None:
    source = (
        "def compute() -> int:  # trailing comment\n"
        "    # leading body comment\n"
        "    return 1\n"
        "\n"
        "\n"
        "class Box:  # type comment\n"
        "    # class body comment\n"
        "    def method(self) -> None:\n"
        "        # method body comment\n"
        "        return None\n"
    )
    result = PythonExtractor().extract(source.encode(), "pkg/mod.py")
    assert result.errors == ()
    by_qualified = {symbol.qualified_name: symbol for symbol in result.symbols}
    assert by_qualified["pkg.mod.compute"].signature == "def compute() -> int"
    assert by_qualified["pkg.mod.Box"].signature == "class Box"
    assert by_qualified["pkg.mod.Box.method"].signature == "def method(self) -> None"
    for symbol in result.symbols:
        assert symbol.signature is None or "#" not in symbol.signature
