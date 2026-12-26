"""Pure TypeScript/JavaScript reference resolver (S3, S6, S7, D1, D9).

The resolver works only over the `ExtractionResult` batch and the `ProjectIndex`
passed in: it performs no filesystem access and never runs repository code.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from mnemora.code_intel import (
    EdgeKind,
    ExtractedReference,
    ExtractionResult,
    ProjectIndex,
    ReferenceKind,
    ResolutionConfidence,
    ResolutionResult,
    ResolutionStrategy,
    ResolvedEdge,
    SourceSpan,
    SymbolKind,
    UnresolvedReason,
    UnresolvedReference,
    symbol_id,
)
from mnemora.infra.codeintel.typescript_support import (
    EMITTED_TO_SOURCE_EXTENSION,
    SOURCE_EXTENSIONS,
    decode_bindings,
    module_qualified_name,
)

MAX_EXPORT_DEPTH = 32

KNOWN_GLOBALS = frozenset(
    {
        "Array",
        "Boolean",
        "Date",
        "Error",
        "EvalError",
        "Function",
        "Infinity",
        "Intl",
        "JSON",
        "Map",
        "Math",
        "NaN",
        "Number",
        "Object",
        "Promise",
        "Proxy",
        "RangeError",
        "ReferenceError",
        "Reflect",
        "RegExp",
        "Set",
        "String",
        "Symbol",
        "SyntaxError",
        "TypeError",
        "URIError",
        "WeakMap",
        "WeakSet",
        "console",
        "decodeURI",
        "decodeURIComponent",
        "document",
        "encodeURI",
        "encodeURIComponent",
        "fetch",
        "globalThis",
        "isFinite",
        "isNaN",
        "parseFloat",
        "parseInt",
        "process",
        "queueMicrotask",
        "setInterval",
        "setTimeout",
        "structuredClone",
        "undefined",
        "window",
    }
)

_TYPE_NAME_PATTERN = r"[A-Za-z_$][A-Za-z0-9_$]*(?:\.[A-Za-z_$][A-Za-z0-9_$]*)*"
_UNION_TYPE_PATTERN = (
    _TYPE_NAME_PATTERN + r"(?:\s*\|\s*(?:" + _TYPE_NAME_PATTERN + r"|undefined|null))*"
)
_PARAM_PROPERTY_RE = re.compile(
    r"(?:\b(?:public|private|protected|readonly|override)\b\s*)+"
    r"([A-Za-z_$][A-Za-z0-9_$]*)\s*\??\s*:\s*(" + _UNION_TYPE_PATTERN + r")"
)
_PARAMETER_MODIFIER_RE = re.compile(r"^(?:(?:public|private|protected|readonly|override)\s+)+")
_PARAMETER_NAME_RE = re.compile(
    r"^([A-Za-z_$][A-Za-z0-9_$]*)\s*\??\s*(?::\s*(.*)|=.*|$)", re.DOTALL
)


def _normalize_declared_type(raw: str) -> str | None:
    names: list[str] = []
    for part in raw.split("|"):
        candidate = part.strip()
        if not candidate or candidate in ("undefined", "null"):
            continue
        if re.fullmatch(_TYPE_NAME_PATTERN, candidate) is None:
            return None
        names.append(candidate)
    if len(names) != 1:
        return None
    return names[0]


def _declared_type_for_name(signature: str, name: str) -> str | None:
    pattern = re.compile(
        r"(?<![\w$])" + re.escape(name) + r"\s*\??\s*:\s*(" + _UNION_TYPE_PATTERN + r")"
    )
    match = pattern.search(signature)
    if match is None:
        return None
    return _normalize_declared_type(match.group(1))


def _formal_parameters(signature: str) -> str | None:
    start = signature.find("(")
    if start == -1:
        return None
    depth = 0
    quote: str | None = None
    index = start
    while index < len(signature):
        character = signature[index]
        if quote is not None:
            if character == "\\":
                index += 2
                continue
            if character == quote:
                quote = None
        elif character in "'\"`":
            quote = character
        elif character == "(":
            depth += 1
        elif character == ")":
            depth -= 1
            if depth == 0:
                return signature[start + 1 : index]
        index += 1
    return None


def _split_top_level_parameters(text: str) -> list[str]:
    parts: list[str] = []
    current: list[str] = []
    paren = bracket = brace = angle = 0
    quote: str | None = None
    index = 0
    while index < len(text):
        character = text[index]
        if quote is not None:
            current.append(character)
            if character == "\\" and index + 1 < len(text):
                current.append(text[index + 1])
                index += 2
                continue
            if character == quote:
                quote = None
            index += 1
            continue
        if character in "'\"`":
            quote = character
            current.append(character)
            index += 1
            continue
        if character == "," and paren == bracket == brace == angle == 0:
            parts.append("".join(current))
            current = []
            index += 1
            continue
        if character == "(":
            paren += 1
        elif character == ")":
            paren = max(0, paren - 1)
        elif character == "[":
            bracket += 1
        elif character == "]":
            bracket = max(0, bracket - 1)
        elif character == "{":
            brace += 1
        elif character == "}":
            brace = max(0, brace - 1)
        elif character == "<":
            angle += 1
        elif character == ">" and angle > 0:
            angle -= 1
        current.append(character)
        index += 1
    parts.append("".join(current))
    return parts


def _strip_type_default(text: str) -> str:
    depth = 0
    quote: str | None = None
    index = 0
    while index < len(text):
        character = text[index]
        if quote is not None:
            if character == "\\":
                index += 2
                continue
            if character == quote:
                quote = None
        elif character in "'\"`":
            quote = character
        elif character in "([{<":
            depth += 1
        elif character in ")]}>" and depth > 0:
            depth -= 1
        elif character == "=" and depth == 0:
            if index + 1 < len(text) and text[index + 1] == ">":
                index += 1
                continue
            return text[:index]
        index += 1
    return text


def _parameter_annotation(signature: str, name: str) -> tuple[bool, str | None]:
    parameters = _formal_parameters(signature)
    if parameters is None:
        return False, None
    for raw in _split_top_level_parameters(parameters):
        segment = raw.strip()
        while segment.startswith("..."):
            segment = segment[3:].lstrip()
        segment = _PARAMETER_MODIFIER_RE.sub("", segment)
        match = _PARAMETER_NAME_RE.match(segment)
        if match is None or match.group(1) != name:
            continue
        type_text = match.group(2)
        if type_text is None:
            return True, None
        return True, _normalize_declared_type(_strip_type_default(type_text))
    return False, None


_VALUE_KIND_ORDER: dict[SymbolKind, int] = {
    SymbolKind.CLASS: 0,
    SymbolKind.FUNCTION: 1,
    SymbolKind.CONSTANT: 2,
    SymbolKind.VARIABLE: 3,
    SymbolKind.ENUM: 4,
    SymbolKind.INTERFACE: 5,
    SymbolKind.TYPE_ALIAS: 6,
    SymbolKind.PROPERTY: 7,
    SymbolKind.METHOD: 8,
}


@dataclass(frozen=True, slots=True)
class _SymbolInfo:
    symbol_id: str
    relative_path: str
    kind: SymbolKind
    name: str
    qualified_name: str
    parent_id: str | None
    exported: bool
    signature: str | None = None


@dataclass(frozen=True, slots=True)
class _ModuleResolution:
    target_path: str | None
    reason: UnresolvedReason | None


@dataclass(frozen=True, slots=True)
class _ImportBinding:
    kind: str
    target_path: str | None = None
    symbol_ids: tuple[str, ...] = ()
    indirect: bool = False
    reason: UnresolvedReason | None = None


@dataclass(frozen=True, slots=True)
class _ExportEntry:
    kind: str
    symbol_id: str | None = None
    module_path: str | None = None
    imported_name: str | None = None
    indirect: bool = False


@dataclass(frozen=True, slots=True)
class _NameOutcome:
    status: str  # "bound" | "ambiguous" | "unresolved"
    symbol_ids: tuple[str, ...] = ()
    indirect: bool = False
    reason: UnresolvedReason | None = None
    strategy: ResolutionStrategy = ResolutionStrategy.NAME_ONLY


class _Resolver:
    def __init__(
        self,
        extractions: Sequence[ExtractionResult],
        project_index: ProjectIndex,
    ) -> None:
        self.tenant_id = project_index.tenant_id
        self.project_id = project_index.project_id
        self.extractions = tuple(sorted(extractions, key=lambda item: item.relative_path))
        self.extraction_by_path = {item.relative_path: item for item in self.extractions}
        self.known_paths: set[str] = {item.relative_path for item in project_index.files} | set(
            self.extraction_by_path
        )
        self._module_suffixes: frozenset[str] = self._build_module_suffixes()

        self.symbols_by_id: dict[str, _SymbolInfo] = {}
        self.symbols_by_path: dict[str, list[_SymbolInfo]] = {}
        self.module_symbol_by_path: dict[str, str] = {}
        self.path_key_to_id: dict[str, dict[str, str]] = {}
        self._index_catalog(project_index)
        self._build_lookups()

        self.exports: dict[str, dict[str, list[_ExportEntry]]] = {}
        self.star_exports: dict[str, list[str]] = {}
        self._export_cache: dict[tuple[str, str], tuple[tuple[str, bool], ...]] = {}
        self._export_in_progress: set[tuple[str, str]] = set()
        self._build_export_entries()
        self.imports: dict[str, dict[str, _ImportBinding]] = {}
        self._build_import_bindings()

        self.edges: list[ResolvedEdge] = []
        self.unresolved: list[UnresolvedReference] = []
        self.class_bases: dict[str, list[str]] = {}

    def _build_module_suffixes(self) -> frozenset[str]:
        suffixes: set[str] = set()
        for path in self.known_paths:
            parts = module_qualified_name(path).split("/")
            for index in range(len(parts)):
                suffixes.add("/".join(parts[index:]))
        return frozenset(suffixes)

    def _index_catalog(self, project_index: ProjectIndex) -> None:
        for extraction in self.extractions:
            path = extraction.relative_path
            local_map: dict[str, str] = {}
            for symbol in extraction.symbols:
                sid = symbol_id(
                    self.tenant_id,
                    self.project_id,
                    path,
                    symbol.kind,
                    symbol.qualified_name,
                )
                local_map[symbol.local_key] = sid
            self.path_key_to_id[path] = dict(local_map)
            for symbol in extraction.symbols:
                sid = local_map[symbol.local_key]
                parent_id = (
                    local_map.get(symbol.parent_key) if symbol.parent_key is not None else None
                )
                info = _SymbolInfo(
                    symbol_id=sid,
                    relative_path=path,
                    kind=symbol.kind,
                    name=symbol.name,
                    qualified_name=symbol.qualified_name,
                    parent_id=parent_id,
                    exported=symbol.exported,
                    signature=symbol.signature,
                )
                self._register_symbol(info)

        for indexed in project_index.symbols:
            if indexed.symbol_id in self.symbols_by_id:
                continue
            info = _SymbolInfo(
                symbol_id=indexed.symbol_id,
                relative_path=indexed.relative_path,
                kind=indexed.kind,
                name=indexed.name,
                qualified_name=indexed.qualified_name,
                parent_id=indexed.parent_symbol_id,
                exported=indexed.exported,
            )
            self._register_symbol(info)

    def _register_symbol(self, info: _SymbolInfo) -> None:
        if info.symbol_id in self.symbols_by_id:
            return
        self.symbols_by_id[info.symbol_id] = info
        self.symbols_by_path.setdefault(info.relative_path, []).append(info)
        if info.kind is SymbolKind.MODULE:
            self.module_symbol_by_path[info.relative_path] = info.symbol_id

    def _build_lookups(self) -> None:
        self.top_level_by_path_name: dict[tuple[str, str], list[str]] = {}
        self.class_members: dict[str, dict[str, list[str]]] = {}
        for info in self.symbols_by_id.values():
            if info.kind is SymbolKind.MODULE:
                continue
            module_id = self.module_symbol_by_path.get(info.relative_path)
            if module_id is not None and info.parent_id == module_id:
                self.top_level_by_path_name.setdefault((info.relative_path, info.name), []).append(
                    info.symbol_id
                )
            parent = self.symbols_by_id.get(info.parent_id) if info.parent_id is not None else None
            if parent is not None and parent.kind in (
                SymbolKind.CLASS,
                SymbolKind.INTERFACE,
                SymbolKind.ENUM,
            ):
                self.class_members.setdefault(parent.symbol_id, {}).setdefault(
                    info.name, []
                ).append(info.symbol_id)

    def _local_symbol_id(self, path: str, name: str, *, prefer_value: bool = True) -> str | None:
        candidates = sorted(
            set(self.top_level_by_path_name.get((path, name), [])),
            key=lambda sid: (
                _VALUE_KIND_ORDER.get(self.symbols_by_id[sid].kind, 99) if prefer_value else 0,
                sid,
            ),
        )
        return candidates[0] if candidates else None

    def _resolve_specifier(self, importer_path: str, specifier: str) -> _ModuleResolution:
        if specifier.startswith("."):
            target = self._resolve_relative(importer_path, specifier)
            if target is None:
                return _ModuleResolution(None, UnresolvedReason.MODULE_NOT_FOUND)
            return _ModuleResolution(target, None)
        if specifier.startswith("/"):
            return _ModuleResolution(None, UnresolvedReason.MODULE_NOT_FOUND)
        if self._is_tsconfig_path(specifier):
            return _ModuleResolution(None, UnresolvedReason.TSCONFIG_PATH)
        return _ModuleResolution(None, UnresolvedReason.EXTERNAL_DEPENDENCY)

    def _resolve_relative(self, importer_path: str, specifier: str) -> str | None:
        importer_parts = importer_path.split("/")[:-1]
        segments = list(importer_parts)
        for part in specifier.split("/"):
            if part in ("", "."):
                continue
            if part == "..":
                if not segments:
                    return None
                segments.pop()
            else:
                segments.append(part)
        if not segments:
            return None
        base = "/".join(segments)
        lowered = base.lower()
        for emitted, source in EMITTED_TO_SOURCE_EXTENSION.items():
            if lowered.endswith(emitted):
                stem = base[: -len(emitted)]
                candidates = [stem + source, stem + ".d" + source]
                candidates.extend(stem + ext for ext in SOURCE_EXTENSIONS)
                for candidate in candidates:
                    if candidate in self.known_paths:
                        return candidate
                return None
        if base in self.known_paths:
            return base
        if any(lowered.endswith(ext) for ext in SOURCE_EXTENSIONS):
            return None
        for ext in SOURCE_EXTENSIONS:
            candidate = base + ext
            if candidate in self.known_paths:
                return candidate
        for ext in SOURCE_EXTENSIONS:
            candidate = f"{base}/index{ext}"
            if candidate in self.known_paths:
                return candidate
        return None

    def _is_tsconfig_path(self, specifier: str) -> bool:
        if specifier.startswith(("@/", "~/", "#/")):
            return True
        if specifier.startswith("@") and "/" in specifier:
            remainder = specifier.split("/", 1)[1]
            return remainder in self._module_suffixes
        return False

    def _build_export_entries(self) -> None:
        for extraction in self.extractions:
            path = extraction.relative_path
            local_map = self.path_key_to_id.get(path, {})
            for ref in extraction.references:
                if ref.kind is not ReferenceKind.EXPORTS:
                    continue
                form = ref.extra.get("export_form", "")
                if form in ("declaration", "default_declaration"):
                    symbol_key = ref.extra.get("symbol_key", "")
                    target_id = local_map.get(symbol_key) if symbol_key else None
                    if target_id is None:
                        target_id = self._local_symbol_id(path, ref.target)
                    export_name = ref.extra.get("export_name", ref.target)
                    if target_id is None:
                        continue
                    self.exports.setdefault(path, {}).setdefault(export_name, []).append(
                        _ExportEntry(kind="direct", symbol_id=target_id)
                    )
                elif form == "named_local":
                    local_name = ref.target
                    export_name = ref.extra.get("export_name", local_name)
                    target_id = self._local_symbol_id(path, local_name)
                    if target_id is not None:
                        self.exports.setdefault(path, {}).setdefault(export_name, []).append(
                            _ExportEntry(kind="direct", symbol_id=target_id)
                        )
                elif form in ("default_local", "default_value"):
                    target_id = self._local_symbol_id(path, ref.target)
                    if target_id is not None:
                        self.exports.setdefault(path, {}).setdefault("default", []).append(
                            _ExportEntry(
                                kind="direct",
                                symbol_id=target_id,
                                indirect=ref.extra.get("wrapped") == "true",
                            )
                        )
                elif form == "named_from":
                    imported_name = ref.extra.get("imported_name", "")
                    export_name = ref.extra.get("export_name", "")
                    if not imported_name or not export_name:
                        continue
                    resolution = self._resolve_specifier(path, ref.target)
                    self.exports.setdefault(path, {}).setdefault(export_name, []).append(
                        _ExportEntry(
                            kind="re_export",
                            module_path=resolution.target_path,
                            imported_name=imported_name,
                        )
                    )
                elif form == "star":
                    self.star_exports.setdefault(path, []).append(ref.target)

        for path, infos in self.symbols_by_path.items():
            if path in self.extraction_by_path:
                continue
            for info in infos:
                if info.kind is SymbolKind.MODULE or not info.exported:
                    continue
                self.exports.setdefault(path, {}).setdefault(info.name, []).append(
                    _ExportEntry(kind="direct", symbol_id=info.symbol_id)
                )

    def resolve_export(
        self,
        module_path: str,
        export_name: str,
        visited: frozenset[str] = frozenset(),
        depth: int = 0,
    ) -> tuple[tuple[str, bool], ...]:
        if depth > MAX_EXPORT_DEPTH or module_path in visited:
            return ()
        cache_key = (module_path, export_name)
        cached = self._export_cache.get(cache_key)
        if cached is not None:
            return cached
        if cache_key in self._export_in_progress:
            return ()
        self._export_in_progress.add(cache_key)
        try:
            next_visited = visited | {module_path}
            merged: dict[str, bool] = {}
            entries = self.exports.get(module_path, {}).get(export_name, [])
            explicit_found = False
            for entry in entries:
                if entry.kind == "direct":
                    explicit_found = True
                    if entry.symbol_id is not None:
                        merged[entry.symbol_id] = (
                            merged.get(entry.symbol_id, False) or entry.indirect
                        )
                elif entry.kind == "re_export":
                    explicit_found = True
                    if entry.module_path is None or entry.imported_name is None:
                        continue
                    for sid, _ in self.resolve_export(
                        entry.module_path, entry.imported_name, next_visited, depth + 1
                    ):
                        merged[sid] = True
            if explicit_found:
                result = tuple(sorted(merged.items()))
            else:
                for specifier in self.star_exports.get(module_path, []):
                    resolution = self._resolve_specifier(module_path, specifier)
                    if resolution.target_path is None or resolution.target_path in next_visited:
                        continue
                    for sid, _ in self.resolve_export(
                        resolution.target_path, export_name, next_visited, depth + 1
                    ):
                        merged[sid] = True
                result = tuple(sorted(merged.items()))
        finally:
            self._export_in_progress.discard(cache_key)
        self._export_cache[cache_key] = result
        return result

    def _build_import_bindings(self) -> None:
        for extraction in self.extractions:
            path = extraction.relative_path
            module_bindings: dict[str, _ImportBinding] = {}
            for ref in extraction.references:
                if ref.kind is not ReferenceKind.IMPORTS:
                    continue
                resolution = self._resolve_specifier(path, ref.target)
                bindings = decode_bindings(ref.extra.get("bindings", "[]"))
                for imported, local, kind in bindings:
                    if kind == "namespace":
                        if resolution.target_path is not None:
                            module_bindings[local] = _ImportBinding(
                                kind="namespace", target_path=resolution.target_path
                            )
                        else:
                            module_bindings[local] = _ImportBinding(
                                kind="namespace",
                                reason=resolution.reason or UnresolvedReason.MODULE_NOT_FOUND,
                            )
                        continue
                    if resolution.target_path is None:
                        module_bindings[local] = _ImportBinding(
                            kind=kind,
                            reason=resolution.reason or UnresolvedReason.MODULE_NOT_FOUND,
                        )
                        continue
                    candidates = self.resolve_export(resolution.target_path, imported)
                    ids = tuple(sorted({sid for sid, _ in candidates}))
                    if len(ids) == 1:
                        indirect = dict(candidates).get(ids[0], False)
                        module_bindings[local] = _ImportBinding(
                            kind=kind,
                            symbol_ids=ids,
                            indirect=indirect,
                            target_path=resolution.target_path,
                        )
                    elif len(ids) > 1:
                        module_bindings[local] = _ImportBinding(
                            kind=kind,
                            symbol_ids=ids,
                            target_path=resolution.target_path,
                        )
                    else:
                        module_bindings[local] = _ImportBinding(
                            kind=kind,
                            reason=UnresolvedReason.NO_DEFINITION,
                            target_path=resolution.target_path,
                        )
            self.imports[path] = module_bindings

    def _sorted_refs(self, extraction: ExtractionResult) -> list[ExtractedReference]:
        return sorted(
            extraction.references,
            key=lambda ref: (
                ref.span.start_line,
                ref.span.start_column,
                ref.span.end_line,
                ref.span.end_column,
                ref.kind.value,
                ref.source_key,
                ref.target,
                ref.evidence,
                tuple(sorted(ref.extra.items())),
            ),
        )

    def _source_id(self, path: str, ref: ExtractedReference) -> str | None:
        return self.path_key_to_id.get(path, {}).get(ref.source_key)

    def _binding_outcome(self, binding: _ImportBinding) -> _NameOutcome:
        ids = tuple(sorted(set(binding.symbol_ids)))
        if binding.kind != "namespace" and len(ids) == 1:
            return _NameOutcome(
                status="bound",
                symbol_ids=ids,
                indirect=binding.indirect,
                strategy=ResolutionStrategy.IMPORT_RESOLUTION,
            )
        if len(ids) > 1:
            return _NameOutcome(
                status="ambiguous",
                symbol_ids=ids,
                reason=UnresolvedReason.MULTIPLE_CANDIDATES,
                strategy=ResolutionStrategy.IMPORT_RESOLUTION,
            )
        if binding.kind == "namespace" and binding.target_path is not None:
            reason = UnresolvedReason.NO_DEFINITION
        else:
            reason = binding.reason or UnresolvedReason.NO_DEFINITION
        return _NameOutcome(
            status="unresolved",
            reason=reason,
            strategy=ResolutionStrategy.IMPORT_RESOLUTION,
        )

    def _lookup_member(
        self,
        class_id: str,
        member_name: str,
        visited: frozenset[str] = frozenset(),
        *,
        include_own: bool = True,
    ) -> tuple[list[str], bool]:
        if class_id in visited:
            return [], False
        if include_own:
            own = sorted(set(self.class_members.get(class_id, {}).get(member_name, [])))
            if own:
                return own, False
        next_visited = visited | {class_id}
        inherited: set[str] = set()
        for base_id in self.class_bases.get(class_id, []):
            found, _ = self._lookup_member(base_id, member_name, next_visited)
            inherited.update(found)
        if inherited:
            return sorted(inherited), True
        return [], False

    def _resolve_name_target(
        self, path: str, target: str, *, prefer_value: bool = True
    ) -> _NameOutcome:
        if "." in target:
            parts = target.split(".")
            root = parts[0]
            rest = parts[1:]
            binding = self.imports.get(path, {}).get(root)
            if binding is not None:
                if binding.kind == "namespace":
                    if binding.target_path is not None and len(rest) == 1:
                        candidates = self.resolve_export(binding.target_path, rest[0])
                        ids = tuple(sorted({sid for sid, _ in candidates}))
                        if len(ids) == 1:
                            indirect = dict(candidates).get(ids[0], False)
                            return _NameOutcome(
                                status="bound",
                                symbol_ids=ids,
                                indirect=indirect,
                                strategy=ResolutionStrategy.IMPORT_RESOLUTION,
                            )
                        if len(ids) > 1:
                            return _NameOutcome(
                                status="ambiguous",
                                symbol_ids=ids,
                                reason=UnresolvedReason.MULTIPLE_CANDIDATES,
                                strategy=ResolutionStrategy.IMPORT_RESOLUTION,
                            )
                        return _NameOutcome(
                            status="unresolved",
                            reason=UnresolvedReason.NO_DEFINITION,
                            strategy=ResolutionStrategy.IMPORT_RESOLUTION,
                        )
                    reason = binding.reason or UnresolvedReason.NO_DEFINITION
                    return _NameOutcome(
                        status="unresolved",
                        reason=reason,
                        strategy=ResolutionStrategy.IMPORT_RESOLUTION,
                    )
                outcome = self._binding_outcome(binding)
                if outcome.status == "bound" and len(rest) == 1:
                    target_id = outcome.symbol_ids[0]
                    info = self.symbols_by_id[target_id]
                    if info.kind in (
                        SymbolKind.CLASS,
                        SymbolKind.INTERFACE,
                        SymbolKind.ENUM,
                    ):
                        member_ids, inherited = self._lookup_member(target_id, rest[0])
                        if len(member_ids) == 1:
                            return _NameOutcome(
                                status="bound",
                                symbol_ids=tuple(member_ids),
                                indirect=outcome.indirect or inherited,
                                strategy=ResolutionStrategy.MEMBER_LOOKUP,
                            )
                        if len(member_ids) > 1:
                            return _NameOutcome(
                                status="ambiguous",
                                symbol_ids=tuple(member_ids),
                                reason=UnresolvedReason.MULTIPLE_CANDIDATES,
                                strategy=ResolutionStrategy.MEMBER_LOOKUP,
                            )
                        return _NameOutcome(
                            status="unresolved",
                            reason=UnresolvedReason.NO_DEFINITION,
                            strategy=ResolutionStrategy.MEMBER_LOOKUP,
                        )
                if outcome.status in ("ambiguous", "unresolved"):
                    return outcome
                return _NameOutcome(
                    status="unresolved",
                    reason=UnresolvedReason.NO_DEFINITION,
                    strategy=ResolutionStrategy.MEMBER_LOOKUP,
                )
            local_id = self._local_symbol_id(path, root, prefer_value=prefer_value)
            if local_id is not None and len(rest) == 1:
                info = self.symbols_by_id[local_id]
                if info.kind in (
                    SymbolKind.CLASS,
                    SymbolKind.INTERFACE,
                    SymbolKind.ENUM,
                ):
                    member_ids, inherited = self._lookup_member(local_id, rest[0])
                    if len(member_ids) == 1:
                        return _NameOutcome(
                            status="bound",
                            symbol_ids=tuple(member_ids),
                            indirect=inherited,
                            strategy=ResolutionStrategy.MEMBER_LOOKUP,
                        )
                    if len(member_ids) > 1:
                        return _NameOutcome(
                            status="ambiguous",
                            symbol_ids=tuple(member_ids),
                            reason=UnresolvedReason.MULTIPLE_CANDIDATES,
                            strategy=ResolutionStrategy.MEMBER_LOOKUP,
                        )
                    return _NameOutcome(
                        status="unresolved",
                        reason=UnresolvedReason.NO_DEFINITION,
                        strategy=ResolutionStrategy.MEMBER_LOOKUP,
                    )
            return _NameOutcome(
                status="unresolved",
                reason=UnresolvedReason.EXTERNAL_DEPENDENCY,
                strategy=ResolutionStrategy.NAME_ONLY,
            )

        local_id = self._local_symbol_id(path, target, prefer_value=prefer_value)
        if local_id is not None:
            return _NameOutcome(
                status="bound",
                symbol_ids=(local_id,),
                strategy=ResolutionStrategy.LOCAL_DEFINITION,
            )
        binding = self.imports.get(path, {}).get(target)
        if binding is not None:
            return self._binding_outcome(binding)
        return _NameOutcome(
            status="unresolved",
            reason=UnresolvedReason.EXTERNAL_DEPENDENCY,
            strategy=ResolutionStrategy.NAME_ONLY,
        )

    def _add_edge(
        self,
        edge_kind: EdgeKind,
        source_id: str,
        target_id: str,
        confidence: ResolutionConfidence,
        strategy: ResolutionStrategy,
        ref: ExtractedReference,
    ) -> None:
        self.edges.append(
            ResolvedEdge(
                edge_kind=edge_kind,
                source_symbol_id=source_id,
                target_symbol_id=target_id,
                confidence=confidence,
                strategy=strategy,
                evidence=ref.evidence,
                reference_span=ref.span,
            )
        )

    def _add_unresolved(
        self,
        reference_kind: ReferenceKind,
        source_id: str,
        target: str,
        confidence: ResolutionConfidence,
        reason: UnresolvedReason,
        strategy: ResolutionStrategy,
        ref: ExtractedReference,
        candidates: tuple[str, ...] = (),
    ) -> None:
        if confidence is ResolutionConfidence.AMBIGUOUS:
            unique = tuple(sorted(set(candidates)))
            if len(unique) < 2:
                return
            candidates = unique
        else:
            candidates = ()
        self.unresolved.append(
            UnresolvedReference(
                reference_kind=reference_kind,
                source_symbol_id=source_id,
                target=target,
                confidence=confidence,
                reason=reason,
                strategy=strategy,
                evidence=ref.evidence,
                reference_span=ref.span,
                candidates=candidates,
            )
        )

    def _apply_outcome(
        self,
        edge_kind: EdgeKind,
        source_id: str,
        ref: ExtractedReference,
        outcome: _NameOutcome,
    ) -> None:
        if outcome.status == "bound" and len(outcome.symbol_ids) == 1:
            confidence = (
                ResolutionConfidence.RESOLVED_STATIC
                if outcome.indirect
                else ResolutionConfidence.RESOLVED_EXACT
            )
            self._add_edge(
                edge_kind,
                source_id,
                outcome.symbol_ids[0],
                confidence,
                outcome.strategy,
                ref,
            )
        elif outcome.status == "ambiguous" and len(outcome.symbol_ids) >= 2:
            self._add_unresolved(
                ref.kind,
                source_id,
                ref.target,
                ResolutionConfidence.AMBIGUOUS,
                UnresolvedReason.MULTIPLE_CANDIDATES,
                outcome.strategy,
                ref,
                outcome.symbol_ids,
            )
        else:
            self._add_unresolved(
                ref.kind,
                source_id,
                ref.target,
                ResolutionConfidence.UNRESOLVED,
                outcome.reason or UnresolvedReason.NO_DEFINITION,
                outcome.strategy,
                ref,
            )

    def _resolve_imports(self) -> None:
        for extraction in self.extractions:
            path = extraction.relative_path
            for ref in self._sorted_refs(extraction):
                if ref.kind is not ReferenceKind.IMPORTS:
                    continue
                source_id = self._source_id(path, ref)
                if source_id is None:
                    continue
                resolution = self._resolve_specifier(path, ref.target)
                if resolution.target_path is not None:
                    target_module_id = self.module_symbol_by_path.get(resolution.target_path)
                    if target_module_id is not None:
                        self._add_edge(
                            EdgeKind.IMPORTS,
                            source_id,
                            target_module_id,
                            ResolutionConfidence.RESOLVED_EXACT,
                            ResolutionStrategy.IMPORT_RESOLUTION,
                            ref,
                        )
                    else:
                        self._add_unresolved(
                            ReferenceKind.IMPORTS,
                            source_id,
                            ref.target,
                            ResolutionConfidence.UNRESOLVED,
                            UnresolvedReason.NO_DEFINITION,
                            ResolutionStrategy.IMPORT_RESOLUTION,
                            ref,
                        )
                else:
                    self._add_unresolved(
                        ReferenceKind.IMPORTS,
                        source_id,
                        ref.target,
                        ResolutionConfidence.UNRESOLVED,
                        resolution.reason or UnresolvedReason.MODULE_NOT_FOUND,
                        ResolutionStrategy.IMPORT_RESOLUTION,
                        ref,
                    )

    def _resolve_exports(self) -> None:
        for extraction in self.extractions:
            path = extraction.relative_path
            local_map = self.path_key_to_id.get(path, {})
            for ref in self._sorted_refs(extraction):
                if ref.kind is not ReferenceKind.EXPORTS:
                    continue
                source_id = self._source_id(path, ref)
                if source_id is None:
                    continue
                form = ref.extra.get("export_form", "")
                if form in ("declaration", "default_declaration"):
                    symbol_key = ref.extra.get("symbol_key", "")
                    target_id = local_map.get(symbol_key) if symbol_key else None
                    if target_id is None:
                        target_id = self._local_symbol_id(path, ref.target)
                    if target_id is None:
                        self._add_unresolved(
                            ReferenceKind.EXPORTS,
                            source_id,
                            ref.target,
                            ResolutionConfidence.UNRESOLVED,
                            UnresolvedReason.NO_DEFINITION,
                            ResolutionStrategy.NAME_ONLY,
                            ref,
                        )
                    else:
                        self._add_edge(
                            EdgeKind.EXPORTS,
                            source_id,
                            target_id,
                            ResolutionConfidence.RESOLVED_EXACT,
                            ResolutionStrategy.DECLARATION,
                            ref,
                        )
                elif form in ("named_local", "default_local", "default_value"):
                    target_id = self._local_symbol_id(path, ref.target)
                    if target_id is not None:
                        confidence = (
                            ResolutionConfidence.RESOLVED_STATIC
                            if ref.extra.get("wrapped") == "true"
                            else ResolutionConfidence.RESOLVED_EXACT
                        )
                        self._add_edge(
                            EdgeKind.EXPORTS,
                            source_id,
                            target_id,
                            confidence,
                            ResolutionStrategy.DECLARATION,
                            ref,
                        )
                        continue
                    binding = self.imports.get(path, {}).get(ref.target)
                    if binding is not None:
                        outcome = self._binding_outcome(binding)
                        if outcome.status == "bound" and len(outcome.symbol_ids) == 1:
                            confidence = (
                                ResolutionConfidence.RESOLVED_STATIC
                                if outcome.indirect
                                else ResolutionConfidence.RESOLVED_EXACT
                            )
                            self._add_edge(
                                EdgeKind.EXPORTS,
                                source_id,
                                outcome.symbol_ids[0],
                                confidence,
                                ResolutionStrategy.IMPORT_RESOLUTION,
                                ref,
                            )
                        elif outcome.status == "ambiguous":
                            self._add_unresolved(
                                ReferenceKind.EXPORTS,
                                source_id,
                                ref.target,
                                ResolutionConfidence.AMBIGUOUS,
                                UnresolvedReason.MULTIPLE_CANDIDATES,
                                ResolutionStrategy.IMPORT_RESOLUTION,
                                ref,
                                outcome.symbol_ids,
                            )
                        else:
                            self._add_unresolved(
                                ReferenceKind.EXPORTS,
                                source_id,
                                ref.target,
                                ResolutionConfidence.UNRESOLVED,
                                outcome.reason or UnresolvedReason.NO_DEFINITION,
                                ResolutionStrategy.IMPORT_RESOLUTION,
                                ref,
                            )
                    else:
                        self._add_unresolved(
                            ReferenceKind.EXPORTS,
                            source_id,
                            ref.target,
                            ResolutionConfidence.UNRESOLVED,
                            UnresolvedReason.NO_DEFINITION,
                            ResolutionStrategy.NAME_ONLY,
                            ref,
                        )
                elif form == "star":
                    resolution = self._resolve_specifier(path, ref.target)
                    if resolution.target_path is not None:
                        target_module_id = self.module_symbol_by_path.get(resolution.target_path)
                        if target_module_id is not None:
                            self._add_edge(
                                EdgeKind.EXPORTS,
                                source_id,
                                target_module_id,
                                ResolutionConfidence.RESOLVED_EXACT,
                                ResolutionStrategy.IMPORT_RESOLUTION,
                                ref,
                            )
                        else:
                            self._add_unresolved(
                                ReferenceKind.EXPORTS,
                                source_id,
                                ref.target,
                                ResolutionConfidence.UNRESOLVED,
                                UnresolvedReason.NO_DEFINITION,
                                ResolutionStrategy.IMPORT_RESOLUTION,
                                ref,
                            )
                    else:
                        self._add_unresolved(
                            ReferenceKind.EXPORTS,
                            source_id,
                            ref.target,
                            ResolutionConfidence.UNRESOLVED,
                            resolution.reason or UnresolvedReason.MODULE_NOT_FOUND,
                            ResolutionStrategy.IMPORT_RESOLUTION,
                            ref,
                        )
                elif form == "named_from":
                    resolution = self._resolve_specifier(path, ref.target)
                    if resolution.target_path is None:
                        self._add_unresolved(
                            ReferenceKind.EXPORTS,
                            source_id,
                            ref.target,
                            ResolutionConfidence.UNRESOLVED,
                            resolution.reason or UnresolvedReason.MODULE_NOT_FOUND,
                            ResolutionStrategy.IMPORT_RESOLUTION,
                            ref,
                        )
                        continue
                    imported_name = ref.extra.get("imported_name", "")
                    candidates = self.resolve_export(resolution.target_path, imported_name)
                    ids = tuple(sorted({sid for sid, _ in candidates}))
                    if len(ids) == 1:
                        confidence = (
                            ResolutionConfidence.RESOLVED_STATIC
                            if dict(candidates).get(ids[0], False)
                            else ResolutionConfidence.RESOLVED_EXACT
                        )
                        self._add_edge(
                            EdgeKind.EXPORTS,
                            source_id,
                            ids[0],
                            confidence,
                            ResolutionStrategy.IMPORT_RESOLUTION,
                            ref,
                        )
                    elif len(ids) > 1:
                        self._add_unresolved(
                            ReferenceKind.EXPORTS,
                            source_id,
                            ref.target,
                            ResolutionConfidence.AMBIGUOUS,
                            UnresolvedReason.MULTIPLE_CANDIDATES,
                            ResolutionStrategy.IMPORT_RESOLUTION,
                            ref,
                            ids,
                        )
                    else:
                        self._add_unresolved(
                            ReferenceKind.EXPORTS,
                            source_id,
                            ref.target,
                            ResolutionConfidence.UNRESOLVED,
                            UnresolvedReason.NO_DEFINITION,
                            ResolutionStrategy.IMPORT_RESOLUTION,
                            ref,
                        )

    def _resolve_heritage(self) -> None:
        for extraction in self.extractions:
            path = extraction.relative_path
            for ref in self._sorted_refs(extraction):
                if ref.kind not in (ReferenceKind.EXTENDS, ReferenceKind.IMPLEMENTS):
                    continue
                source_id = self._source_id(path, ref)
                if source_id is None:
                    continue
                outcome = self._resolve_name_target(path, ref.target)
                edge_kind = (
                    EdgeKind.EXTENDS if ref.kind is ReferenceKind.EXTENDS else EdgeKind.IMPLEMENTS
                )
                self._apply_outcome(edge_kind, source_id, ref, outcome)
                if (
                    edge_kind is EdgeKind.EXTENDS
                    and outcome.status == "bound"
                    and len(outcome.symbol_ids) == 1
                ):
                    bases = self.class_bases.setdefault(source_id, [])
                    target_id = outcome.symbol_ids[0]
                    if target_id not in bases:
                        bases.append(target_id)

    def _field_declared_type(
        self,
        class_id: str,
        field_name: str,
        visited: frozenset[str] = frozenset(),
    ) -> str | None:
        if class_id in visited:
            return None
        for field_id in self.class_members.get(class_id, {}).get(field_name, []):
            info = self.symbols_by_id.get(field_id)
            if info is not None and info.kind is SymbolKind.PROPERTY and info.signature:
                type_name = _declared_type_for_name(info.signature, field_name)
                if type_name is not None:
                    return type_name
        for constructor_id in self.class_members.get(class_id, {}).get("constructor", []):
            info = self.symbols_by_id.get(constructor_id)
            if info is None or not info.signature:
                continue
            for match in _PARAM_PROPERTY_RE.finditer(info.signature):
                if match.group(1) == field_name:
                    type_name = _normalize_declared_type(match.group(2))
                    if type_name is not None:
                        return type_name
        next_visited = visited | {class_id}
        for base_id in self.class_bases.get(class_id, []):
            found = self._field_declared_type(base_id, field_name, next_visited)
            if found is not None:
                return found
        return None

    def _resolve_this_field_member_call(
        self,
        path: str,
        source_id: str,
        ref: ExtractedReference,
        field_name: str,
        method_name: str,
    ) -> None:
        strategy = ResolutionStrategy.MEMBER_LOOKUP
        class_id = self._enclosing_class(source_id)
        if class_id is None:
            self._add_unresolved(
                ReferenceKind.CALLS,
                source_id,
                ref.target,
                ResolutionConfidence.UNRESOLVED,
                UnresolvedReason.NO_DEFINITION,
                strategy,
                ref,
            )
            return
        type_name = self._field_declared_type(class_id, field_name)
        if not type_name:
            self._add_unresolved(
                ReferenceKind.CALLS,
                source_id,
                ref.target,
                ResolutionConfidence.UNRESOLVED,
                UnresolvedReason.NO_DEFINITION,
                strategy,
                ref,
            )
            return
        outcome = self._resolve_name_target(path, type_name)
        if outcome.status == "ambiguous" and len(outcome.symbol_ids) >= 2:
            self._add_unresolved(
                ReferenceKind.CALLS,
                source_id,
                ref.target,
                ResolutionConfidence.AMBIGUOUS,
                UnresolvedReason.MULTIPLE_CANDIDATES,
                strategy,
                ref,
                outcome.symbol_ids,
            )
            return
        if outcome.status != "bound" or len(outcome.symbol_ids) != 1:
            self._add_unresolved(
                ReferenceKind.CALLS,
                source_id,
                ref.target,
                ResolutionConfidence.UNRESOLVED,
                UnresolvedReason.NO_DEFINITION,
                strategy,
                ref,
            )
            return
        type_id = outcome.symbol_ids[0]
        type_info = self.symbols_by_id.get(type_id)
        if type_info is None or type_info.kind not in (
            SymbolKind.CLASS,
            SymbolKind.INTERFACE,
            SymbolKind.ENUM,
        ):
            self._add_unresolved(
                ReferenceKind.CALLS,
                source_id,
                ref.target,
                ResolutionConfidence.UNRESOLVED,
                UnresolvedReason.NO_DEFINITION,
                strategy,
                ref,
            )
            return
        member_ids, inherited = self._lookup_member(type_id, method_name)
        if len(member_ids) == 1:
            confidence = (
                ResolutionConfidence.RESOLVED_STATIC
                if inherited or outcome.indirect
                else ResolutionConfidence.RESOLVED_EXACT
            )
            self._add_edge(
                EdgeKind.CALLS,
                source_id,
                member_ids[0],
                confidence,
                strategy,
                ref,
            )
            return
        if len(member_ids) > 1:
            self._add_unresolved(
                ReferenceKind.CALLS,
                source_id,
                ref.target,
                ResolutionConfidence.AMBIGUOUS,
                UnresolvedReason.MULTIPLE_CANDIDATES,
                strategy,
                ref,
                tuple(member_ids),
            )
            return
        self._add_unresolved(
            ReferenceKind.CALLS,
            source_id,
            ref.target,
            ResolutionConfidence.UNRESOLVED,
            UnresolvedReason.NO_DEFINITION,
            strategy,
            ref,
        )

    def _parameter_type_name(self, source_id: str, name: str) -> tuple[bool, str | None]:
        current_id: str | None = source_id
        visited: set[str] = set()
        while current_id is not None and current_id not in visited:
            visited.add(current_id)
            info = self.symbols_by_id.get(current_id)
            if info is None:
                break
            if info.signature:
                found, type_name = _parameter_annotation(info.signature, name)
                if found:
                    return True, type_name
            current_id = info.parent_id
        return False, None

    def _member_declared_type(self, type_info: _SymbolInfo, field_name: str) -> str | None:
        if type_info.kind in (SymbolKind.CLASS, SymbolKind.INTERFACE, SymbolKind.ENUM):
            return self._field_declared_type(type_info.symbol_id, field_name)
        if type_info.kind is SymbolKind.TYPE_ALIAS and type_info.signature:
            return _declared_type_for_name(type_info.signature, field_name)
        return None

    def _resolve_parameter_field_member_call(
        self,
        path: str,
        source_id: str,
        ref: ExtractedReference,
        parameter_type_name: str | None,
        field_name: str,
        method_name: str,
    ) -> None:
        strategy = ResolutionStrategy.MEMBER_LOOKUP

        def unresolved(candidates: tuple[str, ...] = ()) -> None:
            if candidates:
                self._add_unresolved(
                    ReferenceKind.CALLS,
                    source_id,
                    ref.target,
                    ResolutionConfidence.AMBIGUOUS,
                    UnresolvedReason.MULTIPLE_CANDIDATES,
                    strategy,
                    ref,
                    candidates,
                )
            else:
                self._add_unresolved(
                    ReferenceKind.CALLS,
                    source_id,
                    ref.target,
                    ResolutionConfidence.UNRESOLVED,
                    UnresolvedReason.NO_DEFINITION,
                    strategy,
                    ref,
                )

        if not parameter_type_name:
            unresolved()
            return
        parameter_outcome = self._resolve_name_target(path, parameter_type_name)
        if parameter_outcome.status == "ambiguous" and len(parameter_outcome.symbol_ids) >= 2:
            unresolved(parameter_outcome.symbol_ids)
            return
        if parameter_outcome.status != "bound" or len(parameter_outcome.symbol_ids) != 1:
            unresolved()
            return
        type_info = self.symbols_by_id.get(parameter_outcome.symbol_ids[0])
        if type_info is None or type_info.kind not in (
            SymbolKind.CLASS,
            SymbolKind.INTERFACE,
            SymbolKind.TYPE_ALIAS,
        ):
            unresolved()
            return
        field_type_name = self._member_declared_type(type_info, field_name)
        if not field_type_name:
            unresolved()
            return
        field_outcome = self._resolve_name_target(type_info.relative_path, field_type_name)
        if field_outcome.status == "ambiguous" and len(field_outcome.symbol_ids) >= 2:
            unresolved(field_outcome.symbol_ids)
            return
        if field_outcome.status != "bound" or len(field_outcome.symbol_ids) != 1:
            unresolved()
            return
        field_type_info = self.symbols_by_id.get(field_outcome.symbol_ids[0])
        if field_type_info is None or field_type_info.kind not in (
            SymbolKind.CLASS,
            SymbolKind.INTERFACE,
            SymbolKind.ENUM,
        ):
            unresolved()
            return
        member_ids, inherited = self._lookup_member(field_type_info.symbol_id, method_name)
        if len(member_ids) == 1:
            confidence = (
                ResolutionConfidence.RESOLVED_STATIC
                if inherited or parameter_outcome.indirect or field_outcome.indirect
                else ResolutionConfidence.RESOLVED_EXACT
            )
            self._add_edge(
                EdgeKind.CALLS,
                source_id,
                member_ids[0],
                confidence,
                strategy,
                ref,
            )
            return
        if len(member_ids) > 1:
            unresolved(tuple(member_ids))
            return
        unresolved()

    def _enclosing_class(self, source_id: str) -> str | None:
        info = self.symbols_by_id.get(source_id)
        if info is None or info.parent_id is None:
            return None
        parent = self.symbols_by_id.get(info.parent_id)
        if parent is not None and parent.kind in (
            SymbolKind.CLASS,
            SymbolKind.INTERFACE,
            SymbolKind.ENUM,
        ):
            return parent.symbol_id
        return None

    def _resolve_references_and_calls(self) -> None:
        for extraction in self.extractions:
            path = extraction.relative_path
            for ref in self._sorted_refs(extraction):
                if ref.kind not in (ReferenceKind.REFERENCES, ReferenceKind.CALLS):
                    continue
                source_id = self._source_id(path, ref)
                if source_id is None:
                    continue
                if ref.kind is ReferenceKind.REFERENCES:
                    outcome = self._resolve_name_target(path, ref.target)
                    self._apply_outcome(EdgeKind.REFERENCES, source_id, ref, outcome)
                    continue
                self._resolve_call(path, source_id, ref)

    def _resolve_call(self, path: str, source_id: str, ref: ExtractedReference) -> None:
        if ref.extra.get("dynamic") == "true" or ref.evidence == "typescript:dynamic_import":
            self._add_unresolved(
                ReferenceKind.CALLS,
                source_id,
                ref.target,
                ResolutionConfidence.UNSUPPORTED_DYNAMIC,
                UnresolvedReason.DYNAMIC_DISPATCH,
                ResolutionStrategy.NAME_ONLY,
                ref,
            )
            return
        if ref.extra.get("local") == "true":
            self._add_unresolved(
                ReferenceKind.CALLS,
                source_id,
                ref.target,
                ResolutionConfidence.UNRESOLVED,
                UnresolvedReason.NO_DEFINITION,
                ResolutionStrategy.LOCAL_DEFINITION,
                ref,
            )
            return
        if "." in ref.target:
            self._resolve_member_call(path, source_id, ref)
            return
        outcome = self._resolve_name_target(path, ref.target)
        self._apply_outcome(EdgeKind.CALLS, source_id, ref, outcome)

    def _resolve_member_call(self, path: str, source_id: str, ref: ExtractedReference) -> None:
        parts = ref.target.split(".")
        root = parts[0]
        rest = parts[1:]
        target_id: str | None = None
        confidence = ResolutionConfidence.RESOLVED_EXACT
        strategy = ResolutionStrategy.MEMBER_LOOKUP
        if root == "this" and len(rest) == 2:
            self._resolve_this_field_member_call(path, source_id, ref, rest[0], rest[1])
            return
        if root not in ("this", "super") and len(rest) == 2:
            found, parameter_type = self._parameter_type_name(source_id, root)
            if found:
                self._resolve_parameter_field_member_call(
                    path, source_id, ref, parameter_type, rest[0], rest[1]
                )
                return
        if root in ("this", "super") and len(rest) == 1:
            class_id = self._enclosing_class(source_id)
            if class_id is not None:
                member_ids, inherited = self._lookup_member(
                    class_id, rest[0], include_own=root == "this"
                )
                if len(member_ids) == 1:
                    target_id = member_ids[0]
                    confidence = (
                        ResolutionConfidence.RESOLVED_STATIC
                        if inherited or root == "super"
                        else ResolutionConfidence.RESOLVED_EXACT
                    )
                elif len(member_ids) > 1:
                    self._add_unresolved(
                        ReferenceKind.CALLS,
                        source_id,
                        ref.target,
                        ResolutionConfidence.AMBIGUOUS,
                        UnresolvedReason.MULTIPLE_CANDIDATES,
                        strategy,
                        ref,
                        tuple(member_ids),
                    )
                    return
                else:
                    self._add_unresolved(
                        ReferenceKind.CALLS,
                        source_id,
                        ref.target,
                        ResolutionConfidence.UNRESOLVED,
                        UnresolvedReason.NO_DEFINITION,
                        strategy,
                        ref,
                    )
                    return
            else:
                self._add_unresolved(
                    ReferenceKind.CALLS,
                    source_id,
                    ref.target,
                    ResolutionConfidence.UNRESOLVED,
                    UnresolvedReason.NO_DEFINITION,
                    strategy,
                    ref,
                )
                return
        else:
            root_binding = self.imports.get(path, {}).get(root)
            if root_binding is not None:
                if root_binding.kind == "namespace":
                    if root_binding.target_path is not None and len(rest) == 1:
                        candidates = self.resolve_export(root_binding.target_path, rest[0])
                        candidate_ids = tuple(sorted({sid for sid, _ in candidates}))
                        if len(candidate_ids) == 1:
                            target_id = candidate_ids[0]
                            confidence = (
                                ResolutionConfidence.RESOLVED_STATIC
                                if dict(candidates).get(candidate_ids[0], False)
                                else ResolutionConfidence.RESOLVED_EXACT
                            )
                            strategy = ResolutionStrategy.IMPORT_RESOLUTION
                        elif len(candidate_ids) > 1:
                            self._add_unresolved(
                                ReferenceKind.CALLS,
                                source_id,
                                ref.target,
                                ResolutionConfidence.AMBIGUOUS,
                                UnresolvedReason.MULTIPLE_CANDIDATES,
                                ResolutionStrategy.IMPORT_RESOLUTION,
                                ref,
                                candidate_ids,
                            )
                            return
                        else:
                            self._add_unresolved(
                                ReferenceKind.CALLS,
                                source_id,
                                ref.target,
                                ResolutionConfidence.UNRESOLVED,
                                UnresolvedReason.NO_DEFINITION,
                                ResolutionStrategy.IMPORT_RESOLUTION,
                                ref,
                            )
                            return
                    else:
                        reason = root_binding.reason or UnresolvedReason.NO_DEFINITION
                        self._add_unresolved(
                            ReferenceKind.CALLS,
                            source_id,
                            ref.target,
                            ResolutionConfidence.UNRESOLVED,
                            reason,
                            ResolutionStrategy.IMPORT_RESOLUTION,
                            ref,
                        )
                        return
                else:
                    outcome = self._binding_outcome(root_binding)
                    if outcome.status == "bound" and len(rest) == 1:
                        root_id = outcome.symbol_ids[0]
                        info = self.symbols_by_id[root_id]
                        if info.kind in (
                            SymbolKind.CLASS,
                            SymbolKind.INTERFACE,
                            SymbolKind.ENUM,
                        ):
                            member_ids, inherited = self._lookup_member(root_id, rest[0])
                            if len(member_ids) == 1:
                                target_id = member_ids[0]
                                confidence = (
                                    ResolutionConfidence.RESOLVED_STATIC
                                    if inherited or outcome.indirect
                                    else ResolutionConfidence.RESOLVED_EXACT
                                )
                                strategy = ResolutionStrategy.MEMBER_LOOKUP
                            elif len(member_ids) > 1:
                                self._add_unresolved(
                                    ReferenceKind.CALLS,
                                    source_id,
                                    ref.target,
                                    ResolutionConfidence.AMBIGUOUS,
                                    UnresolvedReason.MULTIPLE_CANDIDATES,
                                    ResolutionStrategy.MEMBER_LOOKUP,
                                    ref,
                                    tuple(member_ids),
                                )
                                return
                            else:
                                self._add_unresolved(
                                    ReferenceKind.CALLS,
                                    source_id,
                                    ref.target,
                                    ResolutionConfidence.UNRESOLVED,
                                    UnresolvedReason.NO_DEFINITION,
                                    ResolutionStrategy.MEMBER_LOOKUP,
                                    ref,
                                )
                                return
                        else:
                            self._add_unresolved(
                                ReferenceKind.CALLS,
                                source_id,
                                ref.target,
                                ResolutionConfidence.UNRESOLVED,
                                UnresolvedReason.NO_DEFINITION,
                                ResolutionStrategy.MEMBER_LOOKUP,
                                ref,
                            )
                            return
                    elif outcome.status == "ambiguous":
                        self._add_unresolved(
                            ReferenceKind.CALLS,
                            source_id,
                            ref.target,
                            ResolutionConfidence.AMBIGUOUS,
                            UnresolvedReason.MULTIPLE_CANDIDATES,
                            ResolutionStrategy.IMPORT_RESOLUTION,
                            ref,
                            outcome.symbol_ids,
                        )
                        return
                    else:
                        self._add_unresolved(
                            ReferenceKind.CALLS,
                            source_id,
                            ref.target,
                            ResolutionConfidence.UNRESOLVED,
                            outcome.reason or UnresolvedReason.NO_DEFINITION,
                            outcome.strategy,
                            ref,
                        )
                        return
            else:
                local_id = self._local_symbol_id(path, root)
                if local_id is not None and len(rest) == 1:
                    info = self.symbols_by_id[local_id]
                    if info.kind in (
                        SymbolKind.CLASS,
                        SymbolKind.INTERFACE,
                        SymbolKind.ENUM,
                    ):
                        member_ids, inherited = self._lookup_member(local_id, rest[0])
                        if len(member_ids) == 1:
                            target_id = member_ids[0]
                            confidence = (
                                ResolutionConfidence.RESOLVED_STATIC
                                if inherited
                                else ResolutionConfidence.RESOLVED_EXACT
                            )
                            strategy = ResolutionStrategy.MEMBER_LOOKUP
                        elif len(member_ids) > 1:
                            self._add_unresolved(
                                ReferenceKind.CALLS,
                                source_id,
                                ref.target,
                                ResolutionConfidence.AMBIGUOUS,
                                UnresolvedReason.MULTIPLE_CANDIDATES,
                                ResolutionStrategy.MEMBER_LOOKUP,
                                ref,
                                tuple(member_ids),
                            )
                            return
                        else:
                            self._add_unresolved(
                                ReferenceKind.CALLS,
                                source_id,
                                ref.target,
                                ResolutionConfidence.UNRESOLVED,
                                UnresolvedReason.NO_DEFINITION,
                                ResolutionStrategy.MEMBER_LOOKUP,
                                ref,
                            )
                            return
                    else:
                        self._add_unresolved(
                            ReferenceKind.CALLS,
                            source_id,
                            ref.target,
                            ResolutionConfidence.UNRESOLVED,
                            UnresolvedReason.NO_DEFINITION,
                            ResolutionStrategy.MEMBER_LOOKUP,
                            ref,
                        )
                        return
                if target_id is None:
                    if root in KNOWN_GLOBALS:
                        self._add_unresolved(
                            ReferenceKind.CALLS,
                            source_id,
                            ref.target,
                            ResolutionConfidence.UNRESOLVED,
                            UnresolvedReason.EXTERNAL_DEPENDENCY,
                            ResolutionStrategy.MEMBER_LOOKUP,
                            ref,
                        )
                    else:
                        self._add_unresolved(
                            ReferenceKind.CALLS,
                            source_id,
                            ref.target,
                            ResolutionConfidence.UNRESOLVED,
                            UnresolvedReason.NO_DEFINITION,
                            ResolutionStrategy.MEMBER_LOOKUP,
                            ref,
                        )
                    return
        if target_id is not None:
            self._add_edge(
                EdgeKind.CALLS,
                source_id,
                target_id,
                confidence,
                strategy,
                ref,
            )

    @staticmethod
    def _edge_sort_key(
        edge: ResolvedEdge,
    ) -> tuple[object, ...]:
        span: SourceSpan = edge.reference_span
        return (
            edge.edge_kind.value,
            edge.source_symbol_id,
            edge.target_symbol_id,
            edge.confidence.value,
            edge.strategy.value,
            span.start_line,
            span.start_column,
            span.end_line,
            span.end_column,
            edge.evidence,
        )

    @staticmethod
    def _unresolved_sort_key(
        item: UnresolvedReference,
    ) -> tuple[object, ...]:
        span = item.reference_span
        return (
            item.reference_kind.value,
            item.source_symbol_id,
            item.target,
            item.confidence.value,
            item.reason.value,
            item.strategy.value,
            span.start_line,
            span.start_column,
            span.end_line,
            span.end_column,
            item.candidates,
            item.evidence,
        )

    def _collect_result(self) -> ResolutionResult:
        edge_map: dict[tuple[EdgeKind, str, str], ResolvedEdge] = {}
        for edge in self.edges:
            edge_key = (edge.edge_kind, edge.source_symbol_id, edge.target_symbol_id)
            existing_edge = edge_map.get(edge_key)
            if existing_edge is None or self._edge_sort_key(edge) < self._edge_sort_key(
                existing_edge
            ):
                edge_map[edge_key] = edge
        ordered_edges = tuple(sorted(edge_map.values(), key=self._edge_sort_key))

        unresolved_map: dict[
            tuple[ReferenceKind, str, str, ResolutionConfidence, UnresolvedReason],
            UnresolvedReference,
        ] = {}
        for item in self.unresolved:
            unresolved_key = (
                item.reference_kind,
                item.source_symbol_id,
                item.target,
                item.confidence,
                item.reason,
            )
            existing_unresolved = unresolved_map.get(unresolved_key)
            if existing_unresolved is None or self._unresolved_sort_key(
                item
            ) < self._unresolved_sort_key(existing_unresolved):
                unresolved_map[unresolved_key] = item
        ordered_unresolved = tuple(sorted(unresolved_map.values(), key=self._unresolved_sort_key))
        return ResolutionResult(edges=ordered_edges, unresolved=ordered_unresolved)

    def run(self) -> ResolutionResult:
        self._resolve_imports()
        self._resolve_exports()
        self._resolve_heritage()
        self._resolve_references_and_calls()
        return self._collect_result()


class TypeScriptResolver:
    """`ReferenceResolver` adapter for TypeScript/JavaScript projects (D9)."""

    def resolve(
        self,
        extractions: Sequence[ExtractionResult],
        project_index: ProjectIndex,
    ) -> ResolutionResult:
        return _Resolver(extractions, project_index).run()
