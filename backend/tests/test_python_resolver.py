"""Python resolver tests: D9 resolution rules and corpus manifest equality (S6, S7, S14)."""

from pathlib import Path

from code_corpus_support import expected_manifest, materialize_project
from mnemora.code_intel import (
    EdgeKind,
    IndexedFile,
    IndexedSymbol,
    ProjectIndex,
    ReferenceKind,
    ResolutionConfidence,
    ResolutionResult,
    ResolutionStrategy,
    UnresolvedReason,
    symbol_id,
)
from mnemora.infra.codeintel.python_extractor import PythonExtractor
from mnemora.infra.codeintel.python_resolver import PythonResolver

TENANT = "tenant-1"
PROJECT = "project-1"


def _build_index(extractions: list[object]) -> ProjectIndex:
    files: list[IndexedFile] = []
    symbols: list[IndexedSymbol] = []
    for extraction in extractions:
        files.append(IndexedFile(extraction.relative_path, extraction.language))
        ids = {
            symbol.local_key: symbol_id(
                TENANT,
                PROJECT,
                extraction.relative_path,
                symbol.kind,
                symbol.qualified_name,
            )
            for symbol in extraction.symbols
        }
        for symbol in extraction.symbols:
            symbols.append(
                IndexedSymbol(
                    symbol_id=ids[symbol.local_key],
                    relative_path=extraction.relative_path,
                    kind=symbol.kind,
                    name=symbol.name,
                    qualified_name=symbol.qualified_name,
                    parent_symbol_id=(
                        ids[symbol.parent_key] if symbol.parent_key is not None else None
                    ),
                    exported=symbol.exported,
                )
            )
    return ProjectIndex(TENANT, PROJECT, files=tuple(files), symbols=tuple(symbols))


def _resolve_files(files: dict[str, str]) -> tuple[ResolutionResult, ProjectIndex, dict[str, str]]:
    extractor = PythonExtractor()
    extractions = [
        extractor.extract(source.encode(), path) for path, source in sorted(files.items())
    ]
    index = _build_index(extractions)
    result = PythonResolver().resolve(extractions, index)
    id_to_name = {symbol.symbol_id: symbol.qualified_name for symbol in index.symbols}
    return result, index, id_to_name


def _source_files(project_root: Path) -> list[Path]:
    files: list[Path] = []
    for path in sorted(project_root.rglob("*.py")):
        if path.is_symlink() or not path.is_file():
            continue
        if ".venv" in path.relative_to(project_root).as_posix().split("/"):
            continue
        files.append(path)
    return files


def _edge_records(result: ResolutionResult, id_to_name: dict[str, str]) -> list[tuple[str, ...]]:
    return sorted(
        (
            edge.edge_kind.value,
            id_to_name[edge.source_symbol_id],
            id_to_name[edge.target_symbol_id],
            edge.confidence.value,
        )
        for edge in result.edges
    )


def _unresolved_records(
    result: ResolutionResult, id_to_name: dict[str, str]
) -> list[tuple[object, ...]]:
    return sorted(
        (
            entry.reference_kind.value,
            id_to_name[entry.source_symbol_id],
            entry.target,
            entry.confidence.value,
            entry.reason.value,
            tuple(sorted(id_to_name[candidate] for candidate in entry.candidates)),
        )
        for entry in result.unresolved
    )


def test_corpus_resolution_matches_expected_manifest(tmp_path: Path) -> None:
    manifest = expected_manifest("python_project")
    project_root = materialize_project("python_project", tmp_path)
    extractor = PythonExtractor()
    extractions = [
        extractor.extract(path.read_bytes(), path.relative_to(project_root).as_posix())
        for path in _source_files(project_root)
    ]
    index = _build_index(extractions)
    result = PythonResolver().resolve(extractions, index)
    id_to_name = {symbol.symbol_id: symbol.qualified_name for symbol in index.symbols}

    expected_edges = sorted(
        (
            edge["kind"],
            edge["source"],
            edge["target"],
            edge["confidence"],
        )
        for edge in manifest["resolved_edges"]
    )
    assert _edge_records(result, id_to_name) == expected_edges
    assert len(result.edges) == len(expected_edges)

    expected_unresolved = sorted(
        (
            entry["kind"],
            entry["source"],
            entry["name"],
            entry["confidence"],
            entry["reason"],
            tuple(sorted(entry["candidates"])),
        )
        for entry in manifest["unresolved_refs"]
    )
    assert _unresolved_records(result, id_to_name) == expected_unresolved
    assert len(result.unresolved) == len(expected_unresolved)

    for edge in result.edges:
        assert edge.evidence
        assert edge.reference_span.start_line >= 1
        assert edge.strategy is not ResolutionStrategy.NAME_ONLY
        if edge.edge_kind is EdgeKind.CALLS:
            assert edge.confidence in {
                ResolutionConfidence.RESOLVED_EXACT,
                ResolutionConfidence.RESOLVED_STATIC,
            }
    unresolved_identities = {
        (
            entry.reference_kind,
            entry.source_symbol_id,
            entry.target,
            entry.confidence,
            entry.reason,
        )
        for entry in result.unresolved
    }
    assert len(unresolved_identities) == len(result.unresolved)


