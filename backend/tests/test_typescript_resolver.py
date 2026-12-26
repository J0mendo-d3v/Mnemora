"""TypeScript/TSX/JavaScript/JSX resolver and corpus tests (S3, S6, S7, S14, D9)."""

from pathlib import Path
from typing import Any

from code_corpus_support import expected_manifest, materialize_project
from mnemora.code_intel import (
    EXTENSION_LANGUAGES,
    IndexedFile,
    IndexedSymbol,
    ProjectIndex,
    ResolutionConfidence,
    ResolutionResult,
    SymbolKind,
    symbol_id,
)
from mnemora.infra.codeintel.typescript_extractor import TypeScriptExtractor
from mnemora.infra.codeintel.typescript_resolver import TypeScriptResolver

TENANT_ID = "tenant-test"
PROJECT_ID = "typescript_project"
NON_DEFINITIVE = {
    ResolutionConfidence.AMBIGUOUS,
    ResolutionConfidence.UNRESOLVED,
    ResolutionConfidence.UNSUPPORTED_DYNAMIC,
}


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


def _build_index(extractions: list[Any]) -> ProjectIndex:
    files: list[IndexedFile] = []
    symbols: list[IndexedSymbol] = []
    for result in extractions:
        files.append(IndexedFile(result.relative_path, result.language))
        key_to_id = {
            symbol.local_key: symbol_id(
                TENANT_ID,
                PROJECT_ID,
                result.relative_path,
                symbol.kind,
                symbol.qualified_name,
            )
            for symbol in result.symbols
        }
        for symbol in result.symbols:
            symbols.append(
                IndexedSymbol(
                    symbol_id=key_to_id[symbol.local_key],
                    relative_path=result.relative_path,
                    kind=symbol.kind,
                    name=symbol.name,
                    qualified_name=symbol.qualified_name,
                    parent_symbol_id=(
                        key_to_id[symbol.parent_key] if symbol.parent_key is not None else None
                    ),
                    exported=symbol.exported,
                )
            )
    return ProjectIndex(
        tenant_id=TENANT_ID,
        project_id=PROJECT_ID,
        files=tuple(files),
        symbols=tuple(symbols),
    )


def _catalog(extractions: list[Any]) -> dict[str, str]:
    catalog: dict[str, str] = {}
    for result in extractions:
        for symbol in result.symbols:
            sid = symbol_id(
                TENANT_ID,
                PROJECT_ID,
                result.relative_path,
                symbol.kind,
                symbol.qualified_name,
            )
            catalog[sid] = symbol.qualified_name
    return catalog


def _edge_rows(result: ResolutionResult, catalog: dict[str, str]) -> list[dict[str, str]]:
    return [
        {
            "kind": edge.edge_kind.value,
            "source": catalog[edge.source_symbol_id],
            "target": catalog[edge.target_symbol_id],
            "confidence": edge.confidence.value,
        }
        for edge in result.edges
    ]


def _unresolved_rows(result: ResolutionResult, catalog: dict[str, str]) -> list[dict[str, Any]]:
    return [
        {
            "kind": ref.reference_kind.value,
            "source": catalog[ref.source_symbol_id],
            "name": ref.target,
            "confidence": ref.confidence.value,
            "reason": ref.reason.value,
            "candidates": sorted(catalog[candidate] for candidate in ref.candidates),
        }
        for ref in result.unresolved
    ]


def _edge_key(row: dict[str, Any]) -> tuple[Any, ...]:
    return (row["kind"], row["source"], row["target"], row["confidence"])


def _unresolved_key(row: dict[str, Any]) -> tuple[Any, ...]:
    return (
        row["kind"],
        row["source"],
        row["name"],
        row["confidence"],
        row["reason"],
        tuple(row["candidates"]),
    )


