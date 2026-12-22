"""Architecture rules for the Curator-only memory write capability (R-B7)."""

from __future__ import annotations

import ast
from pathlib import Path

from test_architecture import DOMAIN_CONTEXTS

SRC = Path(__file__).resolve().parents[1] / "src" / "mnemora"

# Packages allowed to reach the memory write ports/repositories directly.
ALLOWED_WRITE_IMPORTERS = frozenset({"curator", "ingestion", "infra"})
# The evaluation harness composes the real CuratorService over the same SQLite
# adapter; it is an external harness, not a product writer.
HARNESS_PACKAGES = frozenset({"evaluation"})

FORBIDDEN_MEMORY_WRITE_MODULES = (
    "mnemora.memory.authorization",
    "mnemora.memory.ports",
    "mnemora.memory.transitions",
    "mnemora.infra.sqlite.memory_authorization",
    "mnemora.infra.sqlite.memory_repository",
    "mnemora.infra.sqlite.memory_uow",
    "mnemora.infra.sqlite.memory_index",
    "mnemora.infra.sqlite.memory_embeddings",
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


def _scanned_packages() -> tuple[str, ...]:
    packages = set(DOMAIN_CONTEXTS) | {"api", "config", "console", "contracts"}
    packages -= ALLOWED_WRITE_IMPORTERS
    packages -= HARNESS_PACKAGES
    # The memory context owns the write port and capability definitions themselves.
    packages.discard("memory")
    return tuple(sorted(packages))


def test_only_curator_ingestion_infra_and_tests_import_memory_write_modules() -> None:
    violations: list[str] = []
    for context in _scanned_packages():
        package_dir = SRC / context
        if not package_dir.is_dir():
            continue
        for path in sorted(package_dir.rglob("*.py")):
            matched = sorted(
                module
                for module in _imported_modules(path)
                if any(
                    module == item or module.startswith(f"{item}.")
                    for item in FORBIDDEN_MEMORY_WRITE_MODULES
                )
            )
            if matched:
                violations.append(f"{path.relative_to(SRC)}:{matched}")

    assert violations == []


def test_curator_is_the_only_package_issuing_write_capabilities() -> None:
    issuer = "issue_memory_write_capability"
    importers: list[str] = []
    for path in sorted(SRC.rglob("*.py")):
        if "infra/sqlite" in path.relative_to(SRC).as_posix():
            continue
        if path.relative_to(SRC).as_posix() == "memory/authorization.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module == "mnemora.memory.authorization":
                if any(alias.name == issuer for alias in node.names):
                    importers.append(str(path.relative_to(SRC)))
            elif isinstance(node, ast.Import) and any(
                alias.name == "mnemora.memory.authorization" for alias in node.names
            ):
                importers.append(str(path.relative_to(SRC)))
    assert importers == ["curator/service.py"]
