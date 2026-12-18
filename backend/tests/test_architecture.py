"""Architecture tests: hexagonal boundary between domain and infrastructure."""

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src" / "mnemora"

DOMAIN_CONTEXTS = (
    "core",
    "memory",
    "ingestion",
    "embeddings",
    "retrieval",
    "knowledge_graph",
    "code_intel",
    "doc_graph",
    "advisor",
    "curator",
    "integrations",
    "audit",
)

FORBIDDEN_ROOTS = ("fastapi", "starlette", "uvicorn", "sqlite3", "sqlite_vector")
SQLITE_ROOTS = ("sqlite3", "sqlite_vector")
SQLITE_ADAPTER = SRC / "infra" / "sqlite"


def _imported_roots(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            roots.add(node.module.split(".")[0])
    return roots


def test_domain_contexts_exist() -> None:
    missing = [name for name in DOMAIN_CONTEXTS if not (SRC / name / "__init__.py").is_file()]
    assert missing == []


def test_domain_modules_do_not_import_web_framework_or_sqlite() -> None:
    violations: list[str] = []
    for context in DOMAIN_CONTEXTS:
        for path in sorted((SRC / context).rglob("*.py")):
            forbidden = sorted(_imported_roots(path) & set(FORBIDDEN_ROOTS))
            if forbidden:
                violations.append(f"{path.relative_to(SRC)}:{forbidden}")

    assert violations == []


def test_sqlite_imports_are_confined_to_the_sqlite_adapter() -> None:
    violations: list[str] = []
    for path in sorted(SRC.rglob("*.py")):
        if SQLITE_ADAPTER in path.parents:
            continue
        forbidden = sorted(_imported_roots(path) & set(SQLITE_ROOTS))
        if forbidden:
            violations.append(f"{path.relative_to(SRC)}:{forbidden}")

    assert violations == []
