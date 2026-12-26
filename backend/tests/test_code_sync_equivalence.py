"""Incremental sync must match a fresh full index on real and synthetic edits (S9, D7)."""

from __future__ import annotations

import random
import re
import shutil
import sqlite3
from pathlib import Path

import pytest

from code_corpus_support import PROJECTS, expected_manifest, materialize_project
from code_index_support import (
    FixedClock,
    build_services,
    indexed_edge_rows,
    open_database,
    register_project,
)
from mnemora.code_intel.kinds import Language

SEED = 20240315
CORPUS_STEPS = 40


def _snapshot(
    connection: sqlite3.Connection, tenant_id: str, project_id: str
) -> dict[str, list[tuple[object, ...]]]:
    queries = {
        "files": """
            SELECT relative_path, language, size, sha256, status, error, mtime_ns,
                   indexed_at, resolution_pending
            FROM code_files
            WHERE tenant_id = ? AND project_id = ?
            ORDER BY relative_path
        """,
        "symbols": """
            SELECT id, tenant_id, project_id, file_path, kind, name, qualified_name,
                   signature, docstring, start_line, start_column, end_line, end_column,
                   exported, parent_symbol_id
            FROM code_symbols
            WHERE tenant_id = ? AND project_id = ?
            ORDER BY id
        """,
        "edges": """
            SELECT source_symbol_id, target_symbol_id, edge_kind, confidence,
                   evidence_source, ref_start_line, ref_start_column, ref_end_line,
                   ref_end_column, strategy
            FROM code_edges
            WHERE tenant_id = ? AND project_id = ?
            ORDER BY source_symbol_id, target_symbol_id, edge_kind,
                     ref_start_line, ref_start_column, ref_end_line, ref_end_column
        """,
        "unresolved": """
            SELECT source_symbol_id, kind, name, confidence, reason, candidates,
                   evidence_source, strategy, ref_start_line, ref_start_column,
                   ref_end_line, ref_end_column, retry_state, retry_count,
                   last_attempt_at
            FROM code_unresolved_refs
            WHERE tenant_id = ? AND project_id = ?
            ORDER BY source_symbol_id, kind, name, confidence, reason
        """,
        "candidates": """
            SELECT u.source_symbol_id, u.kind, u.name, u.confidence, u.reason,
                   c.candidate_symbol_id, c.candidate_qualified_name
            FROM code_unresolved_candidates c
            JOIN code_unresolved_refs u
              ON u.id = c.unresolved_ref_id
             AND u.tenant_id = c.tenant_id
             AND u.project_id = c.project_id
            WHERE c.tenant_id = ? AND c.project_id = ?
            ORDER BY u.source_symbol_id, u.kind, u.name, u.confidence, u.reason,
                     c.candidate_qualified_name
        """,
        "fts": """
            SELECT symbol_id, tenant_id, project_id, name, qualified_name, signature,
                   docstring, path
            FROM code_symbol_fts
            WHERE tenant_id = ? AND project_id = ?
            ORDER BY symbol_id
        """,
        "segments": """
            SELECT symbol_id, tenant_id, project_id, segments
            FROM code_symbol_segment_fts
            WHERE tenant_id = ? AND project_id = ?
            ORDER BY symbol_id
        """,
    }
    return {
        name: [tuple(row) for row in connection.execute(sql, (tenant_id, project_id)).fetchall()]
        for name, sql in queries.items()
    }