def _resolve_sources(
    sources: dict[str, bytes],
) -> tuple[list[Any], ResolutionResult, ProjectIndex]:
    extractor = TypeScriptExtractor()
    extractions = [extractor.extract(source, path) for path, source in sorted(sources.items())]
    index = _build_index(extractions)
    result = TypeScriptResolver().resolve(extractions, index)
    return extractions, result, index


def _resolved_names(
    extractions: list[Any], result: ResolutionResult
) -> tuple[set[tuple[str, str, str, str]], set[tuple[Any, ...]]]:
    catalog = _catalog(extractions)
    edges = {
        (row["kind"], row["source"], row["target"], row["confidence"])
        for row in _edge_rows(result, catalog)
    }
    unresolved = {_unresolved_key(row) for row in _unresolved_rows(result, catalog)}
    return edges, unresolved


def test_corpus_resolution_matches_manifest(tmp_path: Path) -> None:
    manifest = expected_manifest("typescript_project")
    project_root = materialize_project("typescript_project", tmp_path)
    skipped = {entry["file"] for entry in manifest["skipped"]}
    extractor = TypeScriptExtractor()
    extractions = [
        extractor.extract(path.read_bytes(), path.relative_to(project_root).as_posix())
        for path in _source_files(project_root, skipped)
    ]
    index = _build_index(extractions)
    resolver = TypeScriptResolver()
    result = resolver.resolve(extractions, index)
    catalog = _catalog(extractions)

    actual_edges = sorted(_edge_rows(result, catalog), key=_edge_key)
    expected_edges = sorted(manifest["resolved_edges"], key=_edge_key)
    assert actual_edges == expected_edges
    identities = [(row["kind"], row["source"], row["target"]) for row in actual_edges]
    assert len(set(identities)) == len(identities)

    actual_unresolved = sorted(_unresolved_rows(result, catalog), key=_unresolved_key)
    expected_unresolved = sorted(manifest["unresolved_refs"], key=_unresolved_key)
    assert actual_unresolved == expected_unresolved
    unresolved_identities = [
        (row["kind"], row["source"], row["name"], row["confidence"], row["reason"])
        for row in actual_unresolved
    ]
    assert len(set(unresolved_identities)) == len(unresolved_identities)

    actual_errors = sorted(
        (item.relative_path, "PARTIAL" if item.partial else "PARSE_ERROR")
        for item in extractions
        if item.errors
    )
    expected_errors = sorted((entry["file"], entry["status"]) for entry in manifest["errors"])
    assert actual_errors == expected_errors

    second = resolver.resolve(extractions, index)
    assert second == result
    assert len(second.edges) == len(actual_edges)


def test_barrel_chain_and_cyclic_barrels_terminate() -> None:
    extractions, result, _ = _resolve_sources(
        {
            "src/a.ts": b"export function target(): void {}\n",
            "src/barrel1.ts": b"export * from './a';\n",
            "src/barrel2.ts": b"export * from './barrel1';\n",
            "src/main.ts": (
                b"import { target } from './barrel2';\nexport function run(): void { target(); }\n"
            ),
            "src/cycle1.ts": (
                b"export * from './cycle2';\nexport function fromCycle1(): void {}\n"
            ),
            "src/cycle2.ts": (
                b"export * from './cycle1';\nexport function fromCycle2(): void {}\n"
            ),
            "src/cycler.ts": (
                b"import { fromCycle2 } from './cycle1';\n"
                b"export function runCycle(): void { fromCycle2(); }\n"
            ),
        }
    )
    edges, unresolved = _resolved_names(extractions, result)
    assert (
        "CALLS",
        "src/main.run",
        "src/a.target",
        "RESOLVED_STATIC",
    ) in edges
    assert (
        "CALLS",
        "src/cycler.runCycle",
        "src/cycle2.fromCycle2",
        "RESOLVED_STATIC",
    ) in edges
    assert unresolved == set()