def test_relative_imports_levels_and_aliases_resolve_inside_src_layout() -> None:
    result, _, id_to_name = _resolve_files(
        {
            "src/pkg/__init__.py": '"""Pkg."""\n',
            "src/pkg/models.py": '"""Models."""\n\n\nclass Target:\n    pass\n',
            "src/pkg/sub/__init__.py": '"""Sub."""\n',
            "src/pkg/sub/sibling.py": (
                '"""Sibling."""\n\n\ndef helper() -> None:\n    return None\n'
            ),
            "src/pkg/sub/use.py": (
                '"""Use."""\n\n'
                "from ..models import Target as T\n"
                "from .sibling import helper as h\n"
                "\n"
                "\ndef run() -> None:\n"
                "    T()\n"
                "    h()\n"
            ),
        }
    )
    assert _edge_records(result, id_to_name) == sorted(
        [
            ("IMPORTS", "pkg.sub.use", "pkg.models", "RESOLVED_EXACT"),
            ("IMPORTS", "pkg.sub.use", "pkg.sub.sibling", "RESOLVED_EXACT"),
            ("CALLS", "pkg.sub.use.run", "pkg.models.Target", "RESOLVED_EXACT"),
            ("CALLS", "pkg.sub.use.run", "pkg.sub.sibling.helper", "RESOLVED_EXACT"),
        ]
    )
    call_edges = [edge for edge in result.edges if edge.edge_kind is EdgeKind.CALLS]
    assert all(edge.strategy is ResolutionStrategy.IMPORT_RESOLUTION for edge in call_edges)
    assert {edge.reference_span.start_line for edge in call_edges} == {8, 9}
    assert result.unresolved == ()


def test_package_reexport_chain_is_static_and_direct_import_is_exact() -> None:
    result, _, id_to_name = _resolve_files(
        {
            "pkg/__init__.py": "from .impl import thing\n",
            "pkg/impl.py": '"""Impl."""\n\n\ndef thing() -> None:\n    return None\n',
            "pkg/consumer.py": (
                '"""Consumer."""\n\nfrom pkg import thing\n\n\ndef use() -> None:\n    thing()\n'
            ),
            "pkg/other.py": (
                '"""Other."""\n\n'
                "from pkg.impl import thing\n"
                "\n"
                "\ndef use_direct() -> None:\n"
                "    thing()\n"
            ),
        }
    )
    assert _edge_records(result, id_to_name) == sorted(
        [
            ("IMPORTS", "pkg", "pkg.impl", "RESOLVED_EXACT"),
            ("IMPORTS", "pkg.consumer", "pkg", "RESOLVED_EXACT"),
            ("IMPORTS", "pkg.other", "pkg.impl", "RESOLVED_EXACT"),
            ("CALLS", "pkg.consumer.use", "pkg.impl.thing", "RESOLVED_STATIC"),
            ("CALLS", "pkg.other.use_direct", "pkg.impl.thing", "RESOLVED_EXACT"),
        ]
    )
    assert result.unresolved == ()


def test_self_call_resolves_direct_member_exact_and_base_member_static() -> None:
    result, _, id_to_name = _resolve_files(
        {
            "mod.py": (
                "class Base:\n"
                "    def helper(self) -> None:\n"
                "        return None\n"
                "\n"
                "\n"
                "class Child(Base):\n"
                "    def direct(self) -> None:\n"
                "        return None\n"
                "\n"
                "    def run(self) -> None:\n"
                "        self.direct()\n"
                "        self.helper()\n"
            )
        }
    )
    assert _edge_records(result, id_to_name) == sorted(
        [
            ("EXTENDS", "mod.Child", "mod.Base", "RESOLVED_EXACT"),
            ("CALLS", "mod.Child.run", "mod.Child.direct", "RESOLVED_EXACT"),
            ("CALLS", "mod.Child.run", "mod.Base.helper", "RESOLVED_STATIC"),
        ]
    )
    member_edges = [edge for edge in result.edges if edge.edge_kind is EdgeKind.CALLS]
    assert all(edge.strategy is ResolutionStrategy.MEMBER_LOOKUP for edge in member_edges)
    assert result.unresolved == ()


