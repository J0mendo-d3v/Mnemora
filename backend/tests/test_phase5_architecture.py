"""Architecture rules for the Phase 5 capture journal read-only context."""

from __future__ import annotations

import ast
from pathlib import Path

from test_architecture import DOMAIN_CONTEXTS

SRC = Path(__file__).resolve().parents[1] / "src" / "mnemora"
SQLITE = SRC / "infra" / "sqlite"

FORBIDDEN_CAPTURE_MODULES = (
    "mnemora.curator",
    "mnemora.ingestion",
    "mnemora.advisor",
    "mnemora.memory",
    "mnemora.infra",
    "mnemora.api",
)
NETWORK_ROOTS = ("httpx", "requests", "socket", "urllib", "http", "aiohttp")
CAPTURE_REPOSITORY_MODULES = ("capture_events.py", "capture_snapshot.py", "capture_uow.py")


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


def test_capture_is_registered_as_a_domain_context() -> None:
    assert "capture" in DOMAIN_CONTEXTS
    assert (SRC / "capture" / "__init__.py").is_file()


def test_capture_never_imports_curator_ingestion_advisor_or_memory_write_ports() -> None:
    assert _violations(("capture",), FORBIDDEN_CAPTURE_MODULES) == []


def test_capture_never_imports_network_modules() -> None:
    assert _violations(("capture",), NETWORK_ROOTS) == []


def test_capture_scan_covers_models_redaction_ports_service_and_snapshot() -> None:
    scanned = {path.name for path in (SRC / "capture").rglob("*.py")}
    assert {
        "__init__.py",
        "enums.py",
        "errors.py",
        "models.py",
        "ports.py",
        "redaction.py",
        "service.py",
        "snapshot.py",
    } <= scanned


def test_capture_modules_import_no_write_or_network_modules() -> None:
    forbidden = (*FORBIDDEN_CAPTURE_MODULES, *NETWORK_ROOTS)
    for name in ("models.py", "redaction.py", "ports.py", "service.py", "snapshot.py"):
        path = SRC / "capture" / name
        matched = sorted(
            module
            for module in _imported_modules(path)
            if any(module == item or module.startswith(f"{item}.") for item in forbidden)
        )
        assert matched == [], f"{name}:{matched}"


def test_capture_repositories_only_own_capture_prefixed_tables() -> None:
    assert all((SQLITE / name).is_file() for name in CAPTURE_REPOSITORY_MODULES)
    declared: dict[str, set[str]] = {
        name: _declared_tables(SQLITE / name) for name in CAPTURE_REPOSITORY_MODULES
    }
    assert declared["capture_events.py"] == {
        "capture_events",
        "capture_sessions",
        "capture_watermarks",
    }
    assert declared["capture_snapshot.py"] == {
        "capture_events",
        "capture_sessions",
        "capture_watermarks",
    }
    for name in ("capture_events.py", "capture_snapshot.py"):
        tables = declared[name]
        assert tables, f"{name} declares no tables"
        assert all(table.startswith("capture_") for table in tables), f"{name}:{tables}"
    assert declared["capture_uow.py"] == set()