def test_default_vs_named_export_and_alias() -> None:
    extractions, result, _ = _resolve_sources(
        {
            "src/a.ts": (
                b"export default function make(): void {}\nexport function named(): void {}\n"
            ),
            "src/main.ts": (
                b"import makeDefault from './a';\n"
                b"import { named as alias } from './a';\n"
                b"export function run(): void { makeDefault(); alias(); }\n"
            ),
            "src/bad.ts": (
                b"import { make } from './a';\nexport function badUse(): void { make(); }\n"
            ),
        }
    )
    edges, unresolved = _resolved_names(extractions, result)
    assert ("CALLS", "src/main.run", "src/a.make", "RESOLVED_EXACT") in edges
    assert ("CALLS", "src/main.run", "src/a.named", "RESOLVED_EXACT") in edges
    assert (
        "CALLS",
        "src/bad.badUse",
        "make",
        "UNRESOLVED",
        "no_definition",
        (),
    ) in unresolved


def test_js_specifier_maps_to_ts_and_directory_index_resolves() -> None:
    extractions, result, _ = _resolve_sources(
        {
            "src/a.ts": b"export function f(): void {}\n",
            "src/feature/index.ts": b"export function g(): void {}\n",
            "src/main.ts": (
                b"import { f } from './a.js';\n"
                b"import { g } from './feature';\n"
                b"export function run(): void { f(); g(); }\n"
            ),
        }
    )
    edges, unresolved = _resolved_names(extractions, result)
    assert (
        "IMPORTS",
        "src/main",
        "src/a",
        "RESOLVED_EXACT",
    ) in edges
    assert (
        "IMPORTS",
        "src/main",
        "src/feature/index",
        "RESOLVED_EXACT",
    ) in edges
    assert ("CALLS", "src/main.run", "src/a.f", "RESOLVED_EXACT") in edges
    assert ("CALLS", "src/main.run", "src/feature/index.g", "RESOLVED_EXACT") in edges
    assert unresolved == set()


def test_class_extends_implements_and_inherited_this_lookup() -> None:
    extractions, result, _ = _resolve_sources(
        {
            "src/base.ts": (
                b"export class Base {\n"
                b"  audit(): void {}\n"
                b"}\n"
                b"export interface Repo {\n"
                b"  save(): void;\n"
                b"}\n"
            ),
            "src/service.ts": (
                b"import { Base, Repo } from './base';\n"
                b"export class Service extends Base implements Repo {\n"
                b"  save(): void { this.audit(); }\n"
                b"}\n"
            ),
        }
    )
    edges, unresolved = _resolved_names(extractions, result)
    assert ("EXTENDS", "src/service.Service", "src/base.Base", "RESOLVED_EXACT") in edges
    assert ("IMPLEMENTS", "src/service.Service", "src/base.Repo", "RESOLVED_EXACT") in edges
    assert (
        "CALLS",
        "src/service.Service.save",
        "src/base.Base.audit",
        "RESOLVED_STATIC",
    ) in edges
    assert unresolved == set()


def test_ambiguous_duplicate_export_and_dynamic_import() -> None:
    extractions, result, _ = _resolve_sources(
        {
            "src/left.ts": b"export function shared(): void {}\n",
            "src/right.ts": b"export function shared(): void {}\n",
            "src/dupes.ts": (b"export * from './left';\nexport * from './right';\n"),
            "src/main.ts": (
                b"import { shared } from './dupes';\n"
                b"export async function run(): Promise<void> {\n"
                b"  shared();\n"
                b"  await import('./left');\n"
                b"}\n"
            ),
        }
    )
    edges, unresolved = _resolved_names(extractions, result)
    assert ("CALLS", "src/main.run", "src/left.shared", "RESOLVED_STATIC") not in edges
    assert (
        "CALLS",
        "src/main.run",
        "shared",
        "AMBIGUOUS",
        "multiple_candidates",
        ("src/left.shared", "src/right.shared"),
    ) in unresolved
    assert (
        "CALLS",
        "src/main.run",
        "import",
        "UNSUPPORTED_DYNAMIC",
        "dynamic_dispatch",
        (),
    ) in unresolved
    assert not any(row[0] == "IMPORTS" and row[2] == "src/left" for row in edges)


