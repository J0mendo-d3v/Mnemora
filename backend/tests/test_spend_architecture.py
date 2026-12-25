"""Architecture rules for the spending ledger context (W1, S2)."""

from __future__ import annotations

import ast
from pathlib import Path

from test_architecture import DOMAIN_CONTEXTS

SRC = Path(__file__).resolve().parents[1] / "src" / "mnemora"
SQLITE = SRC / "infra" / "sqlite"

FORBIDDEN_SPEND_MODULES = (
    "mnemora.curator",
    "mnemora.ingestion",
    "mnemora.advisor",
    "mnemora.memory",
    "mnemora.infra",
    "mnemora.api",
)
NETWORK_ROOTS = ("httpx", "requests", "socket", "urllib", "http", "aiohttp")
SPEND_REPOSITORY_MODULES = ("spend_ledger.py", "spend_uow.py")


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


def test_spend_is_registered_as_a_domain_context() -> None:
    assert "spend" in DOMAIN_CONTEXTS
    assert (SRC / "spend" / "__init__.py").is_file()


def test_spend_never_imports_memory_write_ports_or_network_modules() -> None:
    assert _violations(("spend",), FORBIDDEN_SPEND_MODULES) == []
    assert _violations(("spend",), NETWORK_ROOTS) == []


def test_spend_scan_covers_domain_modules() -> None:
    scanned = {path.name for path in (SRC / "spend").rglob("*.py")}
    assert {
        "__init__.py",
        "enums.py",
        "errors.py",
        "estimation.py",
        "models.py",
        "ports.py",
        "registry.py",
        "service.py",
    } <= scanned


def test_spend_repositories_only_own_spend_prefixed_tables() -> None:
    assert all((SQLITE / name).is_file() for name in SPEND_REPOSITORY_MODULES)
    declared = {name: _declared_tables(SQLITE / name) for name in SPEND_REPOSITORY_MODULES}
    assert declared["spend_ledger.py"] == {"spend_ledger", "spend_refusals"}
    assert declared["spend_uow.py"] == set()
    tables = declared["spend_ledger.py"]
    assert all(table.startswith("spend_") for table in tables)