class _CorpusEditor:
    def __init__(self, root: Path, project: str) -> None:
        self.root = root
        self.language = "python" if project == "python_project" else "typescript"
        manifest = expected_manifest(project)
        self.current = set(
            {symbol["file"] for symbol in manifest["symbols"]}
            | {entry["file"] for entry in manifest["errors"]}
        )
        self.history: dict[str, list[str]] = {}
        self.current_paths: dict[str, str] = {}
        self.counter = 0
        if self.language == "python":
            self.barrel = "app/__init__.py"
            self.base = "app/base.py"
        else:
            self.barrel = "src/index.ts"
            self.base = "src/service.ts"
        self.protected = {self.barrel, self.base}

    def _write(self, relative: str, content: str) -> None:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    def _read(self, relative: str) -> str:
        return (self.root / relative).read_text(encoding="utf-8")

    def _remember(self, relative: str) -> None:
        if (self.root / relative).exists():
            self.history.setdefault(relative, []).append(self._read(relative))

    def _next(self) -> int:
        self.counter += 1
        return self.counter

    def _snippet(self, number: int) -> str:
        if self.language == "python":
            return f"def generated_{number}() -> int:\n    return {number}\n"
        return f"export function generated{number}(): number {{\n  return {number};\n}}\n"

    def _pick(self, rng: random.Random, *, exclude: set[str] | None = None) -> str:
        candidates = sorted(self.current - (exclude or set()))
        assert candidates
        return rng.choice(candidates)

    def apply(self, operation: str, rng: random.Random) -> None:
        if operation == "barrel":
            relative = self.barrel
            self._remember(relative)
            snippet = (
                "\nfrom .extra import normalize as barrel_normalize\n"
                if self.language == "python"
                else "\nexport * from './extra';\n"
                "export { helper as barrelHelper } from './extra';\n"
            )
            self._write(relative, self._read(relative) + snippet)
            return
        if operation == "init":
            if self.language == "python":
                relative = self.barrel
                self._remember(relative)
                self._write(
                    relative,
                    self._read(relative) + "\nfrom .extra import normalize as init_normalize\n",
                )
            else:
                relative = self.barrel
                self._remember(relative)
                self._write(
                    relative,
                    self._read(relative)
                    + "\nexport { helper as generatedHelper } from './extra';\n",
                )
            return
        if operation == "base":
            relative = self.base
            self._remember(relative)
            number = self._next()
            if self.language == "python":
                snippet = (
                    f"\nclass GeneratedBase{number}(BaseRepository):\n"
                    f"    def generated_extra_{number}(self) -> None:\n"
                    "        self._write('generated')\n"
                )
            else:
                snippet = (
                    f"\nexport class GeneratedBase{number} extends BaseService {{\n"
                    f"  generatedExtra{number}(): void {{ this.audit('x'); }}\n"
                    "}\n"
                )
            self._write(relative, self._read(relative) + snippet)
            return
        if operation == "append":
            relative = self._pick(rng)
            self._remember(relative)
            self._write(relative, self._read(relative) + "\n" + self._snippet(self._next()))
            return
        if operation == "new":
            suffix = ".py" if self.language == "python" else ".ts"
            prefix = "generated/" if self.language == "python" else "src/"
            relative = f"{prefix}moved_gen_{self._next()}{suffix}"
            self._write(relative, self._snippet(self._next()))
            self.current.add(relative)
            return
        if operation == "delete":
            relative = self._pick(rng, exclude=self.protected)
            path = self.root / relative
            self.current_paths[relative] = self._read(relative)
            path.unlink()
            self.current.discard(relative)
            return
        if operation == "readd":
            if not self.current_paths:
                self.apply("new", rng)
                return
            relative = sorted(self.current_paths)[0]
            content = self.current_paths.pop(relative)
            self._write(relative, content)
            self.current.add(relative)
            return
        if operation == "move":
            relative = self._pick(rng, exclude=self.protected)
            old = self.root / relative
            content = self._read(relative)
            number = self._next()
            new_relative = (
                Path(relative).parent / f"moved_{number}{Path(relative).suffix}"
            ).as_posix()
            self._write(new_relative, content)
            old.unlink()
            self.current.discard(relative)
            self.current.add(new_relative)
            if relative in self.history:
                self.history[new_relative] = self.history.pop(relative)
            return
        if operation == "revert":
            revertible = sorted(path for path, versions in self.history.items() if versions)
            if not revertible:
                self.apply("append", rng)
                return
            relative = rng.choice(revertible)
            self._write(relative, self.history[relative].pop())
            self.current.add(relative)
            return
        raise AssertionError(f"unknown operation {operation}")


