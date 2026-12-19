"""Static Python resolver: binds extracted references to project symbols (S6, S7, D9)."""

from __future__ import annotations

import builtins
from dataclasses import dataclass
from typing import TYPE_CHECKING

from mnemora.code_intel.extraction import ExtractedReference, ExtractionResult, SourceSpan
from mnemora.code_intel.ids import symbol_id
from mnemora.code_intel.kinds import (
    EdgeKind,
    ReferenceKind,
    ResolutionConfidence,
    ResolutionStrategy,
    SymbolKind,
    UnresolvedReason,
)
from mnemora.code_intel.resolution import (
    IndexedSymbol,
    ProjectIndex,
    ResolutionResult,
    ResolvedEdge,
    UnresolvedReference,
)
from mnemora.infra.codeintel.python_support import (
    DYNAMIC_SIMPLE_CALLS,
    module_package_parts,
    module_qualified_name,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

_CALLABLE_KINDS = frozenset(
    {
        SymbolKind.FUNCTION,
        SymbolKind.METHOD,
        SymbolKind.CLASS,
        SymbolKind.INTERFACE,
        SymbolKind.ENUM,
    }
)
_CLASS_KINDS = frozenset({SymbolKind.CLASS, SymbolKind.INTERFACE, SymbolKind.ENUM})
_MEMBER_KINDS = frozenset(
    {
        SymbolKind.FUNCTION,
        SymbolKind.METHOD,
        SymbolKind.PROPERTY,
        SymbolKind.VARIABLE,
        SymbolKind.CONSTANT,
    }
)


@dataclass(frozen=True, slots=True)
class _Binding:
    relative_path: str
    module: str
    level: int
    imported: str | None
    alias: str | None

    @property
    def local_name(self) -> str:
        if self.imported is not None:
            return self.alias or self.imported
        if self.alias:
            return self.alias
        return self.module.split(".", 1)[0]


@dataclass(frozen=True, slots=True)
class _Resolved:
    target: IndexedSymbol
    confidence: ResolutionConfidence
    strategy: ResolutionStrategy


@dataclass(frozen=True, slots=True)
class _Unresolved:
    confidence: ResolutionConfidence
    reason: UnresolvedReason
    strategy: ResolutionStrategy
    candidates: tuple[str, ...] = ()


_Outcome = _Resolved | _Unresolved


def _confidence_rank(value: ResolutionConfidence) -> int:
    return 0 if value is ResolutionConfidence.RESOLVED_EXACT else 1


class _PythonResolverRun:
    def __init__(
        self,
        extractions: Sequence[ExtractionResult],
        project_index: ProjectIndex,
    ) -> None:
        self._tenant_id = project_index.tenant_id
        self._project_id = project_index.project_id
        self._extractions = sorted(extractions, key=lambda item: item.relative_path)
        self._local_to_id: dict[tuple[str, str], str] = {}
        self._symbols: dict[str, IndexedSymbol] = {}
        self._module_by_qname: dict[str, IndexedSymbol] = {}
        self._file_module: dict[str, IndexedSymbol] = {}
        self._children: dict[str, list[IndexedSymbol]] = {}
        self._bindings_by_scope: dict[str, dict[str, _Binding]] = {}
        self._base_map: dict[str, list[str]] = {}
        self._roots: set[str] = set()
        self._edges: dict[tuple[EdgeKind, str, str], ResolvedEdge] = {}
        self._unresolved: dict[
            tuple[ReferenceKind, str, str, ResolutionConfidence, UnresolvedReason],
            UnresolvedReference,
        ] = {}
        self._prepare(project_index)

    # -- setup ----------------------------------------------------------------

    def _prepare(self, project_index: ProjectIndex) -> None:
        for extraction in self._extractions:
            for symbol in extraction.symbols:
                derived = symbol_id(
                    self._tenant_id,
                    self._project_id,
                    extraction.relative_path,
                    symbol.kind,
                    symbol.qualified_name,
                )
                self._local_to_id[(extraction.relative_path, symbol.local_key)] = derived
        for indexed in project_index.symbols:
            self._symbols[indexed.symbol_id] = indexed
        for extraction in self._extractions:
            for symbol in extraction.symbols:
                derived = self._local_to_id[(extraction.relative_path, symbol.local_key)]
                if derived in self._symbols:
                    continue
                parent_id = (
                    self._local_to_id.get((extraction.relative_path, symbol.parent_key))
                    if symbol.parent_key is not None
                    else None
                )
                self._symbols[derived] = IndexedSymbol(
                    symbol_id=derived,
                    relative_path=extraction.relative_path,
                    kind=symbol.kind,
                    name=symbol.name,
                    qualified_name=symbol.qualified_name,
                    parent_symbol_id=parent_id,
                    exported=symbol.exported,
                )
        ordered_symbols = sorted(
            self._symbols.values(),
            key=lambda item: (item.relative_path, item.symbol_id),
        )
        for indexed in ordered_symbols:
            if indexed.parent_symbol_id is not None:
                self._children.setdefault(indexed.parent_symbol_id, []).append(indexed)
            if indexed.kind is SymbolKind.MODULE:
                self._module_by_qname.setdefault(indexed.qualified_name, indexed)
                self._file_module.setdefault(indexed.relative_path, indexed)
        for children in self._children.values():
            children.sort(
                key=lambda item: (item.name, item.kind.value, item.qualified_name, item.symbol_id)
            )
        known_files: set[str] = {item.relative_path for item in project_index.files}
        known_files.update(indexed.relative_path for indexed in ordered_symbols)
        for relative_path in sorted(known_files):
            self._roots.add(module_qualified_name(relative_path).split(".", 1)[0])
        for extraction in self._extractions:
            references = sorted(
                extraction.references,
                key=lambda item: (
                    item.span.start_line,
                    item.span.start_column,
                    item.kind.value,
                    item.target,
                ),
            )
            for reference in references:
                if reference.kind is ReferenceKind.IMPORTS:
                    self._register_binding(extraction, reference.source_key, dict(reference.extra))

    def _register_binding(
        self,
        extraction: ExtractionResult,
        source_key: str,
        extra: dict[str, str] | None,
    ) -> None:
        extra_map = dict(extra or {})
        imported = extra_map.get("imported")
        if imported == "*":
            return
        raw_level = extra_map.get("level", "0")
        try:
            level = int(raw_level)
        except ValueError:
            level = 0
        binding = _Binding(
            relative_path=extraction.relative_path,
            module=extra_map.get("module", ""),
            level=max(level, 0),
            imported=imported,
            alias=extra_map.get("alias"),
        )
        scope_id = self._source_id(extraction.relative_path, source_key)
        if scope_id is None:
            return
        self._bindings_by_scope.setdefault(scope_id, {})[binding.local_name] = binding

    def _source_id(self, relative_path: str, source_key: str) -> str | None:
        return self._local_to_id.get((relative_path, source_key))

    # -- resolution entry point ----------------------------------------------

    def resolve(self) -> ResolutionResult:
        for extraction in self._extractions:
            for reference in self._sorted_references(extraction):
                if reference.kind is ReferenceKind.IMPORTS:
                    self._resolve_import(extraction, reference)
        for extraction in self._extractions:
            for reference in self._sorted_references(extraction):
                if reference.kind is ReferenceKind.EXTENDS:
                    self._resolve_extends(extraction, reference)
        for extraction in self._extractions:
            for reference in self._sorted_references(extraction):
                if reference.kind is ReferenceKind.CALLS:
                    self._resolve_call(extraction, reference)
                elif reference.kind is ReferenceKind.REFERENCES:
                    self._resolve_reference(extraction, reference)
        edges = tuple(
            sorted(
                self._edges.values(),
                key=lambda item: (
                    item.edge_kind.value,
                    item.source_symbol_id,
                    item.target_symbol_id,
                    item.confidence.value,
                ),
            )
        )
        unresolved = tuple(
            sorted(
                self._unresolved.values(),
                key=lambda item: (
                    item.reference_kind.value,
                    item.source_symbol_id,
                    item.target,
                    item.confidence.value,
                    item.reason.value,
                    item.candidates,
                ),
            )
        )
        return ResolutionResult(edges=edges, unresolved=unresolved)

    def _sorted_references(self, extraction: ExtractionResult) -> list[ExtractedReference]:
        return sorted(
            extraction.references,
            key=lambda item: (
                item.span.start_line,
                item.span.start_column,
                item.kind.value,
                item.target,
                item.source_key,
            ),
        )

    # -- edge/unresolved accumulation ----------------------------------------

    def _add_edge(
        self,
        edge_kind: EdgeKind,
        source_id: str,
        target_id: str,
        confidence: ResolutionConfidence,
        strategy: ResolutionStrategy,
        evidence: str,
        span: SourceSpan,
    ) -> None:
        if confidence is not ResolutionConfidence.RESOLVED_EXACT and (
            confidence is not ResolutionConfidence.RESOLVED_STATIC
        ):
            return
        key = (edge_kind, source_id, target_id)
        candidate = ResolvedEdge(
            edge_kind=edge_kind,
            source_symbol_id=source_id,
            target_symbol_id=target_id,
            confidence=confidence,
            strategy=strategy,
            evidence=evidence,
            reference_span=span,
        )
        existing = self._edges.get(key)
        if existing is None or _confidence_rank(confidence) < _confidence_rank(existing.confidence):
            self._edges[key] = candidate

    def _add_unresolved(
        self,
        reference_kind: ReferenceKind,
        source_id: str,
        target: str,
        confidence: ResolutionConfidence,
        reason: UnresolvedReason,
        strategy: ResolutionStrategy,
        evidence: str,
        span: SourceSpan,
        candidates: tuple[str, ...] = (),
    ) -> None:
        unique_candidates = tuple(sorted(set(candidates)))
        if confidence is ResolutionConfidence.AMBIGUOUS and len(unique_candidates) < 2:
            confidence = ResolutionConfidence.UNRESOLVED
            reason = UnresolvedReason.NO_DEFINITION
            unique_candidates = ()
        key = (reference_kind, source_id, target, confidence, reason)
        if key in self._unresolved:
            return
        self._unresolved[key] = UnresolvedReference(
            reference_kind=reference_kind,
            source_symbol_id=source_id,
            target=target,
            confidence=confidence,
            reason=reason,
            strategy=strategy,
            evidence=evidence,
            reference_span=span,
            candidates=unique_candidates,
        )

    def _record_outcome(
        self,
        reference_kind: ReferenceKind,
        edge_kind: EdgeKind,
        source_id: str,
        target_text: str,
        outcome: _Outcome,
        evidence: str,
        span: SourceSpan,
        *,
        callable_only: bool = False,
        class_only: bool = False,
    ) -> None:
        if isinstance(outcome, _Resolved):
            target = outcome.target
            valid = True
            if callable_only and target.kind not in _CALLABLE_KINDS:
                valid = False
            if class_only and target.kind not in _CLASS_KINDS:
                valid = False
            if valid:
                self._add_edge(
                    edge_kind,
                    source_id,
                    target.symbol_id,
                    outcome.confidence,
                    outcome.strategy,
                    evidence,
                    span,
                )
                return
            self._add_unresolved(
                reference_kind,
                source_id,
                target_text,
                ResolutionConfidence.UNRESOLVED,
                UnresolvedReason.NO_DEFINITION,
                outcome.strategy,
                evidence,
                span,
            )
            return
        self._add_unresolved(
            reference_kind,
            source_id,
            target_text,
            outcome.confidence,
            outcome.reason,
            outcome.strategy,
            evidence,
            span,
            outcome.candidates,
        )

    # -- imports --------------------------------------------------------------

    def _resolve_module(
        self,
        relative_path: str,
        level: int,
        module: str,
    ) -> tuple[str, IndexedSymbol | None, UnresolvedReason]:
        module_parts = [part for part in module.split(".") if part]
        if level > 0:
            package = list(module_package_parts(relative_path))
            drop = level - 1
            if drop > len(package):
                return "", None, UnresolvedReason.MODULE_NOT_FOUND
            base = package[: len(package) - drop] if drop else package
            parts = [*base, *module_parts]
        else:
            parts = module_parts
        qualified = ".".join(parts)
        if not qualified:
            return "", None, UnresolvedReason.MODULE_NOT_FOUND
        symbol = self._module_by_qname.get(qualified)
        if symbol is not None:
            return qualified, symbol, UnresolvedReason.MODULE_NOT_FOUND
        if level == 0 and qualified.split(".", 1)[0] not in self._roots:
            return qualified, None, UnresolvedReason.EXTERNAL_DEPENDENCY
        return qualified, None, UnresolvedReason.MODULE_NOT_FOUND

    def _resolve_import(self, extraction: ExtractionResult, reference: ExtractedReference) -> None:
        source_id = self._source_id(extraction.relative_path, reference.source_key)
        if source_id is None:
            return
        module_source_id = self._module_id(source_id)
        extra = dict(reference.extra)
        level = self._level_from_extra(extra)
        module = extra.get("module", "")
        qualified, module_symbol, reason = self._resolve_module(
            extraction.relative_path, level, module
        )
        imported = extra.get("imported")
        if module_symbol is None and imported:
            sub_qname = f"{qualified}.{imported}" if qualified else imported
            module_symbol = self._module_by_qname.get(sub_qname)
        if module_symbol is not None:
            self._add_edge(
                EdgeKind.IMPORTS,
                module_source_id,
                module_symbol.symbol_id,
                ResolutionConfidence.RESOLVED_EXACT,
                ResolutionStrategy.IMPORT_RESOLUTION,
                reference.evidence,
                reference.span,
            )
            return
        self._add_unresolved(
            ReferenceKind.IMPORTS,
            module_source_id,
            reference.target,
            ResolutionConfidence.UNRESOLVED,
            reason,
            ResolutionStrategy.IMPORT_RESOLUTION,
            reference.evidence,
            reference.span,
        )

    def _level_from_extra(self, extra: dict[str, str]) -> int:
        try:
            return max(int(extra.get("level", "0")), 0)
        except ValueError:
            return 0

    def _resolve_binding(
        self,
        binding: _Binding,
        depth: int,
        visited: frozenset[tuple[str, str]],
    ) -> _Outcome:
        if binding.imported is not None:
            return self._resolve_imported_symbol(
                binding.relative_path,
                binding.level,
                binding.module,
                binding.imported,
                depth,
                visited,
            )
        _qualified, module_symbol, reason = self._resolve_module(
            binding.relative_path, binding.level, binding.module
        )
        if module_symbol is not None:
            confidence = (
                ResolutionConfidence.RESOLVED_EXACT
                if depth == 0
                else ResolutionConfidence.RESOLVED_STATIC
            )
            return _Resolved(module_symbol, confidence, ResolutionStrategy.IMPORT_RESOLUTION)
        return _Unresolved(
            ResolutionConfidence.UNRESOLVED,
            reason,
            ResolutionStrategy.IMPORT_RESOLUTION,
        )

    def _resolve_imported_symbol(
        self,
        relative_path: str,
        level: int,
        module: str,
        imported: str,
        depth: int,
        visited: frozenset[tuple[str, str]],
    ) -> _Outcome:
        qualified, module_symbol, reason = self._resolve_module(relative_path, level, module)
        if module_symbol is None:
            sub_qname = f"{qualified}.{imported}" if qualified else imported
            sub = self._module_by_qname.get(sub_qname)
            if sub is not None:
                confidence = (
                    ResolutionConfidence.RESOLVED_EXACT
                    if depth == 0
                    else ResolutionConfidence.RESOLVED_STATIC
                )
                return _Resolved(sub, confidence, ResolutionStrategy.IMPORT_RESOLUTION)
            return _Unresolved(
                ResolutionConfidence.UNRESOLVED,
                reason,
                ResolutionStrategy.IMPORT_RESOLUTION,
            )
        matches = [
            child
            for child in self._children.get(module_symbol.symbol_id, [])
            if child.name == imported
        ]
        if matches:
            confidence = (
                ResolutionConfidence.RESOLVED_EXACT
                if depth == 0
                else ResolutionConfidence.RESOLVED_STATIC
            )
            if len(matches) == 1:
                return _Resolved(matches[0], confidence, ResolutionStrategy.IMPORT_RESOLUTION)
            return _Unresolved(
                ResolutionConfidence.AMBIGUOUS,
                UnresolvedReason.MULTIPLE_CANDIDATES,
                ResolutionStrategy.IMPORT_RESOLUTION,
                tuple(sorted(item.symbol_id for item in matches)),
            )
        sub_qname = f"{module_symbol.qualified_name}.{imported}"
        sub = self._module_by_qname.get(sub_qname)
        if sub is not None:
            confidence = (
                ResolutionConfidence.RESOLVED_EXACT
                if depth == 0
                else ResolutionConfidence.RESOLVED_STATIC
            )
            return _Resolved(sub, confidence, ResolutionStrategy.IMPORT_RESOLUTION)
        reexport = self._bindings_by_scope.get(module_symbol.symbol_id, {}).get(imported)
        if reexport is not None:
            visit_key = (module_symbol.symbol_id, imported)
            if visit_key not in visited:
                return self._resolve_binding(reexport, depth + 1, visited | {visit_key})
        return _Unresolved(
            ResolutionConfidence.UNRESOLVED,
            UnresolvedReason.NO_DEFINITION,
            ResolutionStrategy.IMPORT_RESOLUTION,
        )

    # -- name and member lookup ----------------------------------------------

    def _module_id(self, symbol_id_value: str) -> str:
        current: IndexedSymbol | None = self._symbols.get(symbol_id_value)
        seen: set[str] = set()
        while current is not None and current.symbol_id not in seen:
            seen.add(current.symbol_id)
            if current.kind is SymbolKind.MODULE:
                return current.symbol_id
            current = (
                self._symbols.get(current.parent_symbol_id)
                if current.parent_symbol_id is not None
                else None
            )
        return symbol_id_value

    def _scope_chain(self, source_id: str) -> list[str]:
        chain: list[str] = []
        seen: set[str] = set()
        current = self._symbols.get(source_id)
        while current is not None and current.symbol_id not in seen:
            seen.add(current.symbol_id)
            chain.append(current.symbol_id)
            if current.parent_symbol_id is None:
                break
            current = self._symbols.get(current.parent_symbol_id)
        return chain

    def _find_local_symbol(self, source_id: str, name: str) -> _Outcome | None:
        for scope_id in self._scope_chain(source_id):
            scope = self._symbols.get(scope_id)
            if scope is None:
                continue
            if scope.kind in _CLASS_KINDS:
                continue
            matches = [child for child in self._children.get(scope_id, []) if child.name == name]
            if not matches:
                continue
            if len(matches) == 1:
                return _Resolved(
                    matches[0],
                    ResolutionConfidence.RESOLVED_EXACT,
                    ResolutionStrategy.LOCAL_DEFINITION,
                )
            return _Unresolved(
                ResolutionConfidence.AMBIGUOUS,
                UnresolvedReason.MULTIPLE_CANDIDATES,
                ResolutionStrategy.LOCAL_DEFINITION,
                tuple(sorted(item.symbol_id for item in matches)),
            )
        return None

    def _find_binding(self, source_id: str, name: str) -> _Binding | None:
        for scope_id in self._scope_chain(source_id):
            binding = self._bindings_by_scope.get(scope_id, {}).get(name)
            if binding is not None:
                return binding
        return None

    def _resolve_simple_name(self, source_id: str, name: str) -> _Outcome:
        local = self._find_local_symbol(source_id, name)
        if local is not None:
            return local
        binding = self._find_binding(source_id, name)
        if binding is not None:
            return self._resolve_binding(binding, 0, frozenset())
        if hasattr(builtins, name):
            return _Unresolved(
                ResolutionConfidence.UNRESOLVED,
                UnresolvedReason.EXTERNAL_DEPENDENCY,
                ResolutionStrategy.NAME_ONLY,
            )
        return _Unresolved(
            ResolutionConfidence.UNRESOLVED,
            UnresolvedReason.NO_DEFINITION,
            ResolutionStrategy.NAME_ONLY,
        )

    def _resolve_attributes(
        self,
        base: IndexedSymbol,
        attributes: tuple[str, ...],
        confidence: ResolutionConfidence,
        strategy: ResolutionStrategy,
    ) -> _Outcome:
        current = base
        active_strategy = strategy
        active_confidence = confidence
        for part in attributes:
            if current.kind in _CLASS_KINDS:
                active_strategy = ResolutionStrategy.MEMBER_LOOKUP
            matches = [
                child for child in self._children.get(current.symbol_id, []) if child.name == part
            ]
            if not matches and current.kind is SymbolKind.MODULE:
                sub = self._module_by_qname.get(f"{current.qualified_name}.{part}")
                if sub is not None:
                    current = sub
                    continue
            if not matches:
                return _Unresolved(
                    ResolutionConfidence.UNRESOLVED,
                    UnresolvedReason.NO_DEFINITION,
                    active_strategy,
                )
            if len(matches) > 1:
                return _Unresolved(
                    ResolutionConfidence.AMBIGUOUS,
                    UnresolvedReason.MULTIPLE_CANDIDATES,
                    active_strategy,
                    tuple(sorted(item.symbol_id for item in matches)),
                )
            current = matches[0]
            if (
                current.kind is not SymbolKind.MODULE
                and active_confidence is not ResolutionConfidence.RESOLVED_STATIC
            ):
                active_confidence = ResolutionConfidence.RESOLVED_EXACT
        return _Resolved(current, active_confidence, active_strategy)

    def _resolve_dotted(self, source_id: str, target: str) -> _Outcome:
        parts = tuple(part for part in target.split(".") if part)
        if len(parts) < 2:
            return _Unresolved(
                ResolutionConfidence.UNRESOLVED,
                UnresolvedReason.NO_DEFINITION,
                ResolutionStrategy.NAME_ONLY,
            )
        head, rest = parts[0], parts[1:]
        local = self._find_local_symbol(source_id, head)
        if local is not None:
            if isinstance(local, _Resolved):
                return self._resolve_attributes(
                    local.target, rest, local.confidence, local.strategy
                )
            return local
        binding = self._find_binding(source_id, head)
        if binding is not None:
            if binding.imported is None:
                _qualified, module_symbol, reason = self._resolve_module(
                    binding.relative_path, binding.level, binding.module
                )
                if module_symbol is None:
                    return _Unresolved(
                        ResolutionConfidence.UNRESOLVED,
                        reason,
                        ResolutionStrategy.IMPORT_RESOLUTION,
                    )
                return self._resolve_attributes(
                    module_symbol,
                    rest,
                    ResolutionConfidence.RESOLVED_EXACT,
                    ResolutionStrategy.IMPORT_RESOLUTION,
                )
            base_outcome = self._resolve_binding(binding, 0, frozenset())
            if isinstance(base_outcome, _Resolved):
                return self._resolve_attributes(
                    base_outcome.target,
                    rest,
                    base_outcome.confidence,
                    base_outcome.strategy,
                )
            return base_outcome
        return _Unresolved(
            ResolutionConfidence.UNRESOLVED,
            UnresolvedReason.EXTERNAL_DEPENDENCY,
            ResolutionStrategy.NAME_ONLY,
        )

    def _resolve_target(self, source_id: str, target: str) -> _Outcome:
        if "." in target:
            return self._resolve_dotted(source_id, target)
        return self._resolve_simple_name(source_id, target)

    # -- extends --------------------------------------------------------------

    def _resolve_extends(self, extraction: ExtractionResult, reference: ExtractedReference) -> None:
        source_id = self._source_id(extraction.relative_path, reference.source_key)
        if source_id is None:
            return
        outcome = self._resolve_target(source_id, reference.target)
        self._record_outcome(
            ReferenceKind.EXTENDS,
            EdgeKind.EXTENDS,
            source_id,
            reference.target,
            outcome,
            reference.evidence,
            reference.span,
            class_only=True,
        )
        if isinstance(outcome, _Resolved) and outcome.target.kind in _CLASS_KINDS:
            bases = self._base_map.setdefault(source_id, [])
            if outcome.target.symbol_id not in bases:
                bases.append(outcome.target.symbol_id)

    # -- calls ---------------------------------------------------------------

    def _is_dynamic_call(
        self,
        source_id: str,
        reference: ExtractedReference,
    ) -> bool:
        if reference.extra.get("dynamic"):
            return True
        target = reference.target
        if target in DYNAMIC_SIMPLE_CALLS:
            return True
        if target == "importlib.import_module":
            return True
        if target.endswith(".import_module"):
            head = target.split(".", 1)[0]
            if head == "importlib":
                return True
            binding = self._find_binding(source_id, head)
            if binding is not None and binding.imported is None and binding.module == "importlib":
                return True
        if "." not in target:
            binding = self._find_binding(source_id, target)
            if (
                binding is not None
                and binding.module == "importlib"
                and binding.imported == "import_module"
            ):
                return True
        return False

    def _resolve_call(self, extraction: ExtractionResult, reference: ExtractedReference) -> None:
        source_id = self._source_id(extraction.relative_path, reference.source_key)
        if source_id is None:
            return
        target_text = reference.target
        if self._is_dynamic_call(source_id, reference):
            self._add_unresolved(
                ReferenceKind.CALLS,
                source_id,
                target_text,
                ResolutionConfidence.UNSUPPORTED_DYNAMIC,
                UnresolvedReason.DYNAMIC_DISPATCH,
                ResolutionStrategy.NAME_ONLY,
                reference.evidence,
                reference.span,
            )
            return
        if target_text.startswith("self.") or target_text.startswith("cls."):
            member = target_text.split(".", 1)[1]
            if "." in member or not member:
                self._add_unresolved(
                    ReferenceKind.CALLS,
                    source_id,
                    target_text,
                    ResolutionConfidence.UNRESOLVED,
                    UnresolvedReason.NO_DEFINITION,
                    ResolutionStrategy.MEMBER_LOOKUP,
                    reference.evidence,
                    reference.span,
                )
                return
            class_id = self._enclosing_class(source_id)
            if class_id is None:
                outcome: _Outcome = _Unresolved(
                    ResolutionConfidence.UNRESOLVED,
                    UnresolvedReason.NO_DEFINITION,
                    ResolutionStrategy.MEMBER_LOOKUP,
                )
            else:
                outcome = self._lookup_member(class_id, member)
            self._record_outcome(
                ReferenceKind.CALLS,
                EdgeKind.CALLS,
                source_id,
                target_text,
                outcome,
                reference.evidence,
                reference.span,
                callable_only=True,
            )
            return
        outcome = self._resolve_target(source_id, target_text)
        self._record_outcome(
            ReferenceKind.CALLS,
            EdgeKind.CALLS,
            source_id,
            target_text,
            outcome,
            reference.evidence,
            reference.span,
            callable_only=True,
        )

    def _enclosing_class(self, source_id: str) -> str | None:
        for scope_id in self._scope_chain(source_id):
            symbol = self._symbols.get(scope_id)
            if symbol is not None and symbol.kind in _CLASS_KINDS:
                return scope_id
        return None

    def _direct_members(self, class_id: str, member: str) -> list[IndexedSymbol]:
        return [
            child
            for child in self._children.get(class_id, [])
            if child.name == member and child.kind in _MEMBER_KINDS
        ]

    def _inherited_members(
        self,
        class_id: str,
        member: str,
        visited: frozenset[str],
    ) -> list[IndexedSymbol]:
        if class_id in visited:
            return []
        direct = self._direct_members(class_id, member)
        if direct:
            return direct
        found: dict[str, IndexedSymbol] = {}
        next_visited = visited | {class_id}
        for base_id in self._base_map.get(class_id, []):
            for item in self._inherited_members(base_id, member, next_visited):
                found[item.symbol_id] = item
        return list(found.values())

    def _lookup_member(self, class_id: str, member: str) -> _Outcome:
        direct = self._direct_members(class_id, member)
        if len(direct) == 1:
            return _Resolved(
                direct[0],
                ResolutionConfidence.RESOLVED_EXACT,
                ResolutionStrategy.MEMBER_LOOKUP,
            )
        if len(direct) > 1:
            return _Unresolved(
                ResolutionConfidence.AMBIGUOUS,
                UnresolvedReason.MULTIPLE_CANDIDATES,
                ResolutionStrategy.MEMBER_LOOKUP,
                tuple(sorted(item.symbol_id for item in direct)),
            )
        inherited = self._inherited_members(class_id, member, frozenset())
        if len(inherited) == 1:
            return _Resolved(
                inherited[0],
                ResolutionConfidence.RESOLVED_STATIC,
                ResolutionStrategy.MEMBER_LOOKUP,
            )
        if len(inherited) > 1:
            return _Unresolved(
                ResolutionConfidence.AMBIGUOUS,
                UnresolvedReason.MULTIPLE_CANDIDATES,
                ResolutionStrategy.MEMBER_LOOKUP,
                tuple(sorted(item.symbol_id for item in inherited)),
            )
        return _Unresolved(
            ResolutionConfidence.UNRESOLVED,
            UnresolvedReason.NO_DEFINITION,
            ResolutionStrategy.MEMBER_LOOKUP,
        )

    # -- references ----------------------------------------------------------

    def _resolve_reference(
        self, extraction: ExtractionResult, reference: ExtractedReference
    ) -> None:
        source_id = self._source_id(extraction.relative_path, reference.source_key)
        if source_id is None:
            return
        outcome = self._resolve_target(source_id, reference.target)
        self._record_outcome(
            ReferenceKind.REFERENCES,
            EdgeKind.REFERENCES,
            source_id,
            reference.target,
            outcome,
            reference.evidence,
            reference.span,
        )


class PythonResolver:
    """Deterministic D9 resolver that uses only the supplied ProjectIndex (S3, S7)."""

    def resolve(
        self,
        extractions: Sequence[ExtractionResult],
        project_index: ProjectIndex,
    ) -> ResolutionResult:
        return _PythonResolverRun(extractions, project_index).resolve()
