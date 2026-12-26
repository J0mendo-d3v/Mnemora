"""Scoped sync closure facts and bounds (S9, S14, D7, 19.5).

A resolution of a project file F only needs these cross-file facts from
`python_resolver.py` / `typescript_resolver.py`:

* depth-1 direct import targets: the symbols/exports of every module F imports
  (and TS relative `export ... from` targets of F itself), including Python
  `src/` layout modules, package `__init__.py` modules, submodules reached via
  `from pkg import sub` / dotted attributes, and TS extension/index resolution;
* TRANSITIVE re-export chains only: Python `from M import X` bindings in M when
  M does not define X directly (package/barrel re-exports, including aliases),
  and TS `export * from` / `export { x } from` chains (barrel of barrels and
  cyclic re-exports);
* TRANSITIVE base-class chains only: `EXTENDS` targets and their own `EXTENDS`
  chains (in both languages) for inherited `self.method`/`this.method` lookup,
  including a base class reached through re-export chains;
* alias chains are the binding aliases (`as`) along those import/export edges:
  the requested name is translated to the imported name at each hop.

Python star-import bindings (`from M import *`, with or without `__all__`) are
not resolved by the Python resolver at all, so the closure intentionally does
not follow them and both incremental sync and a fresh full index leave names
reached through star re-exports unresolved (see
`test_code_sync_equivalence.py`). TypeScript `export * from` chains are
resolved and followed as re-export edges.

Plain imports of an imported module (an import in a dependency file that is not
a re-export requested by a consumer and not a base class) are NOT needed
transitively and must not grow the closure. The closure is bounded by
`_SYNC_CLOSURE_MAX_DEPTH` (32) and a size threshold (more than 25% of discovered
project files); either bound falls back to the full project index so
correctness never depends on the bound.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from code_index_support import (
    FixedClock,
    build_services,
    open_database,
    register_project,
    table_snapshot,
)
from mnemora.code_intel.kinds import Language


class _CountingExtractor:
    def __init__(self, inner: Any, calls: list[str]) -> None:
        self._inner = inner
        self._calls = calls

    def extract(self, source: bytes, relative_path: str) -> Any:
        self._calls.append(relative_path)
        return self._inner.extract(source, relative_path)


class _CountingRegistry:
    def __init__(self) -> None:
        from mnemora.infra.codeintel.registry import DefaultCodeLanguageRegistry

        self._inner = DefaultCodeLanguageRegistry()
        self.calls: list[str] = []

    def extractor_for(self, language: Language) -> Any:
        return _CountingExtractor(self._inner.extractor_for(language), self.calls)

    def extractor_version_for(self, language: Language) -> str:
        return self._inner.extractor_version_for(language)

    def resolver_for(self, language: Language) -> Any:
        return self._inner.resolver_for(language)


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _assert_matches_fresh_index(
    root: Path,
    *,
    project_id: str,
    languages: tuple[Language, ...],
    connection: Any,
    tmp_path: Path,
) -> None:
    fresh_path = tmp_path / "fresh.db"
    fresh_connection = open_database(fresh_path)
    try:
        fresh_registered = register_project(root, project_id=project_id, languages=languages)
        fresh_indexer, _ = build_services(fresh_connection, clock=FixedClock())
        assert fresh_indexer.index(fresh_registered).status == "SUCCEEDED"
        assert table_snapshot(connection) == table_snapshot(fresh_connection)
    finally:
        fresh_connection.close()


def test_one_file_sync_follows_direct_python_imports_not_plain_import_chains(
    tmp_path: Path,
) -> None:
    root = tmp_path / "python-chain"
    _write(root / "pkg" / "__init__.py", "")
    for index in range(6):
        next_index = index + 1
        import_line = (
            f"from pkg.mod_{next_index} import helper_{next_index}\n" if next_index < 6 else ""
        )
        call_line = f"helper_{next_index}()" if next_index < 6 else "1"
        _write(
            root / "pkg" / f"mod_{index}.py",
            f"{import_line}\ndef helper_{index}() -> int:\n    return {call_line}\n",
        )
    for index in range(20):
        _write(
            root / "padding" / f"pad_{index}.py", f"def pad_{index}() -> int:\n    return {index}\n"
        )

    registered = register_project(root, project_id="python-chain", languages=(Language.PYTHON,))
    connection = open_database(tmp_path / "index.db")
    try:
        registry = _CountingRegistry()
        indexer, _ = build_services(
            connection,
            clock=FixedClock(),
            extractors=registry,
            resolvers=registry,
        )
        assert indexer.index(registered).status == "SUCCEEDED"

        changed = root / "pkg" / "mod_0.py"
        changed.write_text(
            changed.read_text(encoding="utf-8") + "\ndef added_0() -> int:\n    return 9\n",
            encoding="utf-8",
        )
        registry.calls.clear()
        assert indexer.sync(registered).status == "SUCCEEDED"

        assert sorted(registry.calls) == ["pkg/mod_0.py", "pkg/mod_1.py"]
        assert "pkg/mod_2.py" not in registry.calls
        _assert_matches_fresh_index(
            root,
            project_id="python-chain",
            languages=(Language.PYTHON,),
            connection=connection,
            tmp_path=tmp_path,
        )
    finally:
        connection.close()


def test_one_file_sync_follows_direct_typescript_imports_not_plain_import_chains(
    tmp_path: Path,
) -> None:
    root = tmp_path / "ts-chain"
    for index in range(6):
        next_index = index + 1
        if next_index < 6:
            _write(
                root / "src" / f"mod_{index}.ts",
                f"import {{ helper{next_index} }} from './mod_{next_index}';\n"
                f"export function helper{index}(): number {{ return helper{next_index}(); }}\n",
            )
        else:
            _write(
                root / "src" / f"mod_{index}.ts",
                f"export function helper{index}(): number {{ return 1; }}\n",
            )
    for index in range(20):
        _write(
            root / "padding" / f"pad_{index}.ts",
            f"export function pad{index}(): number {{ return {index}; }}\n",
        )

    registered = register_project(root, project_id="ts-chain", languages=(Language.TYPESCRIPT,))
    connection = open_database(tmp_path / "index.db")
    try:
        registry = _CountingRegistry()
        indexer, _ = build_services(
            connection,
            clock=FixedClock(),
            extractors=registry,
            resolvers=registry,
        )
        assert indexer.index(registered).status == "SUCCEEDED"

        changed = root / "src" / "mod_0.ts"
        changed.write_text(
            changed.read_text(encoding="utf-8")
            + "export function addedZero(): number { return 9; }\n",
            encoding="utf-8",
        )
        registry.calls.clear()
        assert indexer.sync(registered).status == "SUCCEEDED"

        assert sorted(registry.calls) == ["src/mod_0.ts", "src/mod_1.ts"]
        assert "src/mod_2.ts" not in registry.calls
        _assert_matches_fresh_index(
            root,
            project_id="ts-chain",
            languages=(Language.TYPESCRIPT,),
            connection=connection,
            tmp_path=tmp_path,
        )
    finally:
        connection.close()


def test_retry_selection_does_not_over_select_common_member_name(tmp_path: Path) -> None:
    root = tmp_path / "retry-select"
    for index in range(12):
        _write(
            root / "src" / f"owner_{index:02d}.ts",
            f"class Service{index:02d} {{\n"
            "  run(value: number): number { return value + 1; }\n"
            "}\n"
            f"export function use{index:02d}(value: number): number {{\n"
            f"  return new Service{index:02d}().run(value);\n"
            "}\n",
        )
    _write(
        root / "src" / "changed.ts",
        "export class Service {\n  run(value: number): number { return value + 1; }\n}\n",
    )

    registered = register_project(root, project_id="retry-select", languages=(Language.TYPESCRIPT,))
    connection = open_database(tmp_path / "index.db")
    try:
        registry = _CountingRegistry()
        indexer, _ = build_services(
            connection,
            clock=FixedClock(),
            extractors=registry,
            resolvers=registry,
        )
        assert indexer.index(registered).status == "SUCCEEDED"

        changed = root / "src" / "changed.ts"
        changed.write_text(
            changed.read_text(encoding="utf-8")
            + "export function addedHelper(): number { return 2; }\n",
            encoding="utf-8",
        )
        registry.calls.clear()
        assert indexer.sync(registered).status == "SUCCEEDED"

        assert registry.calls == ["src/changed.ts"]
        _assert_matches_fresh_index(
            root,
            project_id="retry-select",
            languages=(Language.TYPESCRIPT,),
            connection=connection,
            tmp_path=tmp_path,
        )
    finally:
        connection.close()


def test_closure_falls_back_to_full_project_when_max_depth_is_exceeded(
    tmp_path: Path,
) -> None:
    root = tmp_path / "deep-reexports"
    _write(root / "pkg" / "__init__.py", "")
    _write(root / "pkg" / "leaf.py", "def leaf_value() -> int:\n    return 1\n")
    depth = 40
    for index in range(depth):
        if index + 1 < depth:
            target = f"from .re_{index + 1} import leaf_value\n"
        else:
            target = "from .leaf import leaf_value\n"
        _write(root / "pkg" / f"re_{index}.py", target)
    _write(
        root / "pkg" / "entry.py",
        "from .re_0 import leaf_value\n\ndef run() -> int:\n    return leaf_value()\n",
    )
    for index in range(200):
        _write(
            root / "padding" / f"pad_{index}.py",
            f"def pad_{index}() -> int:\n    return {index}\n",
        )

    languages = (Language.PYTHON,)
    registered = register_project(root, project_id="deep-reexports", languages=languages)
    connection = open_database(tmp_path / "index.db")
    try:
        registry = _CountingRegistry()
        indexer, _ = build_services(
            connection,
            clock=FixedClock(),
            extractors=registry,
            resolvers=registry,
        )
        initial = indexer.index(registered)
        assert initial.status == "SUCCEEDED"

        entry = root / "pkg" / "entry.py"
        entry.write_text(
            entry.read_text(encoding="utf-8") + "\ndef added() -> int:\n    return 2\n",
            encoding="utf-8",
        )
        registry.calls.clear()
        assert indexer.sync(registered).status == "SUCCEEDED"

        assert len(registry.calls) == initial.counts.discovered
        _assert_matches_fresh_index(
            root,
            project_id="deep-reexports",
            languages=languages,
            connection=connection,
            tmp_path=tmp_path,
        )
    finally:
        connection.close()


def test_closure_falls_back_to_full_project_when_size_threshold_is_exceeded(
    tmp_path: Path,
) -> None:
    root = tmp_path / "wide-imports"
    _write(root / "pkg" / "__init__.py", "")
    imports = "".join(f"from .dep_{index} import helper_{index}\n" for index in range(4))
    calls = " + ".join(f"helper_{index}()" for index in range(4))
    _write(
        root / "pkg" / "entry.py",
        f"{imports}\ndef run() -> int:\n    return {calls}\n",
    )
    for index in range(4):
        _write(
            root / "pkg" / f"dep_{index}.py",
            f"def helper_{index}() -> int:\n    return {index}\n",
        )
    for index in range(7):
        _write(
            root / "padding" / f"pad_{index}.py",
            f"def pad_{index}() -> int:\n    return {index}\n",
        )

    languages = (Language.PYTHON,)
    registered = register_project(root, project_id="wide-imports", languages=languages)
    connection = open_database(tmp_path / "index.db")
    try:
        registry = _CountingRegistry()
        indexer, _ = build_services(
            connection,
            clock=FixedClock(),
            extractors=registry,
            resolvers=registry,
        )
        initial = indexer.index(registered)
        assert initial.status == "SUCCEEDED"

        entry = root / "pkg" / "entry.py"
        entry.write_text(
            entry.read_text(encoding="utf-8") + "\ndef added() -> int:\n    return 2\n",
            encoding="utf-8",
        )
        registry.calls.clear()
        assert indexer.sync(registered).status == "SUCCEEDED"

        assert len(registry.calls) == initial.counts.discovered
        _assert_matches_fresh_index(
            root,
            project_id="wide-imports",
            languages=languages,
            connection=connection,
            tmp_path=tmp_path,
        )
    finally:
        connection.close()


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