@pytest.mark.parametrize("project", PROJECTS)
def test_corpus_sync_matches_full_index_after_40_mixed_edits(project: str, tmp_path: Path) -> None:
    destination = tmp_path / "corpus"
    destination.mkdir()
    root = materialize_project(project, destination)
    languages = tuple(Language(value) for value in expected_manifest(project)["languages"])
    rng = random.Random(SEED)
    operator = _CorpusEditor(root, project)
    operations = ["barrel", "init", "base", "move"]
    pool = ("append", "revert", "new", "delete", "readd", "move", "barrel", "init", "base")
    operations.extend(rng.choice(pool) for _ in range(CORPUS_STEPS - len(operations)))

    registered = register_project(root, project_id=project, languages=languages)
    connection = open_database(tmp_path / "incremental.db")
    try:
        indexer, _ = build_services(connection, clock=FixedClock())
        initial = indexer.index(registered)
        assert initial.status in {"SUCCEEDED", "PARTIAL"}
        for step, operation in enumerate(operations, start=1):
            operator.apply(operation, rng)
            result = indexer.sync(registered)
            assert result.status in {"SUCCEEDED", "PARTIAL"}, (step, operation, result)
        incremental = _snapshot(connection, registered.tenant_id, registered.project_id)
    finally:
        connection.close()

    fresh_connection = open_database(tmp_path / "fresh.db")
    try:
        fresh_registered = register_project(root, project_id=project, languages=languages)
        fresh_indexer, _ = build_services(fresh_connection, clock=FixedClock())
        fresh_result = fresh_indexer.index(fresh_registered)
        assert fresh_result.status in {"SUCCEEDED", "PARTIAL"}
        fresh = _snapshot(fresh_connection, fresh_registered.tenant_id, fresh_registered.project_id)
    finally:
        fresh_connection.close()

    for name in incremental:
        assert incremental[name] == fresh[name], name
    assert incremental["files"]
    assert incremental["symbols"]


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _write_adversarial_closure_project(root: Path) -> None:
    # Python `src/` layout: re-export chain 5 deep, package barrel of barrels,
    # base class 3 re-export modules away, cyclic re-exports and alias imports.
    _write(root / "src" / "pkg" / "__init__.py", "")
    _write(root / "src" / "pkg" / "leaf.py", "def leaf_value() -> int:\n    return 1\n")
    _write(root / "src" / "pkg" / "chain_mod_1.py", "from .leaf import leaf_value\n")
    _write(
        root / "src" / "pkg" / "chain_mod_2.py",
        "from .chain_mod_1 import leaf_value as v2\n",
    )
    _write(
        root / "src" / "pkg" / "chain_mod_3.py",
        "from .chain_mod_2 import v2 as v3\n",
    )
    _write(
        root / "src" / "pkg" / "chain_mod_4.py",
        "from .chain_mod_3 import v3 as v4\n",
    )
    _write(
        root / "src" / "pkg" / "chain_mod_5.py",
        "from .chain_mod_4 import v4 as v5\n",
    )
    _write(
        root / "src" / "pkg" / "chain_consumer.py",
        "from .chain_mod_5 import v5\n\ndef chain_use() -> int:\n    return v5()\n",
    )
    _write(root / "src" / "pkg" / "barrel" / "__init__.py", "")
    _write(
        root / "src" / "pkg" / "barrel" / "inner" / "__init__.py",
        "from .inner_leaf import barrel_value as joined\n",
    )
    _write(
        root / "src" / "pkg" / "barrel" / "inner" / "inner_leaf.py",
        "def barrel_value() -> int:\n    return 3\n",
    )
    _write(
        root / "src" / "pkg" / "barrel_consumer.py",
        "from .barrel import joined\n\ndef barrel_use() -> int:\n    return joined()\n",
    )
    _write(
        root / "src" / "pkg" / "deep" / "base.py",
        "class DeepBase:\n"
        "    def base_value(self) -> int:\n"
        "        return 1\n"
        "    def inherited(self) -> int:\n"
        "        return 2\n",
    )
    _write(
        root / "src" / "pkg" / "reexport" / "layer1.py",
        "from pkg.deep.base import DeepBase as Base1\n",
    )
    _write(
        root / "src" / "pkg" / "reexport" / "layer2.py",
        "from pkg.reexport.layer1 import Base1 as Base2\n",
    )
    _write(
        root / "src" / "pkg" / "reexport" / "layer3.py",
        "from pkg.reexport.layer2 import Base2 as Base3\n",
    )
    _write(
        root / "src" / "pkg" / "base_consumer.py",
        "from pkg.reexport.layer3 import Base3\n\n"
        "class Consumer(Base3):\n"
        "    def go(self) -> int:\n"
        "        return self.base_value() + self.inherited()\n",
    )
    _write(
        root / "src" / "pkg" / "cyc_a.py",
        "from .cyc_b import b_value\n\ndef a_value() -> int:\n    return b_value()\n",
    )
    _write(
        root / "src" / "pkg" / "cyc_b.py",
        "from .cyc_a import a_value\n\ndef b_value() -> int:\n    return 5\n",
    )
    _write(
        root / "src" / "pkg" / "cyc_consumer.py",
        "from .cyc_a import a_value\n\ndef cyc_use() -> int:\n    return a_value()\n",
    )
    _write(
        root / "src" / "pkg" / "alias_leaf.py",
        "def alias_value() -> int:\n    return 7\n",
    )
    _write(
        root / "src" / "pkg" / "alias_consumer.py",
        "from .alias_leaf import alias_value as aliased\n\n"
        "def alias_use() -> int:\n"
        "    return aliased()\n",
    )

    # TypeScript: re-export chain, barrel of barrels, base 3 modules away via
    # re-exports, cyclic re-exports, alias import and a moved file.
    _write(
        root / "web" / "src" / "chain" / "leaf.ts",
        "export function leafValue(): number { return 1; }\n"
        "export class ChainBase { baseMethod(): number { return 2; } }\n",
    )
    _write(
        root / "web" / "src" / "chain" / "re1.ts",
        "export { leafValue, ChainBase as Base1 } from './leaf';\n",
    )
    _write(
        root / "web" / "src" / "chain" / "re2.ts",
        "export { leafValue as v2, Base1 as Base2 } from './re1';\n",
    )
    _write(
        root / "web" / "src" / "chain" / "re3.ts",
        "export { v2 as v3, Base2 as Base3 } from './re2';\n",
    )
    _write(
        root / "web" / "src" / "chain" / "re4.ts",
        "export { v3 as v4, Base3 as Base4 } from './re3';\n",
    )
    _write(
        root / "web" / "src" / "chain" / "re5.ts",
        "export { v4 as v5, Base4 as Base5 } from './re4';\n",
    )
    _write(
        root / "web" / "src" / "chain" / "consumer.ts",
        "import { v5 } from './re5';\nexport function chainUse(): number { return v5(); }\n",
    )
    _write(
        root / "web" / "src" / "barrels" / "inner" / "index.ts",
        "export * from '../../chain/leaf';\n",
    )
    _write(
        root / "web" / "src" / "barrels" / "index.ts",
        "export * from './inner';\n",
    )
    _write(
        root / "web" / "src" / "barrel_consumer.ts",
        "import { leafValue } from './barrels';\n"
        "export function barrelUse(): number { return leafValue(); }\n",
    )
    _write(
        root / "web" / "src" / "base_consumer.ts",
        "import { Base5 } from './chain/re5';\n"
        "export class Derived extends Base5 {\n"
        "  go(): number { return this.baseMethod(); }\n"
        "}\n",
    )
    _write(
        root / "web" / "src" / "cycle" / "a.ts",
        "export { bAlias as aAlias } from './b';\n",
    )
    _write(
        root / "web" / "src" / "cycle" / "b.ts",
        "export { aAlias as bAlias } from './a';\nexport function bReal(): number { return 1; }\n",
    )
    _write(
        root / "web" / "src" / "cycle" / "consumer.ts",
        "import { aAlias } from './a';\nexport function cycUse(): number { return aAlias(); }\n",
    )
    _write(
        root / "web" / "src" / "alias" / "leaf.ts",
        "export function aliasValue(): number { return 7; }\n",
    )
    _write(
        root / "web" / "src" / "alias" / "consumer.ts",
        "import { aliasValue as aliased } from './leaf';\n"
        "export function aliasUse(): number { return aliased(); }\n",
    )
    _write(
        root / "web" / "src" / "moved" / "original.ts",
        "export function movedFn(): number { return 4; }\n",
    )
    _write(
        root / "web" / "src" / "moved" / "consumer.ts",
        "import { movedFn } from './original';\n"
        "export function movedUse(): number { return movedFn(); }\n",
    )
    for index in range(80):
        _write(
            root / "padding_py" / f"pad_{index}.py",
            f"def pad_{index}() -> int:\n    return {index}\n",
        )
        _write(
            root / "padding_ts" / f"pad_{index}.ts",
            f"export function pad{index}(): number {{ return {index}; }}\n",
        )


