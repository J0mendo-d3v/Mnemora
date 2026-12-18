"""Fixture corpus POC: manifest self-consistency and grammar parsing (S14, D11)."""

from pathlib import Path
from typing import Any

import pytest

from code_corpus_support import PROJECTS, expected_manifest, materialize_project
from mnemora.code_intel import (
    DEFINITIVE_CONFIDENCES,
    EXTENSION_LANGUAGES,
    IMPLEMENTED_EDGE_KINDS,
    EdgeKind,
    ReferenceKind,
    ResolutionConfidence,
    SymbolKind,
    UnresolvedReason,
    language_for_path,
)
from mnemora.infra.codeintel.grammars import parse

ERROR_STATUSES = {"PARSE_ERROR", "PARTIAL"}
SKIP_REASONS = {
    "excluded_directory",
    "secret_file",
    "ignored_by_gitignore",
    "ignored_by_mnemoraignore",
}
NON_DEFINITIVE = {
    ResolutionConfidence.AMBIGUOUS,
    ResolutionConfidence.UNRESOLVED,
    ResolutionConfidence.UNSUPPORTED_DYNAMIC,
}


def _source_files(project_root: Path) -> list[Path]:
    files: list[Path] = []
    for path in sorted(project_root.rglob("*")):
        if path.is_symlink() or not path.is_file():
            continue
        relative = path.relative_to(project_root).as_posix()
        parts = relative.split("/")
        if any(part in (".git", ".venv", "node_modules") for part in parts):
            continue
        if path.suffix.lower() in EXTENSION_LANGUAGES:
            files.append(path)
    return files


def _validate_symbols(
    manifest: dict[str, Any], project_root: Path, languages: set[str]
) -> dict[str, dict[str, Any]]:
    ok_kinds = {kind.value for kind in SymbolKind}
    by_qualified: dict[str, dict[str, Any]] = {}
    identities: set[tuple[str, str, str]] = set()
    file_lines: dict[str, list[str]] = {}
    for symbol in manifest["symbols"]:
        kind = symbol["kind"]
        qualified = symbol["qualified_name"]
        name = symbol["name"]
        file_name = symbol["file"]
        start_line = symbol["start_line"]
        assert kind in ok_kinds, f"unknown symbol kind {kind}"
        identity = (kind, qualified, file_name)
        assert identity not in identities, f"duplicate symbol {identity}"
        identities.add(identity)
        path = project_root / file_name
        assert path.is_file() and not path.is_symlink(), f"missing symbol file {file_name}"
        language = language_for_path(file_name)
        assert language is not None
        assert language.value in languages
        lines = file_lines.setdefault(file_name, path.read_text(encoding="utf-8").splitlines())
        assert 1 <= start_line <= len(lines), f"start_line out of range for {qualified}"
        if kind == "module":
            assert symbol["parent"] is None
            assert start_line == 1
            stem = Path(file_name).stem
            expected_name = Path(file_name).parent.name if stem == "__init__" else stem
            assert name == expected_name, f"module name {name} does not match file {file_name}"
        else:
            parent = symbol["parent"]
            assert parent is not None and qualified == f"{parent}.{name}"
            window = "\n".join(lines[start_line - 1 : start_line + 2])
            assert name in window, f"{name} not found at line {start_line} of {file_name}"
        assert qualified not in by_qualified, f"duplicate qualified name {qualified}"
        by_qualified[qualified] = symbol
    for symbol in manifest["symbols"]:
        parent = symbol["parent"]
        if parent is not None:
            assert parent in by_qualified, f"unknown parent {parent} for {symbol['qualified_name']}"
            assert by_qualified[parent]["kind"] in {"module", "class", "interface", "enum"}
    return by_qualified


def _validate_edges(manifest: dict[str, Any], symbols: dict[str, dict[str, Any]]) -> None:
    ok_kinds = {kind.value for kind in EdgeKind}
    identities: set[tuple[str, str, str]] = set()
    for edge in manifest["resolved_edges"]:
        kind, source, target = edge["kind"], edge["source"], edge["target"]
        assert kind in ok_kinds
        assert EdgeKind(kind) in IMPLEMENTED_EDGE_KINDS, f"unimplemented edge kind {kind}"
        assert edge["confidence"] in {item.value for item in DEFINITIVE_CONFIDENCES}
        assert source in symbols, f"unknown edge source {source}"
        assert target in symbols, f"unknown edge target {target}"
        identity = (kind, source, target)
        assert identity not in identities, f"duplicate edge {identity}"
        identities.add(identity)


