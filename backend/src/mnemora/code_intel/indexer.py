"""Code indexer service: full `index` and incremental `sync` (S9, S14, D7)."""

from __future__ import annotations

import errno
import hashlib
import json
import uuid
from collections import deque
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import PurePosixPath

import structlog

from mnemora.code_intel.discovery import (
    DiscoveredFile,
    DiscoveryResult,
    ProjectTooLargeError,
    ReadPathRejected,
    SkippedEntry,
    SkipReason,
    resolve_source_path,
)
from mnemora.code_intel.extraction import (
    ExtractedSymbol,
    ExtractionError,
    ExtractionResult,
)
from mnemora.code_intel.filesystem import RepositoryFileSystem
from mnemora.code_intel.freshness import invalidate_freshness_cache
from mnemora.code_intel.ids import symbol_id
from mnemora.code_intel.index_ports import (
    Clock,
    CodeDiscovery,
    CodeUnitOfWork,
    ExtractorRegistry,
    RationaleProposalSink,
    ResolverRegistry,
    RetryableUnresolvedReference,
    RunCounts,
    StoredFile,
    read_source_chunks,
)
from mnemora.code_intel.kinds import (
    Language,
    ReferenceKind,
    ResolutionConfidence,
    SymbolKind,
    UnresolvedReason,
)
from mnemora.code_intel.ports import ReferenceResolver
from mnemora.code_intel.registration import RegisteredProject
from mnemora.code_intel.resolution import (
    IndexedSymbol,
    ProjectIndex,
    ResolutionResult,
    ResolvedEdge,
    UnresolvedReference,
)

logger = structlog.get_logger("mnemora.code_intel.indexer")

_RETRYABLE_REASONS = frozenset(
    {
        UnresolvedReason.TARGET_REMOVED,
        UnresolvedReason.MODULE_NOT_FOUND,
        UnresolvedReason.NO_DEFINITION,
        UnresolvedReason.MULTIPLE_CANDIDATES,
    }
)

# Bounds for the scoped sync dependency closure (documented in
# `code_project_index.py`). Exceeding either bound falls back to the full
# project index so equivalence never depends on the bound.
_SYNC_CLOSURE_MAX_DEPTH = 32
_SYNC_CLOSURE_MAX_FRACTION_DENOMINATOR = 4  # closure > 25% of discovered files


def _name_tokens(value: str) -> frozenset[str]:
    raw = value.strip()
    if not raw:
        return frozenset()
    tokens = {raw}
    slash_parts = [
        part for part in raw.replace("\\", "/").split("/") if part and part not in (".", "..")
    ]
    if slash_parts:
        tokens.add(slash_parts[-1])
    dot_parts = [part for part in raw.split(".") if part]
    if dot_parts:
        tokens.add(dot_parts[-1])
    return frozenset(tokens)


def _path_tokens(relative_path: str) -> frozenset[str]:
    path = PurePosixPath(relative_path)
    tokens = set(_name_tokens(path.with_suffix("").as_posix()))
    if path.stem in {"__init__", "index"}:
        parent = path.parent.as_posix()
        if parent not in {"", "."}:
            tokens.update(_name_tokens(parent))
    return frozenset(tokens)


_TS_SOURCE_EXTENSIONS = (
    ".ts",
    ".tsx",
    ".mts",
    ".cts",
    ".js",
    ".jsx",
    ".mjs",
    ".cjs",
)
_TS_EMITTED_TO_SOURCE_EXTENSION = {
    ".js": ".ts",
    ".jsx": ".tsx",
    ".mjs": ".mts",
    ".cjs": ".cts",
}


def _python_module_name(relative_path: str) -> str:
    parts = tuple(relative_path.split("/"))
    if len(parts) > 1 and parts[0] == "src":
        parts = parts[1:]
    file_name = parts[-1]
    stem = PurePosixPath(file_name).stem
    directories = parts[:-1]
    module_parts = directories if stem == "__init__" else (*directories, stem)
    if not module_parts:
        original_parts = tuple(relative_path.split("/"))
        module_parts = (original_parts[0],) if len(original_parts) > 1 else (stem,)
    return ".".join(module_parts)


def _python_package_parts(relative_path: str) -> tuple[str, ...]:
    parts = tuple(relative_path.split("/"))
    if len(parts) > 1 and parts[0] == "src":
        parts = parts[1:]
    return parts[:-1]


def _typescript_relative_target(
    importer_path: str,
    specifier: str,
    known_paths: set[str],
) -> str | None:
    segments = list(importer_path.split("/")[:-1])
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
    for emitted, source in _TS_EMITTED_TO_SOURCE_EXTENSION.items():
        if lowered.endswith(emitted):
            stem = base[: -len(emitted)]
            candidates = [stem + source, stem + ".d" + source]
            candidates.extend(stem + ext for ext in _TS_SOURCE_EXTENSIONS)
            for candidate in candidates:
                if candidate in known_paths:
                    return candidate
            return None
    if base in known_paths:
        return base
    if any(lowered.endswith(ext) for ext in _TS_SOURCE_EXTENSIONS):
        return None
    for ext in _TS_SOURCE_EXTENSIONS:
        candidate = base + ext
        if candidate in known_paths:
            return candidate
    for ext in _TS_SOURCE_EXTENSIONS:
        candidate = f"{base}/index{ext}"
        if candidate in known_paths:
            return candidate
    return None


def _python_absolute_module(relative_path: str, level: int, module: str) -> str:
    module_parts = [part for part in module.split(".") if part]
    if level <= 0:
        return ".".join(module_parts)
    package = list(_python_package_parts(relative_path))
    drop = level - 1
    if drop > len(package):
        return ""
    base = package[: len(package) - drop] if drop else package
    return ".".join([*base, *module_parts])


def _python_import_bindings(extraction: ExtractionResult) -> dict[str, set[str]]:
    bindings: dict[str, set[str]] = {}
    for reference in extraction.references:
        if reference.kind is not ReferenceKind.IMPORTS:
            continue
        extra = reference.extra
        module = extra.get("module", "")
        try:
            level = max(int(extra.get("level", "0") or 0), 0)
        except ValueError:
            level = 0
        imported = extra.get("imported")
        alias = extra.get("alias")
        absolute = _python_absolute_module(extraction.relative_path, level, module)
        if imported and imported != "*":
            local = alias or imported
            base = f"{absolute}.{imported}" if absolute else imported
            if local and base:
                bindings.setdefault(local, set()).add(base)
        elif module:
            local = alias or module.split(".", 1)[0]
            if local and absolute:
                bindings.setdefault(local, set()).add(absolute)
    return bindings


@dataclass(frozen=True, slots=True)
class _PythonClosureBinding:
    """One Python import binding as the resolver registers it, for closure tracing."""

    relative_path: str
    absolute_module: str
    module: str
    imported: str | None
    alias: str | None

    @property
    def local_name(self) -> str:
        if self.imported is not None:
            return self.alias or self.imported
        if self.alias:
            return self.alias
        return self.module.split(".", 1)[0]