def test_adversarial_closure_shapes_match_full_index(tmp_path: Path) -> None:
    root = tmp_path / "adversarial"
    _write_adversarial_closure_project(root)
    languages = (Language.PYTHON, Language.TYPESCRIPT)
    registered = register_project(root, project_id="adversarial", languages=languages)
    connection = open_database(tmp_path / "incremental.db")
    try:
        indexer, _ = build_services(connection, clock=FixedClock())
        assert indexer.index(registered).status == "SUCCEEDED"

        leaf = root / "src" / "pkg" / "leaf.py"
        _write(
            leaf,
            leaf.read_text(encoding="utf-8") + "\ndef leaf_extra() -> int:\n    return 11\n",
        )
        assert indexer.sync(registered).status == "SUCCEEDED"

        inner_leaf = root / "src" / "pkg" / "barrel" / "inner" / "inner_leaf.py"
        _write(
            inner_leaf,
            inner_leaf.read_text(encoding="utf-8")
            + "\ndef barrel_extra() -> int:\n    return 12\n",
        )
        assert indexer.sync(registered).status == "SUCCEEDED"

        base = root / "src" / "pkg" / "deep" / "base.py"
        _write(
            base,
            base.read_text(encoding="utf-8")
            + "\n    def extra_base(self) -> int:\n        return 13\n",
        )
        assert indexer.sync(registered).status == "SUCCEEDED"

        cyc_b = root / "src" / "pkg" / "cyc_b.py"
        _write(
            cyc_b,
            cyc_b.read_text(encoding="utf-8") + "\ndef cyc_extra() -> int:\n    return 14\n",
        )
        assert indexer.sync(registered).status == "SUCCEEDED"

        alias_leaf = root / "src" / "pkg" / "alias_leaf.py"
        _write(
            alias_leaf,
            alias_leaf.read_text(encoding="utf-8") + "\ndef alias_extra() -> int:\n    return 15\n",
        )
        assert indexer.sync(registered).status == "SUCCEEDED"

        ts_leaf = root / "web" / "src" / "chain" / "leaf.ts"
        _write(
            ts_leaf,
            ts_leaf.read_text(encoding="utf-8")
            + "export function leafExtra(): number { return 16; }\n",
        )
        assert indexer.sync(registered).status == "SUCCEEDED"

        ts_cycle_b = root / "web" / "src" / "cycle" / "b.ts"
        _write(
            ts_cycle_b,
            ts_cycle_b.read_text(encoding="utf-8")
            + "export function cycleExtra(): number { return 17; }\n",
        )
        assert indexer.sync(registered).status == "SUCCEEDED"

        ts_alias_leaf = root / "web" / "src" / "alias" / "leaf.ts"
        _write(
            ts_alias_leaf,
            ts_alias_leaf.read_text(encoding="utf-8")
            + "export function aliasExtra(): number { return 18; }\n",
        )
        assert indexer.sync(registered).status == "SUCCEEDED"

        original = root / "web" / "src" / "moved" / "original.ts"
        renamed = root / "web" / "src" / "moved" / "renamed.ts"
        renamed.write_text(original.read_text(encoding="utf-8"), encoding="utf-8")
        original.unlink()
        _write(
            root / "web" / "src" / "moved" / "consumer.ts",
            "import { movedFn as moveAlias } from './renamed';\n"
            "export function movedUse(): number { return moveAlias(); }\n",
        )
        assert indexer.sync(registered).status == "SUCCEEDED"

        incremental = _snapshot(connection, registered.tenant_id, registered.project_id)
        edges = {
            (row["kind"], row["source"], row["target"]) for row in indexed_edge_rows(connection)
        }
        assert ("CALLS", "pkg.chain_consumer.chain_use", "pkg.leaf.leaf_value") in edges
        assert (
            "CALLS",
            "pkg.base_consumer.Consumer.go",
            "pkg.deep.base.DeepBase.base_value",
        ) in edges
        assert (
            "CALLS",
            "web/src/chain/consumer.chainUse",
            "web/src/chain/leaf.leafValue",
        ) in edges
        assert (
            "CALLS",
            "web/src/base_consumer.Derived.go",
            "web/src/chain/leaf.ChainBase.baseMethod",
        ) in edges
    finally:
        connection.close()

    fresh_connection = open_database(tmp_path / "fresh.db")
    try:
        fresh_registered = register_project(root, project_id="adversarial", languages=languages)
        fresh_indexer, _ = build_services(fresh_connection, clock=FixedClock())
        assert fresh_indexer.index(fresh_registered).status == "SUCCEEDED"
        fresh = _snapshot(fresh_connection, fresh_registered.tenant_id, fresh_registered.project_id)
    finally:
        fresh_connection.close()

    for name in incremental:
        assert incremental[name] == fresh[name], name