def test_tsx_component_extracts_and_resolves_calls_from_jsx_expressions() -> None:
    extractions, result, _ = _resolve_sources(
        {
            "src/format.ts": b"export function formatLabel(v: string): string { return v; }\n",
            "src/Widget.tsx": (
                b"import { formatLabel } from './format';\n"
                b"export function Widget(props: { label: string }) {\n"
                b"  return <span>{formatLabel(props.label)}</span>;\n"
                b"}\n"
            ),
        }
    )
    edges, unresolved = _resolved_names(extractions, result)
    assert (
        "CALLS",
        "src/Widget.Widget",
        "src/format.formatLabel",
        "RESOLVED_EXACT",
    ) in edges
    assert unresolved == set()
    widget_symbols = [
        symbol.kind
        for item in extractions
        if item.relative_path == "src/Widget.tsx"
        for symbol in item.symbols
    ]
    assert SymbolKind.MODULE in widget_symbols
    assert SymbolKind.FUNCTION in widget_symbols


def test_local_class_static_member_call_adds_edge_without_unresolved() -> None:
    extractions, result, _ = _resolve_sources(
        {
            "src/probe.ts": (
                b"export class ProbeMath {\n"
                b"  static add(a: number, b: number): number {\n"
                b"    return a + b;\n"
                b"  }\n"
                b"}\n"
                b"export class ProbeUser {\n"
                b"  run(): number {\n"
                b"    return ProbeMath.add(1, 2);\n"
                b"  }\n"
                b"}\n"
            ),
        }
    )
    edges, unresolved = _resolved_names(extractions, result)
    assert (
        "CALLS",
        "src/probe.ProbeUser.run",
        "src/probe.ProbeMath.add",
        "RESOLVED_EXACT",
    ) in edges
    assert unresolved == set()


def test_this_field_method_call_resolves_through_declared_field_type() -> None:
    extractions, result, _ = _resolve_sources(
        {
            "src/spend.ts": (
                b"export class SpendReporter {\n"
                b"  report(): void {}\n"
                b"}\n"
                b"export class Service {\n"
                b"  private reporter: SpendReporter;\n"
                b"  constructor(private readonly secondary: SpendReporter) {}\n"
                b"  run(): void {\n"
                b"    this.reporter.report();\n"
                b"  }\n"
                b"  runSecondary(): void {\n"
                b"    this.secondary.report();\n"
                b"  }\n"
                b"}\n"
                b"export class UnresolvedService {\n"
                b"  run(): void {\n"
                b"    this.missing.report();\n"
                b"  }\n"
                b"}\n"
            ),
        }
    )
    edges, unresolved = _resolved_names(extractions, result)
    assert (
        "CALLS",
        "src/spend.Service.run",
        "src/spend.SpendReporter.report",
        "RESOLVED_EXACT",
    ) in edges
    assert (
        "CALLS",
        "src/spend.Service.runSecondary",
        "src/spend.SpendReporter.report",
        "RESOLVED_EXACT",
    ) in edges
    assert (
        "CALLS",
        "src/spend.UnresolvedService.run",
        "this.missing.report",
        "UNRESOLVED",
        "no_definition",
        (),
    ) in unresolved
    assert not any(
        edge[0] == "CALLS" and edge[1] == "src/spend.UnresolvedService.run" for edge in edges
    )


