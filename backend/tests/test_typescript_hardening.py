"""Regression tests for TypeScript extractor/resolver hardening (T3, D9)."""

from __future__ import annotations

import time
from typing import Any

from mnemora.code_intel import (
    IndexedFile,
    IndexedSymbol,
    Language,
    ProjectIndex,
    ReferenceKind,
    ResolutionConfidence,
    ResolutionResult,
    SymbolKind,
    symbol_id,
)
from mnemora.infra.codeintel.typescript_extractor import TypeScriptExtractor
from mnemora.infra.codeintel.typescript_resolver import TypeScriptResolver

TENANT_ID = "tenant-hardening"
PROJECT_ID = "hardening"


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


def _resolve_sources(sources: dict[str, bytes]) -> tuple[list[Any], ResolutionResult]:
    extractor = TypeScriptExtractor()
    extractions = [extractor.extract(source, path) for path, source in sorted(sources.items())]
    index = _build_index(extractions)
    result = TypeScriptResolver().resolve(extractions, index)
    return extractions, result


def _edges(extractions: list[Any], result: ResolutionResult) -> set[tuple[str, str, str, str]]:
    catalog = _catalog(extractions)
    return {
        (
            edge.edge_kind.value,
            catalog[edge.source_symbol_id],
            catalog[edge.target_symbol_id],
            edge.confidence.value,
        )
        for edge in result.edges
    }


def _unresolved(
    extractions: list[Any], result: ResolutionResult
) -> set[tuple[str, str, str, str, str]]:
    catalog = _catalog(extractions)
    return {
        (
            item.reference_kind.value,
            catalog[item.source_symbol_id],
            item.target,
            item.confidence.value,
            item.reason.value,
        )
        for item in result.unresolved
    }


def test_default_export_expressions_resolve_and_keep_inner_references() -> None:
    sources = {
        "src/widget.ts": (b"function Widget(): void {}\nexport default memo(Widget);\n"),
        "src/app.ts": (
            b"function App(): void {}\n"
            b"function mapState(): void {}\n"
            b"export default connect(mapState)(App);\n"
        ),
        "src/forward.ts": (b"function Fancy(): void {}\nexport default React.forwardRef(Fancy);\n"),
        "src/object.ts": (
            b"export function load(): number { return 1; }\nexport default { load: load() };\n"
        ),
        "src/anon_fn.ts": (
            b"export function ping(): void {}\nexport default function () { ping(); }\n"
        ),
        "src/anon_arrow.ts": (b"export function pong(): void {}\nexport default () => pong();\n"),
        "src/anon_class.ts": (
            b"export function ping(): void {}\nexport default class { run(): void { ping(); } }\n"
        ),
        "src/consumer.ts": (
            b"import Wrapped from './widget';\n"
            b"import AppDefault from './app';\n"
            b"import Fancy from './forward';\n"
            b"import config from './object';\n"
            b"import anonFn from './anon_fn';\n"
            b"import anonArrow from './anon_arrow';\n"
            b"import anonClass from './anon_class';\n"
            b"export function run(): void {\n"
            b"  Wrapped();\n"
            b"  AppDefault();\n"
            b"  Fancy();\n"
            b"  config();\n"
            b"  anonFn();\n"
            b"  anonArrow();\n"
            b"  anonClass();\n"
            b"}\n"
        ),
    }
    extractions, result = _resolve_sources(sources)
    by_path = {item.relative_path: item for item in extractions}
    for item in extractions:
        assert item.errors == (), (item.relative_path, item.errors)
        keys = [symbol.local_key for symbol in item.symbols]
        assert len(set(keys)) == len(keys)

    edges = _edges(extractions, result)
    assert (
        "EXPORTS",
        "src/widget",
        "src/widget.Widget",
        ResolutionConfidence.RESOLVED_STATIC.value,
    ) in edges
    assert (
        "CALLS",
        "src/consumer.run",
        "src/widget.Widget",
        ResolutionConfidence.RESOLVED_STATIC.value,
    ) in edges
    assert (
        "EXPORTS",
        "src/app",
        "src/app.App",
        ResolutionConfidence.RESOLVED_STATIC.value,
    ) in edges
    assert (
        "CALLS",
        "src/consumer.run",
        "src/app.App",
        ResolutionConfidence.RESOLVED_STATIC.value,
    ) in edges
    assert (
        "EXPORTS",
        "src/forward",
        "src/forward.Fancy",
        ResolutionConfidence.RESOLVED_STATIC.value,
    ) in edges

    for path in ("src/object.ts", "src/anon_fn.ts", "src/anon_arrow.ts", "src/anon_class.ts"):
        module = path.rsplit(".", 1)[0]
        default_symbols = [
            symbol
            for symbol in by_path[path].symbols
            if symbol.kind is SymbolKind.CONSTANT
            and symbol.name == "default"
            and symbol.qualified_name == f"{module}.default"
        ]
        assert len(default_symbols) == 1
        exported = {
            ref.target
            for ref in by_path[path].references
            if ref.kind is ReferenceKind.EXPORTS and ref.extra.get("export_name") == "default"
        }
        assert "default" in exported
        assert (
            "EXPORTS",
            module,
            f"{module}.default",
            ResolutionConfidence.RESOLVED_EXACT.value,
        ) in edges

    assert (
        "CALLS",
        "src/consumer.run",
        "src/object.default",
        ResolutionConfidence.RESOLVED_EXACT.value,
    ) in edges
    for path, target in (
        ("src/anon_fn.ts", "ping"),
        ("src/anon_arrow.ts", "pong"),
        ("src/anon_class.ts", "ping"),
    ):
        assert any(
            ref.kind is ReferenceKind.CALLS and ref.target == target
            for ref in by_path[path].references
        ), (path, target)
    assert any(
        ref.kind is ReferenceKind.CALLS and ref.target == "load"
        for ref in by_path["src/object.ts"].references
    )