def _python_closure_bindings(extraction: ExtractionResult) -> tuple[_PythonClosureBinding, ...]:
    bindings: list[_PythonClosureBinding] = []
    for reference in extraction.references:
        if reference.kind is not ReferenceKind.IMPORTS:
            continue
        extra = reference.extra
        imported = extra.get("imported")
        if imported == "*":
            # The Python resolver ignores star-import bindings, so the full and
            # scoped paths both leave names reached through them unresolved.
            continue
        try:
            level = max(int(extra.get("level", "0") or 0), 0)
        except ValueError:
            level = 0
        module = extra.get("module", "")
        bindings.append(
            _PythonClosureBinding(
                relative_path=extraction.relative_path,
                absolute_module=_python_absolute_module(extraction.relative_path, level, module),
                module=module,
                imported=imported,
                alias=extra.get("alias"),
            )
        )
    return tuple(bindings)


def _extraction_dependency_paths(
    path: str,
    extraction: ExtractionResult,
    python_modules: Mapping[str, set[str]],
    known_paths: set[str],
) -> set[str]:
    """Return the depth-1 project files this extraction's resolver run can consult.

    Python: direct `import` / `from ... import` module targets (resolved from
    root and `src/` layouts, relative levels and aliases), `qualified.imported`
    submodules, and dotted attribute module prefixes rooted at an imported
    binding or target. TypeScript/JavaScript: relative import specifiers and
    relative export-from targets, including emitted-extension mapping
    (`.js` -> `.ts`) and directory indexes. Transitive re-export and base-class
    expansion happens separately in the bounded sync closure; plain imports of
    a dependency module are never followed transitively. Non-relative package
    specifiers, tsconfig paths and Python stdlib/builtins never map to project
    files and stay unresolved in both modes.
    """
    required: set[str] = set()
    if extraction.language is Language.PYTHON:
        qnames: set[str] = set()
        bindings = _python_import_bindings(extraction)
        for reference in extraction.references:
            if reference.kind is ReferenceKind.IMPORTS:
                extra = reference.extra
                module = extra.get("module", "")
                try:
                    level = max(int(extra.get("level", "0") or 0), 0)
                except ValueError:
                    level = 0
                absolute = _python_absolute_module(path, level, module)
                if absolute:
                    qnames.add(absolute)
                    imported = extra.get("imported")
                    if imported and imported != "*":
                        qnames.add(f"{absolute}.{imported}")
                continue
            if reference.kind is ReferenceKind.EXPORTS:
                continue
            target = reference.target
            if "." in target:
                root, rest = target.split(".", 1)
                bases = bindings.get(root)
                if bases:
                    rest_parts = [part for part in rest.split(".") if part]
                    for base in bases:
                        qnames.add(base)
                        prefix = base
                        for part in rest_parts:
                            prefix = f"{prefix}.{part}"
                            qnames.add(prefix)
                else:
                    target_parts = [part for part in target.split(".") if part]
                    for size in range(1, len(target_parts) + 1):
                        qnames.add(".".join(target_parts[:size]))
        for qname in qnames:
            required.update(python_modules.get(qname, ()))
    else:
        for reference in extraction.references:
            if reference.kind in (
                ReferenceKind.IMPORTS,
                ReferenceKind.EXPORTS,
            ) and reference.target.startswith("."):
                target_path = _typescript_relative_target(path, reference.target, known_paths)
                if target_path is not None:
                    required.add(target_path)
    return required & known_paths


def _symbol_tokens(symbols: Iterable[IndexedSymbol | ExtractedSymbol]) -> frozenset[str]:
    tokens: set[str] = set()
    for symbol in symbols:
        tokens.update(_name_tokens(symbol.name))
        tokens.update(_name_tokens(symbol.qualified_name))
    return frozenset(tokens)


def _exported_extraction_symbols(extraction: ExtractionResult) -> list[ExtractedSymbol]:
    module_keys = {
        symbol.local_key for symbol in extraction.symbols if symbol.kind is SymbolKind.MODULE
    }
    if extraction.language is Language.PYTHON:
        return [
            symbol
            for symbol in extraction.symbols
            if symbol.kind is SymbolKind.MODULE
            or symbol.parent_key is None
            or symbol.parent_key in module_keys
        ]
    return [
        symbol
        for symbol in extraction.symbols
        if symbol.kind is SymbolKind.MODULE or symbol.exported
    ]


def _old_exported_symbols(
    path: str,
    symbols: Iterable[IndexedSymbol],
    old_symbol_by_id: dict[str, IndexedSymbol],
    old_language_by_path: dict[str, Language],
) -> list[IndexedSymbol]:
    language = old_language_by_path.get(path, Language.PYTHON)
    selected: list[IndexedSymbol] = []
    for symbol in symbols:
        if symbol.kind is SymbolKind.MODULE:
            selected.append(symbol)
            continue
        if language is Language.PYTHON:
            parent = (
                old_symbol_by_id.get(symbol.parent_symbol_id)
                if symbol.parent_symbol_id is not None
                else None
            )
            if parent is None or parent.kind is SymbolKind.MODULE:
                selected.append(symbol)
            continue
        if symbol.exported:
            selected.append(symbol)
    return selected


def _module_specifier_tokens(value: str) -> frozenset[str]:
    tokens = set(_name_tokens(value))
    raw = value.strip()
    if raw and not raw.startswith("."):
        first_dot = raw.split(".", 1)[0]
        if first_dot:
            tokens.add(first_dot)
        slash_parts = [part for part in raw.replace("\\", "/").split("/") if part]
        if slash_parts:
            tokens.add(slash_parts[0])
    return frozenset(tokens)


def _retryable_reference_affected(
    reference: RetryableUnresolvedReference,
    changed_tokens: frozenset[str],
    new_module_tokens: frozenset[str],
    old_symbol_by_id: dict[str, IndexedSymbol],
) -> bool:
    if reference.reason is UnresolvedReason.EXTERNAL_DEPENDENCY:
        if reference.reference_kind is not ReferenceKind.IMPORTS or not new_module_tokens:
            return False
        return bool(_module_specifier_tokens(reference.name) & new_module_tokens)
    if reference.reason is UnresolvedReason.TSCONFIG_PATH:
        if reference.reference_kind is not ReferenceKind.IMPORTS:
            return False
        return bool(_module_specifier_tokens(reference.name) & (changed_tokens | new_module_tokens))
    if reference.reason not in _RETRYABLE_REASONS:
        return False
    tokens = set(_name_tokens(reference.name))
    for candidate in reference.candidates:
        tokens.update(_name_tokens(candidate))
        indexed = old_symbol_by_id.get(candidate)
        if indexed is not None:
            tokens.update(_name_tokens(indexed.name))
            tokens.update(_name_tokens(indexed.qualified_name))
    if tokens & changed_tokens:
        return True
    return reference.confidence is ResolutionConfidence.AMBIGUOUS and any(
        _name_tokens(candidate) & changed_tokens for candidate in reference.candidates
    )