def _write_synthetic_project(root: Path) -> None:
    _write(root / "src" / "pkg" / "__init__.py", "from .barrel import final_value\n")
    _write(root / "src" / "pkg" / "core" / "__init__.py", "from .leaf import leaf_value\n")
    _write(
        root / "src" / "pkg" / "core" / "leaf.py",
        "class LeafBase:\n"
        "    def run(self) -> int:\n"
        "        return 1\n\n"
        "def leaf_value() -> int:\n"
        "    return 2\n",
    )
    _write(
        root / "src" / "pkg" / "core" / "mid.py",
        "from .leaf import LeafBase as BaseAlias\n"
        "from .leaf import leaf_value as lv\n\n"
        "class MidBase(BaseAlias):\n"
        "    def mid(self) -> int:\n"
        "        return lv()\n",
    )
    _write(
        root / "src" / "pkg" / "core" / "deep.py",
        "from .mid import MidBase as DeepBase\n\n"
        "class Deep(DeepBase):\n"
        "    def deep(self) -> int:\n"
        "        return self.mid()\n",
    )
    _write(
        root / "src" / "pkg" / "core" / "last.py",
        "from .deep import Deep as AliasDeep\n\n"
        "class Last(AliasDeep):\n"
        "    def go(self) -> int:\n"
        "        return self.run()\n",
    )
    _write(root / "src" / "pkg" / "barrel1.py", "from .core.leaf import leaf_value\n")
    _write(root / "src" / "pkg" / "barrel2.py", "from .barrel1 import leaf_value as lv2\n")
    _write(root / "src" / "pkg" / "barrel3.py", "from .barrel2 import lv2 as lv3\n")
    _write(root / "src" / "pkg" / "barrel4.py", "from .barrel3 import lv3 as lv4\n")
    _write(root / "src" / "pkg" / "barrel.py", "from .barrel4 import lv4 as final_value\n")
    _write(
        root / "src" / "pkg" / "consumer.py",
        "from .barrel import final_value\n"
        "from .core.last import Last\n\n"
        "def use_all() -> int:\n"
        "    return final_value() + Last().go()\n",
    )
    _write(
        root / "src" / "pkg" / "cycle_a.py",
        "from .cycle_b import b_func\n\ndef a_func() -> int:\n    return b_func()\n",
    )
    _write(
        root / "src" / "pkg" / "cycle_b.py",
        "from .cycle_a import a_func\n\n"
        "def b_func() -> int:\n"
        "    return a_func() if False else 1\n",
    )
    _write(
        root / "src" / "pkg" / "aliases.py",
        "from .core.leaf import leaf_value as aliased_leaf\n\n"
        "def use_alias() -> int:\n"
        "    return aliased_leaf()\n",
    )
    _write(
        root / "web" / "src" / "a" / "leaf.ts",
        "export function leafValue(): number { return 1; }\n"
        "export class LeafBase { run(): number { return 1; } }\n",
    )
    _write(
        root / "web" / "src" / "a" / "mid.ts",
        "import { LeafBase as BaseAlias, leafValue } from './leaf';\n"
        "export { leafValue as midValue } from './leaf';\n"
        "export class MidBase extends BaseAlias { mid(): number { return leafValue(); } }\n",
    )
    _write(
        root / "web" / "src" / "a" / "deep.ts",
        "import { MidBase as DeepBase } from './mid';\n"
        "export { midValue as deepValue } from './mid';\n"
        "export class Deep extends DeepBase { deep(): number { return this.mid(); } }\n",
    )
    _write(
        root / "web" / "src" / "a" / "deepest.ts",
        "import { Deep as AliasDeep } from './deep';\n"
        "export { deepValue as finalValue } from './deep';\n"
        "export class Last extends AliasDeep { go(): number { return this.run(); } }\n",
    )
    _write(
        root / "web" / "src" / "barrel" / "index.ts",
        "export * from '../a/deepest';\nexport * from './cycle1';\n",
    )
    _write(
        root / "web" / "src" / "barrel" / "cycle1.ts",
        "export { cycleTwo } from './cycle2';\n",
    )
    _write(
        root / "web" / "src" / "barrel" / "cycle2.ts",
        "export { cycleOne } from './cycle1';\nexport function cycleTwo(): number { return 1; }\n",
    )
    _write(
        root / "web" / "src" / "consumer.ts",
        "import { finalValue, Last } from './barrel';\n"
        "import * as leaf from './a/leaf';\n"
        "export function useAll(): number {\n"
        "  return finalValue() + new Last().go() + leaf.leafValue();\n"
        "}\n",
    )