def _validate_unresolved(manifest: dict[str, Any], symbols: dict[str, dict[str, Any]]) -> None:
    ok_kinds = {kind.value for kind in ReferenceKind}
    ok_reasons = {reason.value for reason in UnresolvedReason}
    identities: set[tuple[str, str, str, str, str]] = set()
    for entry in manifest["unresolved_refs"]:
        assert entry["kind"] in ok_kinds
        assert entry["source"] in symbols, f"unknown unresolved source {entry['source']}"
        assert entry["name"]
        confidence = ResolutionConfidence(entry["confidence"])
        assert confidence in NON_DEFINITIVE
        reason = UnresolvedReason(entry["reason"])
        assert reason.value in ok_reasons
        candidates = entry["candidates"]
        assert len(set(candidates)) == len(candidates)
        assert candidates == sorted(candidates)
        for candidate in candidates:
            assert candidate in symbols, f"unknown candidate {candidate}"
        if confidence is ResolutionConfidence.AMBIGUOUS:
            assert reason is UnresolvedReason.MULTIPLE_CANDIDATES
            assert len(candidates) >= 2
        else:
            assert candidates == []
        identity = (
            entry["kind"],
            entry["source"],
            entry["name"],
            entry["confidence"],
            entry["reason"],
        )
        assert identity not in identities, f"duplicate unresolved ref {identity}"
        identities.add(identity)


def _validate_errors_and_skipped(
    manifest: dict[str, Any], project_root: Path, symbols: dict[str, dict[str, Any]]
) -> None:
    symbol_files = {symbol["file"] for symbol in symbols.values()}
    error_files: set[str] = set()
    for entry in manifest["errors"]:
        assert entry["file"] not in error_files
        error_files.add(entry["file"])
        assert entry["status"] in ERROR_STATUSES
        path = project_root / entry["file"]
        assert path.is_file()
        has_symbols = entry["file"] in symbol_files
        assert has_symbols == (entry["status"] == "PARTIAL")
    skipped_files: set[str] = set()
    for entry in manifest["skipped"]:
        assert entry["reason"] in SKIP_REASONS
        assert entry["file"] not in skipped_files
        assert entry["file"] not in error_files
        assert entry["file"] not in symbol_files
        path = project_root / entry["file"]
        assert path.is_file(), f"skipped fixture file missing from materialized copy: {entry}"
        skipped_files.add(entry["file"])
    covered = symbol_files | error_files | skipped_files
    for path in _source_files(project_root):
        relative = path.relative_to(project_root).as_posix()
        assert relative in covered, f"source file not covered by manifest: {relative}"


@pytest.mark.parametrize("project", PROJECTS)
def test_expected_manifest_is_self_consistent(project: str, tmp_path: Path) -> None:
    manifest = expected_manifest(project)
    assert manifest["project"] == project
    project_root = materialize_project(project, tmp_path)
    assert (project_root / "outside-link.py").resolve().is_relative_to(
        project_root.resolve()
    ) is False
    assert (project_root / ".gitignore").is_file()
    assert (project_root / ".mnemoraignore").is_file()
    languages = set(manifest["languages"])
    symbols = _validate_symbols(manifest, project_root, languages)
    _validate_edges(manifest, symbols)
    _validate_unresolved(manifest, symbols)
    _validate_errors_and_skipped(manifest, project_root, symbols)


@pytest.mark.parametrize("project", PROJECTS)
def test_corpus_covers_s14_edges_and_unresolved_cases(project: str) -> None:
    manifest = expected_manifest(project)
    edge_kinds = {edge["kind"] for edge in manifest["resolved_edges"]}
    assert {"IMPORTS", "CALLS", "EXTENDS"} <= edge_kinds
    if project == "python_project":
        assert "EXPORTS" not in edge_kinds
    else:
        assert {"EXPORTS", "IMPLEMENTS", "REFERENCES"} <= edge_kinds
    unresolved_confidences = {entry["confidence"] for entry in manifest["unresolved_refs"]}
    assert unresolved_confidences == {"AMBIGUOUS", "UNRESOLVED", "UNSUPPORTED_DYNAMIC"}
    reasons = {entry["reason"] for entry in manifest["unresolved_refs"]}
    assert {"external_dependency", "multiple_candidates", "dynamic_dispatch"} <= reasons
    if project == "typescript_project":
        assert "tsconfig_path" in reasons


@pytest.mark.parametrize("project", PROJECTS)
def test_poc_grammars_parse_corpus_and_flag_declared_error_files(
    project: str, tmp_path: Path
) -> None:
    manifest = expected_manifest(project)
    project_root = materialize_project(project, tmp_path)
    expected_errors = {entry["file"] for entry in manifest["errors"]}
    declared_skips = {entry["file"] for entry in manifest["skipped"]}
    observed_errors: set[str] = set()
    parsed_files = 0
    for path in _source_files(project_root):
        relative = path.relative_to(project_root).as_posix()
        if relative in declared_skips:
            continue
        language = language_for_path(relative)
        assert language is not None
        tree = parse(language, path.read_bytes())
        parsed_files += 1
        if tree.root_node.has_error:
            observed_errors.add(relative)
    assert parsed_files > 0
    assert observed_errors == expected_errors


@pytest.mark.parametrize("project", PROJECTS)
def test_jsx_and_tsx_corpus_files_use_their_languages(project: str) -> None:
    if project == "python_project":
        return
    manifest = expected_manifest(project)
    languages: set[str] = set()
    for symbol in manifest["symbols"]:
        language = language_for_path(symbol["file"])
        assert language is not None
        languages.add(language.value)
    assert languages == {"typescript", "tsx", "javascript", "jsx"}
