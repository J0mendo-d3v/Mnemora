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
    "context_engine",
    "capture",
    "curator",
    "integrations",
    "audit",
    "spend",
    "process_audit",
)

ML_ROOTS = ("onnxruntime", "openvino", "huggingface_hub", "tokenizers")
FORBIDDEN_ROOTS = (
    "fastapi",
    "starlette",
    "uvicorn",
    "sqlite3",
    "sqlite_vector",
    *ML_ROOTS,
)
SQLITE_ROOTS = ("sqlite3", "sqlite_vector")
SQLITE_ADAPTER = SRC / "infra" / "sqlite"
EMBEDDINGS_ADAPTER = SRC / "infra" / "embeddings"
CODEINTEL_ADAPTER = SRC / "infra" / "codeintel"


def _is_tree_sitter(root: str) -> bool:
    """Match tree_sitter and every tree_sitter_* grammar binding."""
    return root == "tree_sitter" or root.startswith("tree_sitter_")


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
            forbidden = sorted(
                root
                for root in _imported_roots(path)
                if root in FORBIDDEN_ROOTS or _is_tree_sitter(root)
            )
            if forbidden:
                violations.append(f"{path.relative_to(SRC)}:{forbidden}")

    assert violations == []


def test_tree_sitter_imports_are_confined_to_the_codeintel_adapter() -> None:
    violations: list[str] = []
    for path in sorted(SRC.rglob("*.py")):
        if CODEINTEL_ADAPTER in path.parents:
            continue
        forbidden = sorted(root for root in _imported_roots(path) if _is_tree_sitter(root))
        if forbidden:
            violations.append(f"{path.relative_to(SRC)}:{forbidden}")

    assert violations == []


def test_tree_sitter_imports_are_lazy_inside_the_codeintel_adapter() -> None:
    assert CODEINTEL_ADAPTER.is_dir()
    violations: list[str] = []
    for path in sorted(CODEINTEL_ADAPTER.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        top_level: set[str] = set()
        for node in tree.body:
            if isinstance(node, ast.Import):
                top_level.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                top_level.add(node.module.split(".")[0])
        forbidden = sorted(root for root in top_level if _is_tree_sitter(root))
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


def test_ml_imports_are_confined_to_the_embeddings_adapter() -> None:
    violations: list[str] = []
    for path in sorted(SRC.rglob("*.py")):
        if EMBEDDINGS_ADAPTER in path.parents:
            continue
        forbidden = sorted(_imported_roots(path) & set(ML_ROOTS))
        if forbidden:
            violations.append(f"{path.relative_to(SRC)}:{forbidden}")

    assert violations == []


def test_ml_runtime_imports_are_lazy_so_the_base_install_works() -> None:
    violations: list[str] = []
    for path in sorted(SRC.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        top_level: set[str] = set()
        for node in tree.body:
            if isinstance(node, ast.Import):
                top_level.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                top_level.add(node.module.split(".")[0])
        forbidden = sorted(top_level & set(ML_ROOTS))
        if forbidden:
            violations.append(f"{path.relative_to(SRC)}:{forbidden}")

    assert violations == []