def test_synthetic_reexport_base_and_cycle_chains_match_full_index(tmp_path: Path) -> None:
    root = tmp_path / "synthetic"
    _write_synthetic_project(root)
    languages = (Language.PYTHON, Language.TYPESCRIPT)
    registered = register_project(root, project_id="synthetic", languages=languages)
    connection = open_database(tmp_path / "incremental.db")
    try:
        indexer, _ = build_services(connection, clock=FixedClock())
        assert indexer.index(registered).status == "SUCCEEDED"

        _write(
            root / "src" / "pkg" / "core" / "leaf.py",
            "class LeafBase:\n"
            "    def run(self) -> int:\n"
            "        return 5\n"
            "    def touched(self) -> int:\n"
            "        return 7\n\n"
            "def leaf_value() -> int:\n"
            "    return 2\n\n"
            "def new_leaf_value() -> int:\n"
            "    return 9\n",
        )
        assert indexer.sync(registered).status == "SUCCEEDED"

        _write(
            root / "src" / "pkg" / "barrel.py",
            "from .barrel4 import lv4 as final_value\nfrom .core.leaf import new_leaf_value\n",
        )
        assert indexer.sync(registered).status == "SUCCEEDED"

        _write(
            root / "src" / "pkg" / "consumer.py",
            "from .barrel import final_value, new_leaf_value\n"
            "from .core.last import Last\n\n"
            "def use_all() -> int:\n"
            "    return final_value() + new_leaf_value() + Last().go()\n",
        )
        assert indexer.sync(registered).status == "SUCCEEDED"

        _write(
            root / "web" / "src" / "a" / "leaf.ts",
            "export function leafValue(): number { return 4; }\n"
            "export function extraLeaf(): number { return 8; }\n"
            "export class LeafBase {\n"
            "  run(): number { return 4; }\n"
            "  touched(): number { return 8; }\n"
            "}\n",
        )
        assert indexer.sync(registered).status == "SUCCEEDED"

        _write(
            root / "web" / "src" / "a" / "deepest.ts",
            "import { Deep as AliasDeep } from './deep';\n"
            "export { deepValue as finalValue } from './deep';\n"
            "export { extraLeaf as finalExtra } from './leaf';\n"
            "export class Last extends AliasDeep {\n"
            "  go(): number { return this.run() + this.touched(); }\n"
            "}\n",
        )
        assert indexer.sync(registered).status == "SUCCEEDED"

        _write(
            root / "web" / "src" / "barrel" / "cycle2.ts",
            "export { cycleOne } from './cycle1';\n"
            "export function cycleTwo(): number { return 2; }\n"
            "export function cycleThree(): number { return 3; }\n",
        )
        assert indexer.sync(registered).status == "SUCCEEDED"

        _write(
            root / "web" / "src" / "consumer.ts",
            "import { finalValue, finalExtra, Last, cycleThree } from './barrel';\n"
            "import * as leaf from './a/leaf';\n"
            "export function useAll(): number {\n"
            "  return finalValue() + finalExtra() + new Last().go()\n"
            "    + cycleThree() + leaf.leafValue();\n"
            "}\n",
        )
        assert indexer.sync(registered).status == "SUCCEEDED"

        leaf_path = root / "src" / "pkg" / "core" / "leaf.py"
        saved_leaf = leaf_path.read_text(encoding="utf-8")
        leaf_path.unlink()
        assert indexer.sync(registered).status == "SUCCEEDED"
        _write(leaf_path, saved_leaf)
        assert indexer.sync(registered).status == "SUCCEEDED"
        incremental = _snapshot(connection, registered.tenant_id, registered.project_id)
    finally:
        connection.close()

    fresh_connection = open_database(tmp_path / "fresh.db")
    try:
        fresh_registered = register_project(root, project_id="synthetic", languages=languages)
        fresh_indexer, _ = build_services(fresh_connection, clock=FixedClock())
        assert fresh_indexer.index(fresh_registered).status == "SUCCEEDED"
        fresh = _snapshot(fresh_connection, fresh_registered.tenant_id, fresh_registered.project_id)
    finally:
        fresh_connection.close()

    for name in incremental:
        assert incremental[name] == fresh[name], name
    assert incremental["symbols"]
    assert incremental["edges"]