def test_parameter_field_method_call_resolves_through_optional_interface_field() -> None:
    extractions, result, _ = _resolve_sources(
        {
            "src/spend.ts": (
                b"export class SpendReporter {\n"
                b"  report(): void {}\n"
                b"}\n"
                b"export interface SessionIndexDeps {\n"
                b"  readonly spend?: SpendReporter | undefined;\n"
                b"}\n"
            ),
            "src/session-index.ts": (
                b"import { SessionIndexDeps } from './spend';\n"
                b"export function createSessionIndex(deps: SessionIndexDeps): () => void {\n"
                b"  function recordInjection(): void {\n"
                b"    deps.spend?.report();\n"
                b"  }\n"
                b"  return recordInjection;\n"
                b"}\n"
            ),
        }
    )
    edges, unresolved = _resolved_names(extractions, result)
    assert (
        "CALLS",
        "src/session-index.createSessionIndex.recordInjection",
        "src/spend.SpendReporter.report",
        "RESOLVED_EXACT",
    ) in edges
    assert unresolved == set()


def test_parameter_field_method_call_resolves_alias_class_and_same_file_types() -> None:
    extractions, result, _ = _resolve_sources(
        {
            "src/deps.ts": (
                b"export class Reporter {\n"
                b"  report(): void {}\n"
                b"}\n"
                b"export type AliasDeps = {\n"
                b"  readonly reporter?: Reporter;\n"
                b"};\n"
                b"export class ClassDeps {\n"
                b"  readonly reporter: Reporter | undefined;\n"
                b"}\n"
            ),
            "src/use.ts": (
                b"import { AliasDeps, ClassDeps } from './deps';\n"
                b"export interface LocalDeps {\n"
                b"  reporter?: LocalReporter;\n"
                b"}\n"
                b"export class LocalReporter {\n"
                b"  report(): void {}\n"
                b"}\n"
                b"export function useAlias(deps: AliasDeps): void {\n"
                b"  deps.reporter?.report();\n"
                b"}\n"
                b"export function useClass(deps: ClassDeps): void {\n"
                b"  deps.reporter?.report();\n"
                b"}\n"
                b"export function useLocal(deps: LocalDeps): void {\n"
                b"  deps.reporter.report();\n"
                b"}\n"
            ),
        }
    )
    edges, unresolved = _resolved_names(extractions, result)
    assert (
        "CALLS",
        "src/use.useAlias",
        "src/deps.Reporter.report",
        "RESOLVED_EXACT",
    ) in edges
    assert (
        "CALLS",
        "src/use.useClass",
        "src/deps.Reporter.report",
        "RESOLVED_EXACT",
    ) in edges
    assert (
        "CALLS",
        "src/use.useLocal",
        "src/use.LocalReporter.report",
        "RESOLVED_EXACT",
    ) in edges
    assert unresolved == set()


def test_parameter_field_method_call_unknowns_stay_unresolved_without_name_only_edge() -> None:
    extractions, result, _ = _resolve_sources(
        {
            "src/unresolved.ts": (
                b"export class SpendReporter {\n"
                b"  report(): void {}\n"
                b"}\n"
                b"export class OtherReporter {\n"
                b"  ghost(): void {}\n"
                b"}\n"
                b"export interface Deps {\n"
                b"  spend?: SpendReporter;\n"
                b"}\n"
                b"export function unknownParam(deps: MissingDeps): void {\n"
                b"  deps.spend.report();\n"
                b"}\n"
                b"export function unknownField(deps: Deps): void {\n"
                b"  deps.unknown.report();\n"
                b"}\n"
                b"export function unknownMember(deps: Deps): void {\n"
                b"  deps.spend.ghost();\n"
                b"}\n"
            ),
        }
    )
    edges, unresolved = _resolved_names(extractions, result)
    assert (
        "CALLS",
        "src/unresolved.unknownParam",
        "deps.spend.report",
        "UNRESOLVED",
        "no_definition",
        (),
    ) in unresolved
    assert (
        "CALLS",
        "src/unresolved.unknownField",
        "deps.unknown.report",
        "UNRESOLVED",
        "no_definition",
        (),
    ) in unresolved
    assert (
        "CALLS",
        "src/unresolved.unknownMember",
        "deps.spend.ghost",
        "UNRESOLVED",
        "no_definition",
        (),
    ) in unresolved
    assert not any(edge[0] == "CALLS" for edge in edges)
