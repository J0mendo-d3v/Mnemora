"""Documentation hygiene guards (R1-001): no absolute personal paths in docs."""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def _documentation_files() -> list[Path]:
    files = [path for path in sorted((REPO_ROOT / "docs").rglob("*")) if path.is_file()]
    readme = REPO_ROOT / "README.md"
    if readme.is_file():
        files.append(readme)
    return files


def test_docs_and_readme_do_not_contain_absolute_personal_paths() -> None:
    violations: list[str] = []
    for path in _documentation_files():
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for line_number, line in enumerate(text.splitlines(), start=1):
            if "/home/" in line or "/Users/" in line:
                relative = path.relative_to(REPO_ROOT)
                violations.append(f"{relative}:{line_number}: {line.strip()}")
    assert violations == [], "\n".join(violations)