def _write_python_star_import_project(root: Path) -> None:
    # Python star-import re-export shapes: package barrel, __all__-restricted
    # star, nested star chain and a star-import cycle. The Python resolver
    # deliberately ignores `from M import *` bindings, so the scoped sync
    # closure does not follow them either; both modes must agree with every
    # star-imported name left unresolved.
    _write(root / "pkg" / "__init__.py", "from .a import *\n")
    _write(root / "pkg" / "a.py", "def shared_name() -> int:\n    return 1\n")
    _write(
        root / "pkg" / "consumer.py",
        "from pkg import shared_name\n\ndef use_barrel() -> int:\n    return shared_name()\n",
    )
    _write(
        root / "allpkg" / "__init__.py",
        "__all__ = ['restricted_name']\nfrom .b import *\n",
    )
    _write(
        root / "allpkg" / "b.py",
        "def restricted_name() -> int:\n    return 2\n\ndef hidden_name() -> int:\n    return 3\n",
    )
    _write(
        root / "allpkg" / "consumer.py",
        "from allpkg import restricted_name\n\n"
        "def use_restricted() -> int:\n    return restricted_name()\n",
    )
    _write(root / "nested" / "__init__.py", "from .inner import *\n")
    _write(root / "nested" / "inner" / "__init__.py", "from .leaf import *\n")
    _write(
        root / "nested" / "inner" / "leaf.py",
        "def nested_name() -> int:\n    return 4\n",
    )
    _write(
        root / "nested" / "consumer.py",
        "from nested import nested_name\n\ndef use_nested() -> int:\n    return nested_name()\n",
    )
    _write(root / "cycle" / "__init__.py", "from .left import *\n")
    _write(
        root / "cycle" / "left.py",
        "from .right import *\n\ndef left_name() -> int:\n    return 5\n",
    )
    _write(
        root / "cycle" / "right.py",
        "from .left import *\n\ndef right_name() -> int:\n    return 6\n",
    )
    _write(
        root / "cycle" / "consumer.py",
        "from cycle import right_name\n\ndef use_cycle() -> int:\n    return right_name()\n",
    )
    # Padding keeps a one-file sync below the 25% closure size bound, so the
    # scoped closure path is exercised instead of the full-index fallback.
    for index in range(40):
        _write(
            root / "padding" / f"pad_{index}.py",
            f"def pad_{index}() -> int:\n    return {index}\n",
        )


def test_python_star_import_closure_shapes_match_full_index_and_stay_unresolved(
    tmp_path: Path,
) -> None:
    root = tmp_path / "star-imports"
    _write_python_star_import_project(root)
    languages = (Language.PYTHON,)
    registered = register_project(root, project_id="star-imports", languages=languages)
    connection = open_database(tmp_path / "incremental.db")
    try:
        indexer, _ = build_services(connection, clock=FixedClock())
        assert indexer.index(registered).status == "SUCCEEDED"

        _write(
            root / "pkg" / "a.py",
            "def shared_name() -> int:\n    return 11\n\ndef added_name() -> int:\n    return 12\n",
        )
        assert indexer.sync(registered).status == "SUCCEEDED"
        _write(
            root / "allpkg" / "b.py",
            "def restricted_name() -> int:\n    return 22\n\n"
            "def hidden_name() -> int:\n    return 23\n",
        )
        assert indexer.sync(registered).status == "SUCCEEDED"
        _write(
            root / "nested" / "inner" / "leaf.py",
            "def nested_name() -> int:\n    return 44\n",
        )
        assert indexer.sync(registered).status == "SUCCEEDED"
        _write(
            root / "cycle" / "right.py",
            "from .left import *\n\ndef right_name() -> int:\n    return 66\n",
        )
        assert indexer.sync(registered).status == "SUCCEEDED"

        incremental = _snapshot(connection, registered.tenant_id, registered.project_id)
        unresolved_names = {
            str(row[0])
            for row in connection.execute(
                """
                SELECT u.name
                FROM code_unresolved_refs u
                WHERE u.tenant_id = ? AND u.project_id = ?
                  AND u.kind = 'CALLS' AND u.reason = 'no_definition'
                """,
                (registered.tenant_id, registered.project_id),
            ).fetchall()
        }
        assert {
            "shared_name",
            "restricted_name",
            "nested_name",
            "right_name",
        } <= unresolved_names
        star_call_edges = connection.execute(
            """
            SELECT source.qualified_name, target.qualified_name
            FROM code_edges e
            JOIN code_symbols source
              ON source.id = e.source_symbol_id
             AND source.tenant_id = e.tenant_id
             AND source.project_id = e.project_id
            JOIN code_symbols target
              ON target.id = e.target_symbol_id
             AND target.tenant_id = e.tenant_id
             AND target.project_id = e.project_id
            WHERE e.tenant_id = ? AND e.project_id = ?
              AND e.edge_kind = 'CALLS'
            """,
            (registered.tenant_id, registered.project_id),
        ).fetchall()
        assert not any(
            target.endswith((".shared_name", ".restricted_name", ".nested_name", ".right_name"))
            for _source, target in star_call_edges
        )
    finally:
        connection.close()

    fresh_connection = open_database(tmp_path / "fresh.db")
    try:
        fresh_registered = register_project(root, project_id="star-imports", languages=languages)
        fresh_indexer, _ = build_services(fresh_connection, clock=FixedClock())
        assert fresh_indexer.index(fresh_registered).status == "SUCCEEDED"
        fresh = _snapshot(fresh_connection, fresh_registered.tenant_id, fresh_registered.project_id)
    finally:
        fresh_connection.close()

    for name in incremental:
        assert incremental[name] == fresh[name], name
    assert incremental["unresolved"]


