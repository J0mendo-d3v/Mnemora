"""Architecture rules for Phase 4 advisor and context_engine read-only contexts."""

import ast
from pathlib import Path

from test_architecture import DOMAIN_CONTEXTS

SRC = Path(__file__).resolve().parents[1] / "src" / "mnemora"

FORBIDDEN_PHASE4_MODULES = (
    "mnemora.curator",
    "mnemora.ingestion",
    "mnemora.memory.ingest",
    "mnemora.memory.ports",
    "mnemora.memory.transitions",
    "mnemora.infra.sqlite.memory_repository",
    "mnemora.infra.sqlite.memory_uow",
    "mnemora.infra.sqlite.memory_index",
    "mnemora.infra.sqlite.memory_embeddings",
    "mnemora.infra",
    "mnemora.api",
)
NETWORK_ROOTS = ("httpx", "requests", "socket", "urllib")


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


def test_context_engine_is_registered_as_a_domain_context() -> None:
    assert "context_engine" in DOMAIN_CONTEXTS
    assert "advisor" in DOMAIN_CONTEXTS
    assert (SRC / "context_engine" / "__init__.py").is_file()


def test_advisor_and_context_engine_never_import_write_or_ingestion_contexts() -> None:
    assert _violations(("advisor", "context_engine"), FORBIDDEN_PHASE4_MODULES) == []


def test_advisor_never_imports_network_modules_in_phase_four() -> None:
    assert _violations(("advisor",), NETWORK_ROOTS) == []


def test_advisor_scan_covers_generator_service_and_rules() -> None:
    scanned = {path.name for path in (SRC / "advisor").rglob("*.py")}
    assert {"generator.py", "service.py", "rules.py", "ports.py"} <= scanned


def test_advisor_service_and_generator_import_no_write_or_network_modules() -> None:
    forbidden = (*FORBIDDEN_PHASE4_MODULES, *NETWORK_ROOTS)
    for name in ("generator.py", "service.py", "rules.py", "ports.py", "models.py"):
        path = SRC / "advisor" / name
        matched = sorted(
            module
            for module in _imported_modules(path)
            if any(module == item or module.startswith(f"{item}.") for item in forbidden)
        )
        assert matched == [], f"{name}:{matched}"
