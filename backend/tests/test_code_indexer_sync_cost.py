"""Targeted incremental sync cost and retry precision tests (S9, D7)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from code_index_support import (
    FixedClock,
    build_services,
    indexed_edge_rows,
    indexed_unresolved_rows,
    open_database,
    register_project,
)
from mnemora.code_intel.kinds import Language
from mnemora.infra.codeintel.registry import DefaultCodeLanguageRegistry


class _CountingExtractor:
    def __init__(self, inner: Any, calls: list[str]) -> None:
        self._inner = inner
        self._calls = calls

    def extract(self, source: bytes, relative_path: str) -> Any:
        self._calls.append(relative_path)
        return self._inner.extract(source, relative_path)


class _CountingRegistry:
    def __init__(self) -> None:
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


def _edges(connection: Any) -> list[tuple[str, str, str, str]]:
    return [
        (row["kind"], row["source"], row["target"], row["confidence"])
        for row in indexed_edge_rows(connection)
    ]


def _unresolved(connection: Any) -> list[dict[str, Any]]:
    return indexed_unresolved_rows(connection)


def test_sync_does_not_extract_unrelated_external_reference_owners(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    for owner in range(20):
        imports = "\n".join(f"import external_{owner:02d}_{item:02d}" for item in range(50))
        _write(root / "pkg" / f"owner_{owner:02d}.py", imports + "\n")
    _write(root / "pkg" / "__init__.py", "")
    _write(root / "pkg" / "changed.py", "def initial() -> int:\n    return 1\n")
    registered = register_project(root, project_id="proj", languages=(Language.PYTHON,))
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
        assert initial.counts.unresolved == 1000
        assert len(registry.calls) == 22

        registry.calls.clear()
        changed = root / "pkg" / "changed.py"
        changed.write_text(
            changed.read_text(encoding="utf-8") + "\ndef changed_helper() -> int:\n    return 2\n",
            encoding="utf-8",
        )
        result = indexer.sync(registered)

        assert result.counts.modified == 1
        assert registry.calls == ["pkg/changed.py"]
        assert all(item["name"].startswith("external_") for item in _unresolved(connection))
    finally:
        connection.close()


def test_sync_new_module_resolves_previously_unresolved_relative_import(
    tmp_path: Path,
) -> None:
    root = tmp_path / "repo"
    _write(root / "pkg" / "__init__.py", "")
    _write(
        root / "pkg" / "main.py",
        "from .missing import helper\n\n\ndef run() -> int:\n    return helper()\n",
    )
    registered = register_project(root, project_id="proj", languages=(Language.PYTHON,))
    connection = open_database(tmp_path / "index.db")
    try:
        indexer, _ = build_services(connection, clock=FixedClock())
        indexer.index(registered)
        assert not any(
            kind == "CALLS" and target == "pkg.missing.helper"
            for kind, _source, target, _confidence in _edges(connection)
        )
        assert any(
            item["name"] == ".missing" and item["reason"] == "module_not_found"
            for item in _unresolved(connection)
        )

        _write(root / "pkg" / "missing.py", "def helper() -> int:\n    return 7\n")
        result = indexer.sync(registered)

        assert result.counts.created == 1
        assert (
            "CALLS",
            "pkg.main.run",
            "pkg.missing.helper",
            "RESOLVED_EXACT",
        ) in _edges(connection)
        assert not any(
            item["source"] == "pkg.main.run" and item["name"] == "helper"
            for item in _unresolved(connection)
        )
    finally:
        connection.close()


def test_sync_new_typescript_module_resolves_relative_import(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _write(
        root / "src" / "main.ts",
        "import { helper } from './missing';\nexport function run(): number { return helper(); }\n",
    )
    registered = register_project(root, project_id="proj", languages=(Language.TYPESCRIPT,))
    connection = open_database(tmp_path / "index.db")
    try:
        indexer, _ = build_services(connection, clock=FixedClock())
        indexer.index(registered)
        assert any(
            item["name"] == "./missing" and item["reason"] == "module_not_found"
            for item in _unresolved(connection)
        )

        _write(
            root / "src" / "missing.ts",
            "export function helper(): number { return 7; }\n",
        )
        indexer.sync(registered)

        assert (
            "CALLS",
            "src/main.run",
            "src/missing.helper",
            "RESOLVED_EXACT",
        ) in _edges(connection)
    finally:
        connection.close()


def test_sync_remove_and_readd_callee_restores_edge(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    original = "export function fetchValue(): number { return 1; }\n"
    _write(root / "src" / "callee.ts", original)
    _write(
        root / "src" / "caller.ts",
        "import { fetchValue } from './callee';\n"
        "export function callSite(): number { return fetchValue(); }\n",
    )
    registered = register_project(root, project_id="proj", languages=(Language.TYPESCRIPT,))
    connection = open_database(tmp_path / "index.db")
    try:
        indexer, _ = build_services(connection, clock=FixedClock())
        indexer.index(registered)
        assert (
            "CALLS",
            "src/caller.callSite",
            "src/callee.fetchValue",
            "RESOLVED_EXACT",
        ) in _edges(connection)

        _write(root / "src" / "callee.ts", "export const OTHER = 1;\n")
        indexer.sync(registered)
        assert not any(
            kind == "CALLS" and target == "src/callee.fetchValue"
            for kind, _source, target, _confidence in _edges(connection)
        )

        _write(root / "src" / "callee.ts", original)
        indexer.sync(registered)
        assert (
            "CALLS",
            "src/caller.callSite",
            "src/callee.fetchValue",
            "RESOLVED_EXACT",
        ) in _edges(connection)
    finally:
        connection.close()


def test_sync_ambiguous_reference_is_re_evaluated_when_new_candidate_appears(
    tmp_path: Path,
) -> None:
    root = tmp_path / "repo"
    _write(root / "src" / "left.ts", "export function shared(): string { return 'l'; }\n")
    _write(root / "src" / "right.ts", "export function shared(): string { return 'r'; }\n")
    _write(
        root / "src" / "dupes.ts",
        "export * from './left';\nexport * from './right';\n",
    )
    _write(
        root / "src" / "consumer.ts",
        "import { shared } from './dupes';\n"
        "export function consume(): string { return shared(); }\n",
    )
    registered = register_project(root, project_id="proj", languages=(Language.TYPESCRIPT,))
    connection = open_database(tmp_path / "index.db")
    try:
        indexer, _ = build_services(connection, clock=FixedClock())
        indexer.index(registered)
        before = [
            item
            for item in _unresolved(connection)
            if item["source"] == "src/consumer.consume" and item["name"] == "shared"
        ]
        assert before and before[0]["confidence"] == "AMBIGUOUS"
        assert set(before[0]["candidates"]) == {"src/left.shared", "src/right.shared"}

        _write(root / "src" / "third.ts", "export function shared(): string { return 't'; }\n")
        _write(
            root / "src" / "dupes.ts",
            "export * from './left';\nexport * from './right';\nexport * from './third';\n",
        )
        indexer.sync(registered)

        after = [
            item
            for item in _unresolved(connection)
            if item["source"] == "src/consumer.consume" and item["name"] == "shared"
        ]
        assert after and after[0]["confidence"] == "AMBIGUOUS"
        assert set(after[0]["candidates"]) == {
            "src/left.shared",
            "src/right.shared",
            "src/third.shared",
        }
    finally:
        connection.close()