class IndexRunKind(StrEnum):
    """Run kind persisted in `code_index_runs`."""

    INDEX = "index"
    SYNC = "sync"


class IndexRunStatus(StrEnum):
    """Terminal status reported for one run (FAILED/PARTIAL/SUCCEEDED)."""

    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    PARTIAL = "PARTIAL"
    FAILED = "FAILED"


class IndexRunBusyError(RuntimeError):
    """Raised when another non-stale RUNNING run exists for the project."""

    def __init__(self, project_id: str, active_run_id: str) -> None:
        self.project_id = project_id
        self.active_run_id = active_run_id
        super().__init__(
            f"code index run already active for project {project_id!r}: {active_run_id}"
        )


class IndexRootDiscoveryError(RuntimeError):
    """Raised when discovery of the authorized project root itself fails."""

    def __init__(self, message: str, *, run_id: str) -> None:
        self.run_id = run_id
        super().__init__(message)


@dataclass(frozen=True, slots=True)
class IndexRunResult:
    """Result of one `index` or `sync` run."""

    run_id: str
    tenant_id: str
    project_id: str
    kind: IndexRunKind
    status: IndexRunStatus
    started_at: str
    finished_at: str
    duration_seconds: float
    counts: RunCounts
    error_summary: str | None = None
    skipped_entries: tuple[SkippedEntry, ...] = ()
    error_files: tuple[tuple[str, str], ...] = ()

    @property
    def duration_ms(self) -> float:
        return self.duration_seconds * 1000.0


@dataclass(frozen=True, slots=True)
class _Classification:
    created: tuple[str, ...]
    modified: tuple[str, ...]
    unchanged: tuple[str, ...]
    deleted: tuple[str, ...]
    moved: tuple[tuple[str, str], ...]
    pending_resolution: tuple[str, ...] = ()

    @property
    def moved_old(self) -> tuple[str, ...]:
        return tuple(old for old, _ in self.moved)

    @property
    def moved_new(self) -> tuple[str, ...]:
        return tuple(new for _, new in self.moved)

    @property
    def changed(self) -> tuple[str, ...]:
        return tuple(sorted((*self.created, *self.modified, *self.moved_new)))

    @property
    def deleted_all(self) -> tuple[str, ...]:
        return tuple(sorted((*self.deleted, *self.moved_old)))

    @property
    def has_changes(self) -> bool:
        return bool(self.created or self.modified or self.deleted or self.moved)

    @property
    def has_work(self) -> bool:
        return self.has_changes or bool(self.pending_resolution)


@dataclass(frozen=True, slots=True)
class _ReadOutcome:
    source: bytes | None
    skip_reason: SkipReason | None = None
    error: str | None = None