def test_duplicate_declarations_merge_or_record_note() -> None:
    source = b"""\
export function overloaded(x: string): void;
export function overloaded(x: any): void {
  console.log(x);
}

export class Worker {
  run(x: string): void;
  run(x: any): void {
    this.finish();
  }
  finish(): void {}
}

export interface Options {
  first: string;
}

export interface Options {
  second: number;
}

export class Merged {
  go(): void {}
}

export namespace Merged {
  export function helper(): void {}
}
"""
    lines = source.decode().splitlines()
    first_overload_line = next(i + 1 for i, line in enumerate(lines) if "x: string" in line)
    overload_end_line = next(i + 1 for i, line in enumerate(lines) if "console.log(x);" in line) + 1
    first_run_line = next(i + 1 for i, line in enumerate(lines) if "run(x: string)" in line)
    run_end_line = next(i + 1 for i, line in enumerate(lines) if "this.finish();" in line) + 1
    second_options_end = next(i + 1 for i, line in enumerate(lines) if "second: number" in line) + 1

    result = TypeScriptExtractor().extract(source, "src/merge.ts")
    keys = [symbol.local_key for symbol in result.symbols]
    identities = [(symbol.kind, symbol.qualified_name) for symbol in result.symbols]
    assert len(set(keys)) == len(keys)
    assert len(set(identities)) == len(identities)

    by_qualified = {symbol.qualified_name: symbol for symbol in result.symbols}

    overloaded = by_qualified["src/merge.overloaded"]
    assert overloaded.kind is SymbolKind.FUNCTION
    assert overloaded.span.start_line == first_overload_line
    assert overloaded.span.end_line == overload_end_line
    assert overloaded.signature is not None and "x: string" in overloaded.signature

    run = by_qualified["src/merge.Worker.run"]
    assert run.kind is SymbolKind.METHOD
    assert run.span.start_line == first_run_line
    assert run.span.end_line == run_end_line
    assert run.signature is not None and "x: string" in run.signature

    options = by_qualified["src/merge.Options"]
    assert options.kind is SymbolKind.INTERFACE
    assert options.span.end_line >= second_options_end
    assert "src/merge.Options.first" in by_qualified
    assert "src/merge.Options.second" in by_qualified
    assert by_qualified["src/merge.Options.first"].kind is SymbolKind.PROPERTY
    assert by_qualified["src/merge.Options.second"].kind is SymbolKind.PROPERTY

    assert by_qualified["src/merge.Merged"].kind is SymbolKind.CLASS
    assert "src/merge.Merged.helper" not in by_qualified
    assert not any(
        ref.target == "Merged" and ref.kind is ReferenceKind.REFERENCES for ref in result.references
    )
    assert result.errors == ()
    assert result.partial is False
    assert result.duplicates_dropped == 3
    assert result.unsupported_constructs == 1


def test_duplicate_property_setter_and_field_are_counted_not_errors() -> None:
    source = b"""\
export class Worker {
  private _value = 0;

  get value(): number {
    return this._value;
  }

  set value(next: number) {
    this._value = next;
  }
}

export class Fields {
  count = 1;
  count = 2;
}
"""
    result = TypeScriptExtractor().extract(source, "src/worker.ts")
    assert result.errors == ()
    assert result.partial is False
    assert result.duplicates_dropped == 2
    values = [
        symbol for symbol in result.symbols if symbol.qualified_name == "src/worker.Worker.value"
    ]
    assert len(values) == 1
    assert values[0].kind is SymbolKind.PROPERTY
    assert values[0].span.start_line == 4
    fields = [
        symbol for symbol in result.symbols if symbol.qualified_name == "src/worker.Fields.count"
    ]
    assert len(fields) == 1
    assert fields[0].span.start_line == 14