def test_diamond_like_two_base_notify_is_ambiguous_without_calls_edge() -> None:
    result, _, id_to_name = _resolve_files(
        {
            "mod.py": (
                "class Left:\n"
                "    def notify(self) -> None:\n"
                "        return None\n"
                "\n"
                "\n"
                "class Right:\n"
                "    def notify(self) -> None:\n"
                "        return None\n"
                "\n"
                "\n"
                "class Both(Left, Right):\n"
                "    def announce(self) -> None:\n"
                "        self.notify()\n"
            )
        }
    )
    assert _edge_records(result, id_to_name) == sorted(
        [
            ("EXTENDS", "mod.Both", "mod.Left", "RESOLVED_EXACT"),
            ("EXTENDS", "mod.Both", "mod.Right", "RESOLVED_EXACT"),
        ]
    )
    assert len(result.unresolved) == 1
    entry = result.unresolved[0]
    assert entry.reference_kind is ReferenceKind.CALLS
    assert id_to_name[entry.source_symbol_id] == "mod.Both.announce"
    assert entry.target == "self.notify"
    assert entry.confidence is ResolutionConfidence.AMBIGUOUS
    assert entry.reason is UnresolvedReason.MULTIPLE_CANDIDATES
    assert sorted(id_to_name[candidate] for candidate in entry.candidates) == [
        "mod.Left.notify",
        "mod.Right.notify",
    ]


def test_dynamic_getattr_and_importlib_calls_are_unsupported_dynamic() -> None:
    result, _, id_to_name = _resolve_files(
        {
            "mod.py": (
                "import importlib\n"
                "\n"
                "\ndef run(obj: object) -> None:\n"
                '    getattr(obj, "greet")\n'
                '    importlib.import_module("mod")\n'
            )
        }
    )
    assert result.edges == ()
    records = _unresolved_records(result, id_to_name)
    assert records == sorted(
        [
            ("IMPORTS", "mod", "importlib", "UNRESOLVED", "external_dependency", ()),
            ("CALLS", "mod.run", "getattr", "UNSUPPORTED_DYNAMIC", "dynamic_dispatch", ()),
            (
                "CALLS",
                "mod.run",
                "importlib.import_module",
                "UNSUPPORTED_DYNAMIC",
                "dynamic_dispatch",
                (),
            ),
        ]
    )


def test_no_calls_edge_from_name_coincidence_and_unresolved_reasons() -> None:
    result, _, id_to_name = _resolve_files(
        {
            "pkg/__init__.py": '"""Pkg."""\n',
            "pkg/a.py": '"""A."""\n\n\ndef alpha() -> None:\n    return None\n',
            "pkg/b.py": (
                '"""B."""\n\n'
                "import math\n"
                "from ext import external_thing\n"
                "\n"
                "\ndef beta() -> None:\n"
                "    print(alpha)\n"
                "    print(alpha)\n"
                "    missing()\n"
                "    external_thing()\n"
                "    alpha()\n"
            ),
        }
    )
    assert result.edges == ()
    assert _unresolved_records(result, id_to_name) == sorted(
        [
            ("IMPORTS", "pkg.b", "math", "UNRESOLVED", "external_dependency", ()),
            ("IMPORTS", "pkg.b", "ext", "UNRESOLVED", "external_dependency", ()),
            ("REFERENCES", "pkg.b.beta", "alpha", "UNRESOLVED", "no_definition", ()),
            ("CALLS", "pkg.b.beta", "print", "UNRESOLVED", "external_dependency", ()),
            ("CALLS", "pkg.b.beta", "missing", "UNRESOLVED", "no_definition", ()),
            ("CALLS", "pkg.b.beta", "external_thing", "UNRESOLVED", "external_dependency", ()),
            ("CALLS", "pkg.b.beta", "alpha", "UNRESOLVED", "no_definition", ()),
        ]
    )
    assert not any(
        edge.edge_kind is EdgeKind.CALLS and id_to_name[edge.target_symbol_id] == "pkg.a.alpha"
        for edge in result.edges
    )


def test_resolution_is_deterministic_and_input_order_independent() -> None:
    files = {
        "pkg/__init__.py": "from .impl import thing\n",
        "pkg/impl.py": '"""Impl."""\n\n\ndef thing() -> None:\n    return None\n',
        "pkg/use.py": (
            '"""Use."""\n\n'
            "from pkg import thing\n"
            "\n"
            "\ndef run() -> None:\n"
            "    thing()\n"
            "    print(run)\n"
        ),
    }
    extractor = PythonExtractor()
    extractions = [
        extractor.extract(source.encode(), path) for path, source in sorted(files.items())
    ]
    index = _build_index(extractions)
    resolver = PythonResolver()
    first = resolver.resolve(extractions, index)
    second = resolver.resolve(extractions, index)
    reversed_result = resolver.resolve(list(reversed(extractions)), index)
    assert first == second == reversed_result
    assert len(first.edges) == len(
        {(edge.edge_kind, edge.source_symbol_id, edge.target_symbol_id) for edge in first.edges}
    )