class _ClosureFallback(Exception):
    """Raised when the bounded sync closure must fall back to a full project index."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


class _SyncClosureBuilder:
    """Grow the scoped sync context along only resolver-required cross-file facts.

    Depth-1 direct import targets are included with their symbols/exports.
    Transitive expansion follows only Python re-export bindings requested by a
    consumer (name-preserving alias chains), TypeScript `export * from` /
    `export { x } from` chains, and base-class `EXTENDS` chains (whose imports
    of their own bases are followed). Python `from M import *` bindings are
    skipped because the Python resolver does not resolve names through star
    imports; both modes leave those names unresolved. Plain imports of a
    dependency module are never followed. Cycles stop at the attempted/requested
    sets, and exceeding `_SYNC_CLOSURE_MAX_DEPTH` or the 25% size threshold
    raises `_ClosureFallback` so the caller can build the full project index
    instead.
    """

    def __init__(
        self,
        service: CodeIndexerService,
        project: RegisteredProject,
        discovered: dict[str, DiscoveredFile],
        skipped_paths: set[str],
        context: dict[str, ExtractionResult],
    ) -> None:
        self._service = service
        self._project = project
        self._discovered = discovered
        self._known_paths = set(discovered) - set(skipped_paths)
        self._context = dict(context)
        self._python_modules: dict[str, set[str]] = {}
        for path in self._known_paths:
            if discovered[path].language is Language.PYTHON:
                self._python_modules.setdefault(_python_module_name(path), set()).add(path)
        self._scoped_paths = set(self._context) & self._known_paths
        self._target_paths = set(self._context) & self._known_paths
        self._attempted = set(self._context) | set(skipped_paths)
        self._queue: deque[tuple[str, int]] = deque(
            (path, 0) for path in sorted(self._target_paths)
        )
        self._python_requests: set[tuple[str, str]] = set()

    def run(self) -> tuple[dict[str, ExtractionResult], list[str] | None]:
        try:
            self._check_size()
            while self._queue:
                path, depth = self._queue.popleft()
                extraction = self._context.get(path)
                if extraction is None:
                    continue
                is_target = path in self._target_paths
                if extraction.language is Language.PYTHON:
                    if is_target:
                        self._process_python_direct(path, extraction, depth)
                    self._process_python_bases(path, extraction, depth)
                else:
                    if is_target:
                        self._process_ts_imports(path, extraction, depth)
                    self._process_ts_exports(path, extraction, depth)
                    self._process_ts_bases(path, extraction, depth, include_implements=is_target)
            return self._context, sorted(self._scoped_paths)
        except _ClosureFallback as exc:
            logger.info(
                "code_sync_closure_fallback",
                reason=exc.reason,
                scoped=len(self._scoped_paths),
                discovered=len(self._discovered),
            )
            return self._fallback_context(), None

    def _check_size(self) -> None:
        if len(self._scoped_paths) * _SYNC_CLOSURE_MAX_FRACTION_DENOMINATOR > len(self._discovered):
            raise _ClosureFallback("size_threshold")

    def _add_file(self, path: str, depth: int) -> bool:
        if path in self._context:
            return True
        if path in self._attempted or path not in self._known_paths:
            return False
        if depth > _SYNC_CLOSURE_MAX_DEPTH:
            raise _ClosureFallback("max_depth")
        self._attempted.add(path)
        discovered_file = self._discovered.get(path)
        if discovered_file is None:
            return False
        outcome = self._service._read_source(self._project, path)
        if outcome.source is None:
            return False
        self._context[path] = self._service._extract(path, discovered_file.language, outcome.source)
        self._scoped_paths.add(path)
        self._queue.append((path, depth))
        self._check_size()
        return True

    def _ensure_module(self, module_qname: str, depth: int) -> list[tuple[str, ExtractionResult]]:
        if not module_qname:
            return []
        result: list[tuple[str, ExtractionResult]] = []
        for path in sorted(self._python_modules.get(module_qname, ())):
            self._add_file(path, depth)
            extraction = self._context.get(path)
            if extraction is not None:
                result.append((path, extraction))
        return result

    @staticmethod
    def _python_defines(extraction: ExtractionResult, name: str) -> bool:
        module_key = next(
            (item.local_key for item in extraction.symbols if item.kind is SymbolKind.MODULE),
            None,
        )
        return any(
            item.name == name and item.parent_key == module_key for item in extraction.symbols
        )

    def _python_request_name(self, module_qname: str, name: str, depth: int) -> None:
        if not module_qname or not name:
            return
        key = (module_qname, name)
        if key in self._python_requests:
            return
        self._python_requests.add(key)
        if depth > _SYNC_CLOSURE_MAX_DEPTH:
            raise _ClosureFallback("max_depth")
        for _path, extraction in self._ensure_module(module_qname, depth):
            if self._python_defines(extraction, name):
                continue
            submodule = f"{module_qname}.{name}"
            if self._python_modules.get(submodule):
                self._ensure_module(submodule, depth + 1)
                continue
            for binding in _python_closure_bindings(extraction):
                if binding.local_name != name:
                    continue
                if binding.imported is None:
                    self._ensure_module(binding.absolute_module, depth + 1)
                else:
                    self._python_request_name(binding.absolute_module, binding.imported, depth + 1)

    def _process_python_direct(self, path: str, extraction: ExtractionResult, depth: int) -> None:
        for dependency in sorted(
            _extraction_dependency_paths(path, extraction, self._python_modules, self._known_paths)
        ):
            self._add_file(dependency, depth + 1)
        for binding in _python_closure_bindings(extraction):
            if binding.imported is not None:
                self._python_request_name(binding.absolute_module, binding.imported, depth + 1)

    def _process_python_bases(self, _path: str, extraction: ExtractionResult, depth: int) -> None:
        for reference in extraction.references:
            if reference.kind is not ReferenceKind.EXTENDS:
                continue
            target = reference.target
            root = target.split(".", 1)[0]
            if not root:
                continue
            rest = target.split(".")[1:] if "." in target else []
            for binding in _python_closure_bindings(extraction):
                if binding.local_name != root:
                    continue
                if binding.imported is None:
                    module_qname = binding.absolute_module
                    self._ensure_module(module_qname, depth + 1)
                    prefix = module_qname
                    for part in rest:
                        if not prefix:
                            break
                        prefix = f"{prefix}.{part}"
                        self._ensure_module(prefix, depth + 1)
                else:
                    self._python_request_name(binding.absolute_module, binding.imported, depth + 1)
                    base_qname = (
                        f"{binding.absolute_module}.{binding.imported}"
                        if binding.absolute_module
                        else binding.imported
                    )
                    prefix = base_qname
                    for part in rest:
                        prefix = f"{prefix}.{part}"
                        self._ensure_module(prefix, depth + 1)

    def _process_ts_imports(self, path: str, extraction: ExtractionResult, depth: int) -> None:
        for reference in extraction.references:
            if reference.kind is not ReferenceKind.IMPORTS:
                continue
            if not reference.target.startswith("."):
                continue
            target = _typescript_relative_target(path, reference.target, self._known_paths)
            if target is not None:
                self._add_file(target, depth + 1)

    def _process_ts_exports(self, path: str, extraction: ExtractionResult, depth: int) -> None:
        for reference in extraction.references:
            if reference.kind is not ReferenceKind.EXPORTS:
                continue
            if reference.extra.get("export_form", "") not in ("star", "named_from"):
                continue
            if not reference.target.startswith("."):
                continue
            target = _typescript_relative_target(path, reference.target, self._known_paths)
            if target is not None:
                self._add_file(target, depth + 1)

    def _process_ts_bases(
        self,
        path: str,
        extraction: ExtractionResult,
        depth: int,
        *,
        include_implements: bool,
    ) -> None:
        roots: set[str] = set()
        for reference in extraction.references:
            if reference.kind is ReferenceKind.EXTENDS or (
                include_implements and reference.kind is ReferenceKind.IMPLEMENTS
            ):
                root = reference.target.split(".", 1)[0]
                if root:
                    roots.add(root)
        if not roots:
            return
        for reference in extraction.references:
            if reference.kind is not ReferenceKind.IMPORTS:
                continue
            if not reference.target.startswith("."):
                continue
            raw_bindings = reference.extra.get("bindings", "")
            if not raw_bindings:
                continue
            try:
                bindings = json.loads(raw_bindings)
            except (TypeError, ValueError):
                continue
            if not isinstance(bindings, list):
                continue
            for item in bindings:
                if (
                    not isinstance(item, list)
                    or len(item) != 3
                    or not all(isinstance(part, str) and part for part in item)
                ):
                    continue
                _imported, local, _kind = item
                if local not in roots:
                    continue
                target = _typescript_relative_target(path, reference.target, self._known_paths)
                if target is not None:
                    self._add_file(target, depth + 1)

    def _fallback_context(self) -> dict[str, ExtractionResult]:
        context = dict(self._context)
        for path in sorted(self._discovered):
            if path in context or path in self._attempted:
                continue
            discovered_file = self._discovered[path]
            outcome = self._service._read_source(self._project, path)
            if outcome.source is None:
                continue
            context[path] = self._service._extract(path, discovered_file.language, outcome.source)
        return context


@dataclass
class _Counters:
    discovered: int = 0
    created: int = 0
    modified: int = 0
    unchanged: int = 0
    deleted: int = 0
    moved: int = 0
    skipped: int = 0
    errors: int = 0
    symbols: int = 0
    edges: int = 0
    unresolved: int = 0
    duplicates_dropped: int = 0
    unsupported_constructs: int = 0
    mid_run_skips: int = 0

    def freeze(self) -> RunCounts:
        return RunCounts(
            discovered=self.discovered,
            created=self.created,
            modified=self.modified,
            unchanged=self.unchanged,
            deleted=self.deleted,
            moved=self.moved,
            skipped=self.skipped,
            errors=self.errors,
            symbols=self.symbols,
            edges=self.edges,
            unresolved=self.unresolved,
            duplicates_dropped=self.duplicates_dropped,
            unsupported_constructs=self.unsupported_constructs,
        )


def _iso(value: datetime) -> str:
    return value.isoformat()


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _parse_timestamp(value: str) -> datetime:
    return _as_utc(datetime.fromisoformat(value))


def _error_text(extraction: ExtractionResult) -> str | None:
    if not extraction.errors:
        return None
    return "; ".join(error.message for error in extraction.errors)


def _file_status(extraction: ExtractionResult) -> tuple[str, str | None]:
    if extraction.errors:
        status = "PARTIAL" if extraction.symbols else "PARSE_ERROR"
        return status, _error_text(extraction) or "extraction error"
    return "INDEXED", None


def _classify(
    discovered: dict[str, DiscoveredFile],
    stored: dict[str, StoredFile],
    extractor_versions: Mapping[Language, str] | None = None,
) -> _Classification:
    created_candidates = sorted(set(discovered) - set(stored))
    deleted_candidates = sorted(set(stored) - set(discovered))
    deleted_by_key: dict[tuple[str, str], list[str]] = {}
    for path in deleted_candidates:
        item = stored[path]
        deleted_by_key.setdefault((item.sha256, item.language.value), []).append(path)
    moved: list[tuple[str, str]] = []
    moved_new: set[str] = set()
    moved_old: set[str] = set()
    for new_path in created_candidates:
        file = discovered[new_path]
        bucket = deleted_by_key.get((file.sha256, file.language.value))
        if bucket:
            old_path = bucket.pop(0)
            moved.append((old_path, new_path))
            moved_old.add(old_path)
            moved_new.add(new_path)
    created = tuple(path for path in created_candidates if path not in moved_new)
    deleted = tuple(path for path in deleted_candidates if path not in moved_old)
    versions = extractor_versions or {}
    # A file whose stored extractor version differs from the current one is
    # re-extracted even when its content hash is unchanged (W9, B4).
    modified = tuple(
        sorted(
            path
            for path, file in discovered.items()
            if path in stored
            and (
                stored[path].sha256 != file.sha256
                or stored[path].status.startswith("SKIPPED_")
                or stored[path].extractor_version != versions.get(file.language, "")
            )
        )
    )
    modified_set = set(modified)
    unchanged = tuple(
        sorted(
            path
            for path, file in discovered.items()
            if path in stored and path not in modified_set and stored[path].sha256 == file.sha256
        )
    )
    pending_resolution = tuple(
        sorted(
            path
            for path in discovered
            if path in stored and path not in modified_set and stored[path].resolution_pending
        )
    )
    return _Classification(
        created=created,
        modified=modified,
        unchanged=unchanged,
        deleted=deleted,
        moved=tuple(moved),
        pending_resolution=pending_resolution,
    )


class CodeIndexerService:
    """Pure index/sync orchestration over discovery, extraction, persistence and clock ports."""

    def __init__(
        self,
        *,
        discovery: CodeDiscovery,
        extractors: ExtractorRegistry,
        resolvers: ResolverRegistry,
        unit_of_work: CodeUnitOfWork,
        file_system: RepositoryFileSystem,
        clock: Clock,
        stale_run_timeout: timedelta = timedelta(minutes=30),
        rationale_sink: RationaleProposalSink | None = None,
    ) -> None:
        if stale_run_timeout <= timedelta(0):
            raise ValueError("stale_run_timeout must be positive")
        self._discovery = discovery
        self._extractors = extractors
        self._resolvers = resolvers
        self._unit_of_work = unit_of_work
        self._file_system = file_system
        self._clock = clock
        self._stale_run_timeout = stale_run_timeout
        self._rationale_sink = rationale_sink

    def index(self, project: RegisteredProject) -> IndexRunResult:
        """Full rebuild: process every discovered file and remove missing files."""
        return self._execute(project, IndexRunKind.INDEX)

    def sync(self, project: RegisteredProject) -> IndexRunResult:
        """Incremental sync driven by content hashes and retryable references."""
        return self._execute(project, IndexRunKind.SYNC)

    # -- run lifecycle -------------------------------------------------------

    def _begin_run(self, project: RegisteredProject, kind: IndexRunKind) -> tuple[str, datetime]:
        started = self._clock.now()
        started_at = _iso(started)
        run_id = uuid.uuid4().hex
        now_utc = _as_utc(started)
        with self._unit_of_work.transaction() as repos:
            repos.projects.ensure(project, now=started_at)
            running = repos.runs.list_running(project.tenant_id, project.project_id)
            active: list[str] = []
            for run in running:
                age = now_utc - _parse_timestamp(run.started_at)
                if age > self._stale_run_timeout:
                    repos.runs.finish_run(
                        run_id=run.id,
                        tenant_id=project.tenant_id,
                        project_id=project.project_id,
                        status=IndexRunStatus.FAILED.value,
                        finished_at=started_at,
                        counts=run.counts,
                        error_summary="stale RUNNING run marked FAILED",
                    )
                else:
                    active.append(run.id)
            if active:
                raise IndexRunBusyError(project.project_id, active[0])
            repos.runs.start_run(
                run_id=run_id,
                tenant_id=project.tenant_id,
                project_id=project.project_id,
                kind=kind.value,
                started_at=started_at,
            )
        invalidate_freshness_cache(project.tenant_id, project.project_id)
        return run_id, started

    def _execute(self, project: RegisteredProject, kind: IndexRunKind) -> IndexRunResult:
        run_id, started = self._begin_run(project, kind)
        try:
            discovery = self._discover_or_fail(project, run_id, started)
            return self._run(project, kind, run_id, started, discovery)
        except (IndexRootDiscoveryError, ProjectTooLargeError):
            raise
        except BaseException as exc:
            self._mark_run_failed_best_effort(project, run_id, exc)
            raise

    def _mark_run_failed_best_effort(
        self, project: RegisteredProject, run_id: str, exc: BaseException
    ) -> None:
        finished = self._clock.now()
        summary = f"index run failed: {type(exc).__name__}: {exc}"
        try:
            with self._unit_of_work.transaction() as repos:
                repos.runs.finish_run(
                    run_id=run_id,
                    tenant_id=project.tenant_id,
                    project_id=project.project_id,
                    status=IndexRunStatus.FAILED.value,
                    finished_at=_iso(finished),
                    counts=RunCounts(),
                    error_summary=summary,
                )
        except BaseException as finish_exc:
            logger.warning(
                "code_index_run_mark_failed_error",
                tenant_id=project.tenant_id,
                project_id=project.project_id,
                run_id=run_id,
                error_type=type(finish_exc).__name__,
                error=str(finish_exc),
            )

    def _discover_or_fail(
        self, project: RegisteredProject, run_id: str, started: datetime
    ) -> DiscoveryResult:
        try:
            return self._discovery.discover(project)
        except Exception as exc:
            finished = self._clock.now()
            summary = (
                str(exc)
                if isinstance(exc, ProjectTooLargeError)
                else f"discovery failed for root {project.canonical_root!r}: {exc}"
            )
            with self._unit_of_work.transaction() as repos:
                repos.runs.finish_run(
                    run_id=run_id,
                    tenant_id=project.tenant_id,
                    project_id=project.project_id,
                    status=IndexRunStatus.FAILED.value,
                    finished_at=_iso(finished),
                    counts=RunCounts(),
                    error_summary=summary,
                )
            if isinstance(exc, OSError):
                raise IndexRootDiscoveryError(summary, run_id=run_id) from exc
            raise

    # -- run body ------------------------------------------------------------

    def _run(
        self,
        project: RegisteredProject,
        kind: IndexRunKind,
        run_id: str,
        started: datetime,
        discovery: DiscoveryResult,
    ) -> IndexRunResult:
        tenant_id = project.tenant_id
        project_id = project.project_id
        discovered = {item.relative_path: item for item in discovery.files}
        skipped_entries = list(discovery.skipped)
        error_files: list[tuple[str, str]] = []
        counters = _Counters(discovered=len(discovered), skipped=len(skipped_entries))

        with self._unit_of_work.read() as repos:
            stored = {
                item.relative_path: item for item in repos.files.list_files(tenant_id, project_id)
            }
        extractor_versions = {
            language: self._extractor_version(language)
            for language in {file.language for file in discovered.values()}
        }
        classification = _classify(discovered, stored, extractor_versions)
        counters.created = len(classification.created)
        counters.modified = len(classification.modified)
        counters.unchanged = len(classification.unchanged)
        counters.deleted = len(classification.deleted)
        counters.moved = len(classification.moved)

        old_symbols_by_path: dict[str, list[IndexedSymbol]] = {}
        old_symbol_by_id: dict[str, IndexedSymbol] = {}
        old_language_by_path: dict[str, Language] = {}
        edge_owners: tuple[str, ...] = ()
        if kind is IndexRunKind.SYNC and classification.has_changes:
            targets = sorted({*classification.changed, *classification.deleted_all})
            with self._unit_of_work.read() as repos:
                initial_retryable = repos.unresolved.retryable_unresolved_refs(
                    tenant_id, project_id
                )
                candidate_ids = sorted(
                    {
                        candidate
                        for reference in initial_retryable
                        for candidate in reference.candidates
                        if candidate
                    }
                )
                old_project_index = repos.project_index.build_scoped(
                    tenant_id,
                    project_id,
                    paths=targets,
                    symbol_ids=candidate_ids,
                    include_known_paths=False,
                )
                edge_owners = repos.edges.source_files_with_edges_into(
                    tenant_id, project_id, targets
                )
            for indexed_file in old_project_index.files:
                old_language_by_path[indexed_file.relative_path] = indexed_file.language
            for indexed_symbol in old_project_index.symbols:
                old_symbols_by_path.setdefault(indexed_symbol.relative_path, []).append(
                    indexed_symbol
                )
                old_symbol_by_id[indexed_symbol.symbol_id] = indexed_symbol
            del old_project_index

        for old_path in classification.deleted_all:
            with self._unit_of_work.transaction() as repos:
                repos.files.delete_file(tenant_id, project_id, old_path)

        process_paths = (
            sorted(discovered) if kind is IndexRunKind.INDEX else list(classification.changed)
        )
        extractions: dict[str, ExtractionResult] = {}
        skipped_paths: set[str] = set()
        for path in sorted(process_paths):
            file = discovered[path]
            existing = stored.get(path)
            outcome = self._read_source(project, path)
            if outcome.source is None:
                self._record_skip(
                    project,
                    file,
                    outcome,
                    counters,
                    skipped_entries,
                    skipped_paths,
                )
                if path in classification.created:
                    counters.created -= 1
                elif path in classification.modified:
                    counters.modified -= 1
                elif path in classification.moved_new:
                    counters.moved -= 1
                continue
            extraction = self._extract(path, file.language, outcome.source)
            self._store_extracted_file(
                project,
                file,
                outcome.source,
                extraction,
                existing,
                counters,
                error_files,
            )
            if self._rationale_sink is not None and extraction.comments:
                try:
                    self._rationale_sink.record_comments(
                        tenant_id=tenant_id,
                        project_id=project_id,
                        relative_path=path,
                        file_sha256=file.sha256,
                        comments=extraction.comments,
                    )
                except Exception as exc:
                    logger.warning(
                        "code_rationale_proposals_failed",
                        tenant_id=tenant_id,
                        project_id=project_id,
                        path=path,
                        error_type=type(exc).__name__,
                    )
            extractions[path] = extraction

        if kind is IndexRunKind.SYNC and not classification.has_work:
            return self._finish(
                project,
                kind,
                run_id,
                started,
                counters,
                error_files,
                skipped_entries,
            )

        affected_unchanged: set[str] = set()
        if kind is IndexRunKind.SYNC and classification.has_work:
            changed_set = set(classification.changed)
            deleted_set = set(classification.deleted_all)
            matched_owners: set[str] = set()
            if classification.has_changes:
                changed_tokens: set[str] = set()
                new_module_tokens: set[str] = set()
                for path in classification.deleted_all:
                    changed_tokens.update(_path_tokens(path))
                    old_symbols = old_symbols_by_path.get(path, [])
                    changed_tokens.update(symbol.qualified_name for symbol in old_symbols)
                    changed_tokens.update(_symbol_tokens(old_symbols))
                    changed_tokens.update(
                        _symbol_tokens(
                            _old_exported_symbols(
                                path,
                                old_symbols,
                                old_symbol_by_id,
                                old_language_by_path,
                            )
                        )
                    )
                for path in (*classification.created, *classification.moved_new):
                    changed_tokens.update(_path_tokens(path))
                    new_module_tokens.update(_path_tokens(path))
                    changed_extraction = extractions.get(path)
                    symbols = changed_extraction.symbols if changed_extraction is not None else ()
                    changed_tokens.update(symbol.qualified_name for symbol in symbols)
                    changed_tokens.update(_symbol_tokens(symbols))
                    if changed_extraction is not None:
                        changed_tokens.update(
                            _symbol_tokens(_exported_extraction_symbols(changed_extraction))
                        )
                    for extracted_symbol in symbols:
                        if extracted_symbol.kind is SymbolKind.MODULE:
                            new_module_tokens.update(_name_tokens(extracted_symbol.name))
                            new_module_tokens.update(_name_tokens(extracted_symbol.qualified_name))
                for path in classification.modified:
                    old_symbols = old_symbols_by_path.get(path, [])
                    modified_extraction = extractions.get(path)
                    new_symbols = (
                        modified_extraction.symbols if modified_extraction is not None else ()
                    )
                    old_by_identity = {
                        (item.kind, item.name, item.qualified_name, item.exported): item
                        for item in old_symbols
                    }
                    new_by_identity = {
                        (item.kind, item.name, item.qualified_name, item.exported): item
                        for item in new_symbols
                    }
                    if old_by_identity.keys() != new_by_identity.keys():
                        removed = [
                            old_by_identity[identity]
                            for identity in old_by_identity.keys() - new_by_identity.keys()
                        ]
                        added = [
                            new_by_identity[identity]
                            for identity in new_by_identity.keys() - old_by_identity.keys()
                        ]
                        changed_tokens.update(item.qualified_name for item in removed)
                        changed_tokens.update(item.qualified_name for item in added)
                        changed_tokens.update(_symbol_tokens(removed))
                        changed_tokens.update(_symbol_tokens(added))
                with self._unit_of_work.read() as repos:
                    retryable = repos.unresolved.retryable_unresolved_refs(tenant_id, project_id)
                changed_token_set = frozenset(changed_tokens)
                new_module_token_set = frozenset(new_module_tokens)
                matched_owners = {
                    reference.source_file_path
                    for reference in retryable
                    if _retryable_reference_affected(
                        reference,
                        changed_token_set,
                        new_module_token_set,
                        old_symbol_by_id,
                    )
                }
            affected_unchanged = (
                (set(edge_owners) | matched_owners) - changed_set - deleted_set
            ) & set(discovered)
            affected_unchanged |= set(classification.pending_resolution)

        resolution_targets = (
            set(discovered)
            if kind is IndexRunKind.INDEX
            else (
                set(classification.changed)
                | set(classification.pending_resolution)
                | affected_unchanged
            )
        )
        resolution_targets -= skipped_paths
        resolution_targets &= set(discovered)
        context = self._build_resolution_context(
            project,
            discovered,
            extractions,
            counters,
            skipped_entries,
            skipped_paths,
            include_paths=None if kind is IndexRunKind.INDEX else resolution_targets,
        )
        resolution_targets &= set(context)
        if kind is IndexRunKind.SYNC:
            context, scoped_paths = self._expand_sync_closure(
                project, context, discovered, skipped_paths
            )
        else:
            scoped_paths = None
        old_symbols_by_path.clear()
        old_symbol_by_id.clear()
        old_language_by_path.clear()
        self._resolve_and_store(
            project,
            context,
            sorted(resolution_targets),
            already_stored=set(extractions),
            counters=counters,
            scoped_paths=scoped_paths,
        )
        return self._finish(
            project,
            kind,
            run_id,
            started,
            counters,
            error_files,
            skipped_entries,
        )

    # -- file helpers --------------------------------------------------------

    def _read_source(self, project: RegisteredProject, relative_path: str) -> _ReadOutcome:
        try:
            resolved = resolve_source_path(project, relative_path, self._file_system)
        except ReadPathRejected as exc:
            return _ReadOutcome(None, exc.reason, str(exc))
        except ValueError as exc:
            return _ReadOutcome(None, SkipReason.UNREADABLE, str(exc) or "invalid path")
        except OSError as exc:
            reason = (
                SkipReason.VANISHED if isinstance(exc, FileNotFoundError) else SkipReason.UNREADABLE
            )
            return _ReadOutcome(None, reason, str(exc) or type(exc).__name__)
        chunks: list[bytes] = []
        try:
            for chunk in read_source_chunks(
                self._file_system, project.canonical_root, relative_path, resolved
            ):
                chunks.append(chunk)
        except FileNotFoundError as exc:
            return _ReadOutcome(None, SkipReason.VANISHED, str(exc) or "file vanished")
        except OSError as exc:
            reason = (
                SkipReason.SYMLINK_NOT_FOLLOWED
                if exc.errno == errno.ELOOP
                else SkipReason.UNREADABLE
            )
            return _ReadOutcome(None, reason, str(exc) or type(exc).__name__)
        return _ReadOutcome(b"".join(chunks))

    def _extractor_version(self, language: Language) -> str:
        """Return the version key of the current extractor for a language.

        Fail-open: a registry that does not report a version (or raises) yields
        the empty key, which disables version-driven re-extraction instead of
        failing the run.
        """
        try:
            version = self._extractors.extractor_version_for(language)
        except Exception:
            return ""
        return version[:64] if isinstance(version, str) else ""

    def _extract(self, relative_path: str, language: Language, source: bytes) -> ExtractionResult:
        try:
            extractor = self._extractors.extractor_for(language)
            return extractor.extract(source, relative_path)
        except Exception as exc:
            message = f"extraction failed: {type(exc).__name__}: {exc}"
            return ExtractionResult(
                relative_path=relative_path,
                language=language,
                errors=(ExtractionError(message or "extraction failed"),),
            )

    def _record_skip(
        self,
        project: RegisteredProject,
        file: DiscoveredFile,
        outcome: _ReadOutcome,
        counters: _Counters,
        skipped_entries: list[SkippedEntry],
        skipped_paths: set[str],
    ) -> None:
        reason = outcome.skip_reason or SkipReason.UNREADABLE
        error = outcome.error or reason.value
        status = f"SKIPPED_{reason.value.upper()}"
        now = _iso(self._clock.now())
        with self._unit_of_work.transaction() as repos:
            repos.files.save_file(
                project.tenant_id,
                project.project_id,
                StoredFile(
                    relative_path=file.relative_path,
                    language=file.language,
                    size=file.size,
                    sha256=file.sha256,
                    status=status,
                    indexed_at=now,
                    error=error,
                    mtime_ns=file.mtime_ns,
                    resolution_pending=False,
                    extractor_version=self._extractor_version(file.language),
                ),
            )
            repos.symbols.replace_file_derived(
                tenant_id=project.tenant_id,
                project_id=project.project_id,
                relative_path=file.relative_path,
                symbols=(),
                edges=(),
                unresolved=(),
            )
        counters.skipped += 1
        counters.mid_run_skips += 1
        skipped_paths.add(file.relative_path)
        skipped_entries.append(SkippedEntry(file.relative_path, reason))

    def _store_extracted_file(
        self,
        project: RegisteredProject,
        file: DiscoveredFile,
        source: bytes,
        extraction: ExtractionResult,
        existing: StoredFile | None,
        counters: _Counters,
        error_files: list[tuple[str, str]],
    ) -> None:
        status, error = _file_status(extraction)
        digest = hashlib.sha256(source).hexdigest()
        extractor_version = self._extractor_version(file.language)
        now = _iso(self._clock.now())
        indexed_at = now
        if (
            existing is not None
            and existing.sha256 == digest
            and existing.status == status
            and existing.error == error
            and existing.language is file.language
            and existing.size == len(source)
            and existing.mtime_ns == file.mtime_ns
            and existing.extractor_version == extractor_version
        ):
            indexed_at = existing.indexed_at
        record = StoredFile(
            relative_path=file.relative_path,
            language=file.language,
            size=len(source),
            sha256=digest,
            status=status,
            indexed_at=indexed_at,
            error=error,
            mtime_ns=file.mtime_ns,
            resolution_pending=True,
            extractor_version=extractor_version,
        )
        with self._unit_of_work.transaction() as repos:
            repos.files.save_file(project.tenant_id, project.project_id, record)
            replace_counts = repos.symbols.replace_file_derived(
                tenant_id=project.tenant_id,
                project_id=project.project_id,
                relative_path=file.relative_path,
                symbols=extraction.symbols,
                edges=(),
                unresolved=(),
            )
        counters.symbols += replace_counts.symbols
        counters.duplicates_dropped += replace_counts.duplicates_dropped
        counters.duplicates_dropped += extraction.duplicates_dropped
        counters.unsupported_constructs += extraction.unsupported_constructs
        if extraction.errors:
            counters.errors += 1
            error_files.append((file.relative_path, status))

    # -- resolution ----------------------------------------------------------

    def _expand_sync_closure(
        self,
        project: RegisteredProject,
        context: dict[str, ExtractionResult],
        discovered: dict[str, DiscoveredFile],
        skipped_paths: set[str],
    ) -> tuple[dict[str, ExtractionResult], list[str] | None]:
        """Grow the sync resolver batch along resolver-required cross-file facts.

        Depth-1 direct import targets are included with their symbols/exports;
        transitive expansion follows only re-export chains, base-class chains
        and alias chains (see `_SyncClosureBuilder` and the closure contract in
        `code_project_index.py`). Python star-import bindings are not followed
        because the Python resolver ignores them in both modes. Cycles are safe,
        and hitting the documented depth/size bound returns all discovered files
        with `scoped_paths=None` so `_resolve_and_store` builds the full project
        index instead.
        """
        return _SyncClosureBuilder(self, project, discovered, skipped_paths, context).run()

    def _build_resolution_context(
        self,
        project: RegisteredProject,
        discovered: dict[str, DiscoveredFile],
        extractions: dict[str, ExtractionResult],
        counters: _Counters,
        skipped_entries: list[SkippedEntry],
        skipped_paths: set[str],
        *,
        include_paths: set[str] | None = None,
    ) -> dict[str, ExtractionResult]:
        context = dict(extractions)
        for path in sorted(discovered):
            if include_paths is not None and path not in include_paths:
                continue
            if path in context or path in skipped_paths:
                continue
            file = discovered[path]
            outcome = self._read_source(project, path)
            if outcome.source is None:
                self._record_skip(
                    project,
                    file,
                    outcome,
                    counters,
                    skipped_entries,
                    skipped_paths,
                )
                continue
            context[path] = self._extract(path, file.language, outcome.source)
        return context

    def _resolve_and_store(
        self,
        project: RegisteredProject,
        context: dict[str, ExtractionResult],
        resolution_targets: list[str],
        *,
        already_stored: set[str],
        counters: _Counters,
        scoped_paths: list[str] | None = None,
    ) -> None:
        tenant_id = project.tenant_id
        project_id = project.project_id
        with self._unit_of_work.read() as repos:
            if scoped_paths is None:
                project_index: ProjectIndex = repos.project_index.build(tenant_id, project_id)
            else:
                project_index = repos.project_index.build_scoped(
                    tenant_id,
                    project_id,
                    paths=scoped_paths,
                    include_known_paths=True,
                )

        source_to_path: dict[str, str] = {}
        for extraction in context.values():
            for symbol in extraction.symbols:
                source_to_path[
                    symbol_id(
                        tenant_id,
                        project_id,
                        extraction.relative_path,
                        symbol.kind,
                        symbol.qualified_name,
                    )
                ] = extraction.relative_path

        edges_by_path: dict[str, list[ResolvedEdge]] = {}
        unresolved_by_path: dict[str, list[UnresolvedReference]] = {}
        groups: list[tuple[ReferenceResolver, list[ExtractionResult]]] = []
        for path in sorted(context):
            extraction = context[path]
            resolver = self._resolvers.resolver_for(extraction.language)
            for existing_resolver, items in groups:
                if existing_resolver is resolver:
                    items.append(extraction)
                    break
            else:
                groups.append((resolver, [extraction]))
        for resolver, items in groups:
            result: ResolutionResult = resolver.resolve(tuple(items), project_index)
            for edge in result.edges:
                source_path = source_to_path.get(edge.source_symbol_id)
                if source_path is not None:
                    edges_by_path.setdefault(source_path, []).append(edge)
            for reference in result.unresolved:
                source_path = source_to_path.get(reference.source_symbol_id)
                if source_path is not None:
                    unresolved_by_path.setdefault(source_path, []).append(reference)

        for path in resolution_targets:
            extraction = context[path]
            edges = tuple(edges_by_path.get(path, ()))
            unresolved = tuple(unresolved_by_path.get(path, ()))
            with self._unit_of_work.transaction() as repos:
                replace_counts = repos.symbols.replace_file_derived(
                    tenant_id=tenant_id,
                    project_id=project_id,
                    relative_path=path,
                    symbols=extraction.symbols,
                    edges=edges,
                    unresolved=unresolved,
                )
                repos.files.set_resolution_pending(tenant_id, project_id, path, pending=False)
            counters.edges += replace_counts.edges
            counters.unresolved += replace_counts.unresolved
            if path not in already_stored:
                counters.symbols += replace_counts.symbols
                counters.duplicates_dropped += replace_counts.duplicates_dropped
                counters.unsupported_constructs += extraction.unsupported_constructs

    # -- run completion ------------------------------------------------------

    def _finish(
        self,
        project: RegisteredProject,
        kind: IndexRunKind,
        run_id: str,
        started: datetime,
        counters: _Counters,
        error_files: list[tuple[str, str]],
        skipped_entries: list[SkippedEntry],
    ) -> IndexRunResult:
        finished = self._clock.now()
        finished_at = _iso(finished)
        duration = max((_as_utc(finished) - _as_utc(started)).total_seconds(), 0.0)
        partial = counters.errors > 0 or counters.mid_run_skips > 0
        status = IndexRunStatus.PARTIAL if partial else IndexRunStatus.SUCCEEDED
        summary_parts: list[str] = []
        if counters.errors:
            details = "; ".join(f"{path} ({file_status})" for path, file_status in error_files)
            summary_parts.append(f"{counters.errors} file(s) with errors: {details}")
        if counters.mid_run_skips:
            summary_parts.append(f"{counters.mid_run_skips} file(s) skipped mid-run")
        error_summary = "; ".join(summary_parts) if summary_parts else None
        counts = counters.freeze()
        duration_ms = max(round(duration * 1000), 0)
        with self._unit_of_work.transaction() as repos:
            repos.runs.finish_run(
                run_id=run_id,
                tenant_id=project.tenant_id,
                project_id=project.project_id,
                status=status.value,
                finished_at=finished_at,
                counts=counts,
                error_summary=error_summary,
                duration_ms=duration_ms,
            )
        invalidate_freshness_cache(project.tenant_id, project.project_id)
        return IndexRunResult(
            run_id=run_id,
            tenant_id=project.tenant_id,
            project_id=project.project_id,
            kind=kind,
            status=status,
            started_at=_iso(started),
            finished_at=finished_at,
            duration_seconds=duration,
            counts=counts,
            error_summary=error_summary,
            skipped_entries=tuple(skipped_entries),
            error_files=tuple(error_files),
        )