def test_signatures_are_bounded_and_use_direct_function_body() -> None:
    long_literal = "a" * 320
    source = f"""\
export const Widget = (props: {{ label: string }}) => {{
  const bodyMarker = props.label;
  return bodyMarker;
}};

export const Defaulted = (x: number = (() => {{
  const nestedMarker = 1;
  return nestedMarker;
}})()) => {{
  return x;
}};

export class Holder {{
  handler = (event: string) => {{
    return event;
  }};

  longValue = "{long_literal}";
}}
""".encode()
    result = TypeScriptExtractor().extract(source, "src/signatures.ts")
    assert result.errors == ()
    by_qualified = {symbol.qualified_name: symbol for symbol in result.symbols}

    widget = by_qualified["src/signatures.Widget"]
    assert widget.signature is not None
    assert widget.signature.startswith("const Widget")
    assert "(props: { label: string })" in widget.signature
    assert "=>" in widget.signature
    assert "bodyMarker" not in widget.signature
    assert "return" not in widget.signature

    defaulted = by_qualified["src/signatures.Defaulted"]
    assert defaulted.signature is not None
    assert defaulted.signature.startswith("const Defaulted")
    assert defaulted.signature.rstrip().endswith("=>")
    assert "return x" not in defaulted.signature
    assert "nestedMarker" in defaulted.signature

    handler = by_qualified["src/signatures.Holder.handler"]
    assert handler.signature is not None
    assert "handler = (event: string) =>" in handler.signature
    assert "return event" not in handler.signature

    long_value = by_qualified["src/signatures.Holder.longValue"]
    assert long_value.signature is not None
    assert len(long_value.signature) <= 200
    assert "\n" not in long_value.signature


def test_layered_diamond_barrels_resolve_with_memoization() -> None:
    layers = 20
    sources: dict[str, bytes] = {
        "src/target.ts": b"export function target(): void {}\n",
    }
    for layer in range(layers):
        if layer == layers - 1:
            body = b"export * from './target';\n"
        else:
            body = (
                f"export * from './l{layer + 1}a';\nexport * from './l{layer + 1}b';\n"
            ).encode()
        sources[f"src/l{layer}a.ts"] = body
        sources[f"src/l{layer}b.ts"] = body
    sources["src/main.ts"] = (
        b"import { target } from './l0a';\nexport function run(): void { target(); }\n"
    )

    started = time.perf_counter()
    extractions, result = _resolve_sources(sources)
    elapsed = time.perf_counter() - started
    assert elapsed < 2.0
    edges = _edges(extractions, result)
    assert (
        "CALLS",
        "src/main.run",
        "src/target.target",
        ResolutionConfidence.RESOLVED_STATIC.value,
    ) in edges
    assert _unresolved(extractions, result) == set()


def test_deep_expressions_do_not_degrade_extraction() -> None:
    depth = 5000
    chain = "base" + ".then((v: number) => v)" * depth
    nested_array = "[" * depth + "1" + "]" * depth
    source = (
        "export function before(): void {}\n"
        f"export const deepChain = {chain};\n"
        "export function after(): void { before(); }\n"
        f"export const deepArray = {nested_array};\n"
        "export function tail(): void { before(); }\n"
    ).encode()
    extractor = TypeScriptExtractor()

    result = extractor.extract(source, "src/deep.ts")
    assert result.errors == ()
    symbols = {symbol.qualified_name: symbol for symbol in result.symbols}
    assert {
        "src/deep.before",
        "src/deep.deepChain",
        "src/deep.after",
        "src/deep.deepArray",
        "src/deep.tail",
    } <= set(symbols)
    keys = [symbol.local_key for symbol in result.symbols]
    assert len(set(keys)) == len(keys)
    after_key = symbols["src/deep.after"].local_key
    tail_key = symbols["src/deep.tail"].local_key
    for source_key in (after_key, tail_key):
        assert any(
            ref.kind is ReferenceKind.CALLS
            and ref.target == "before"
            and ref.source_key == source_key
            for ref in result.references
        )
    assert result == extractor.extract(source, "src/deep.ts")


def test_tsconfig_path_index_is_fast_and_equivalent() -> None:
    files = [
        IndexedFile(f"src/pkg{i:04d}/module{i % 7}.ts", Language.TYPESCRIPT) for i in range(5000)
    ]
    index = ProjectIndex(
        tenant_id=TENANT_ID,
        project_id=PROJECT_ID,
        files=tuple(files),
        symbols=(),
    )
    imports = 100
    lines = [f"import {{ x }} from '@app/pkg{i:04d}/module{i % 7}';" for i in range(imports)]
    lines.append("import { y } from '@app/nope/missing';")
    lines.append("import { z } from '@scope/plain';")
    lines.append("export function run(): void {}")
    source = ("\n".join(lines) + "\n").encode()
    extraction = TypeScriptExtractor().extract(source, "src/main.ts")

    started = time.perf_counter()
    result = TypeScriptResolver().resolve([extraction], index)
    elapsed = time.perf_counter() - started
    assert elapsed < 1.0

    reasons = {
        item.target: item.reason.value
        for item in result.unresolved
        if item.reference_kind is ReferenceKind.IMPORTS
    }
    for i in range(imports):
        specifier = f"@app/pkg{i:04d}/module{i % 7}"
        assert reasons[specifier] == "tsconfig_path"
    assert reasons["@app/nope/missing"] == "external_dependency"
    assert reasons["@scope/plain"] == "external_dependency"
