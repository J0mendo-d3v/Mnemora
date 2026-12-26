"""Architecture rules for the process auditor context (P1, S2, S15)."""

from __future__ import annotations

import ast
from pathlib import Path

from test_architecture import DOMAIN_CONTEXTS

SRC = Path(__file__).resolve().parents[1] / "src" / "mnemora"
SQLITE = SRC / "infra" / "sqlite"

FORBIDDEN_PROCESS_AUDIT_MODULES = (
    "mnemora.curator",
    "mnemora.ingestion",
    "mnemora.advisor",
    "mnemora.memory",
    "mnemora.infra",
    "mnemora.api",
    "mnemora.proposals",
    "mnemora.audit",
    "mnemora.spend",
)
NETWORK_ROOTS = ("httpx", "requests", "socket", "urllib", "http", "aiohttp")
PROCESS_AUDIT_REPOSITORY_MODULES = (
    "process_audit_repository.py",
    "process_audit_uow.py",
)


def _imported_modules(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            modules.add(node.module)
    return modules


def _violations(contexts: tuple[str, ...], forbidden: tuple[str, ...]) -> list[str]:
    violations: list[str] = []
    for context in contexts:
        for path in sorted((SRC / context).rglob("*.py")):
            matched = sorted(
                module
                for module in _imported_modules(path)
                if any(module == item or module.startswith(f"{item}.") for item in forbidden)
            )
            if matched:
                violations.append(f"{path.relative_to(SRC)}:{matched}")
    return violations


def _declared_tables(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    names: set[str] = set()
    for node in ast.walk(tree):
        value = None
        if (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.target.id == "tables"
        ):
            value = node.value
        if value is None:
            continue
        for element in ast.walk(value):
            if isinstance(element, ast.Constant) and isinstance(element.value, str):
                names.add(element.value)
    return names


def test_process_audit_is_registered_as_a_domain_context() -> None:
    assert "process_audit" in DOMAIN_CONTEXTS
    assert (SRC / "process_audit" / "__init__.py").is_file()
    assert (SRC / "process_audit" / "__init__.py").resolve() != (
        SRC / "audit" / "__init__.py"
    ).resolve()


def test_process_audit_never_imports_other_contexts_or_network_modules() -> None:
    assert _violations(("process_audit",), FORBIDDEN_PROCESS_AUDIT_MODULES) == []
    assert _violations(("process_audit",), NETWORK_ROOTS) == []


def test_process_audit_scan_covers_domain_modules() -> None:
    scanned = {path.name for path in (SRC / "process_audit").rglob("*.py")}
    assert {
        "__init__.py",
        "enums.py",
        "errors.py",
        "lifecycle.py",
        "models.py",
        "ports.py",
        "service.py",
    } <= scanned


def test_process_audit_repositories_only_own_process_audit_tables() -> None:
    assert all((SQLITE / name).is_file() for name in PROCESS_AUDIT_REPOSITORY_MODULES)
    declared = {name: _declared_tables(SQLITE / name) for name in PROCESS_AUDIT_REPOSITORY_MODULES}
    assert declared["process_audit_repository.py"] == {
        "process_audit_findings",
        "process_audit_events",
        "process_audit_pending",
        "process_audit_session_shown",
    }
    assert declared["process_audit_uow.py"] == set()
    tables = declared["process_audit_repository.py"]
    assert all(table.startswith("process_audit_") for table in tables)