class _RepoEditor:
    def __init__(self, root: Path, rng: random.Random) -> None:
        self.root = root
        self.rng = rng
        self.files = sorted(
            path.relative_to(root).as_posix()
            for path in root.rglob("*.py")
            if "__pycache__" not in path.parts
        )
        self.deleted: dict[str, str] = {}
        self.counter = 0

    def _pick(self, *, allow_init: bool = True) -> str:
        choices = [path for path in self.files if allow_init or not path.endswith("__init__.py")]
        assert choices
        return self.rng.choice(choices)

    def _next(self) -> int:
        self.counter += 1
        return self.counter

    def apply(self, operation: str) -> None:
        if operation == "rename_def":
            relative = self._pick()
            path = self.root / relative
            source = path.read_text(encoding="utf-8")
            match = re.search(r"\bdef\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(", source)
            if match is None:
                self.apply("add_import")
                return
            old = match.group(1)
            new = f"sync_renamed_{self._next()}"
            path.write_text(re.sub(rf"\b{re.escape(old)}\b", new, source), encoding="utf-8")
            return
        if operation == "add_import":
            relative = self._pick(allow_init=False)
            path = self.root / relative
            alias = f"_sync_alias_{self._next()}"
            source = path.read_text(encoding="utf-8")
            if not source.endswith("\n"):
                source += "\n"
            path.write_text(
                source
                + f"from mnemora.code_intel.paths import validate_relative_path as {alias}\n",
                encoding="utf-8",
            )
            return
        if operation == "append_func":
            relative = self._pick(allow_init=False)
            path = self.root / relative
            number = self._next()
            source = path.read_text(encoding="utf-8")
            if not source.endswith("\n"):
                source += "\n"
            path.write_text(
                source + f"\ndef sync_generated_{number}() -> int:\n    return {number}\n",
                encoding="utf-8",
            )
            return
        if operation == "delete":
            relative = self._pick(allow_init=False)
            path = self.root / relative
            self.deleted[relative] = path.read_text(encoding="utf-8")
            path.unlink()
            return
        if operation == "readd":
            relative = sorted(self.deleted)[0]
            content = self.deleted.pop(relative)
            path = self.root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
            return
        raise AssertionError(operation)


def test_backend_src_sync_matches_full_index_after_10_random_edits(tmp_path: Path) -> None:
    source = Path(__file__).resolve().parents[1] / "src"
    root = tmp_path / "backend-src"
    shutil.copytree(source, root, ignore=shutil.ignore_patterns("__pycache__"))
    languages = (Language.PYTHON,)
    rng = random.Random(SEED)
    editor = _RepoEditor(root, rng)
    operations = ["rename_def", "add_import", "delete", "readd"] + [
        rng.choice(["rename_def", "add_import", "append_func"]) for _ in range(6)
    ]
    registered = register_project(root, project_id="backend-src", languages=languages)
    connection = open_database(tmp_path / "incremental.db")
    try:
        indexer, _ = build_services(connection, clock=FixedClock())
        initial = indexer.index(registered)
        assert initial.status == "SUCCEEDED"
        for step, operation in enumerate(operations, start=1):
            editor.apply(operation)
            result = indexer.sync(registered)
            assert result.status == "SUCCEEDED", (step, operation, result)
        incremental = _snapshot(connection, registered.tenant_id, registered.project_id)
    finally:
        connection.close()

    fresh_connection = open_database(tmp_path / "fresh.db")
    try:
        fresh_registered = register_project(root, project_id="backend-src", languages=languages)
        fresh_indexer, _ = build_services(fresh_connection, clock=FixedClock())
        fresh_result = fresh_indexer.index(fresh_registered)
        assert fresh_result.status == "SUCCEEDED"
        fresh = _snapshot(fresh_connection, fresh_registered.tenant_id, fresh_registered.project_id)
    finally:
        fresh_connection.close()

    for name in incremental:
        assert incremental[name] == fresh[name], name
    assert incremental["symbols"]
