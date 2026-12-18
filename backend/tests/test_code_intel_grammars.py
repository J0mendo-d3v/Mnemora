"""POC tests: pinned tree-sitter grammars load lazily and accept snippets (S1, S4, D2)."""

import importlib.metadata
import tomllib
from pathlib import Path

import pytest

from mnemora.code_intel import Language
from mnemora.infra.codeintel.grammars import grammar_language, parse

PINNED_PACKAGES = (
    "tree-sitter",
    "tree-sitter-python",
    "tree-sitter-typescript",
    "tree-sitter-javascript",
    "pathspec",
)

SNIPPETS: dict[Language, tuple[bytes, str]] = {
    Language.PYTHON: (b"def greet(name: str) -> str:\n    return name\n", "module"),
    Language.TYPESCRIPT: (
        b"export function greet(name: string): string { return name; }\n",
        "program",
    ),
    Language.TSX: (b"export const Greet = () => <span>hi</span>;\n", "program"),
    Language.JAVASCRIPT: (b"export function greet(name) { return name; }\n", "program"),
    Language.JSX: (b"export const Greet = () => <span>hi</span>;\n", "program"),
}


def test_tree_sitter_dependencies_are_exactly_pinned() -> None:
    pyproject = tomllib.loads(
        (Path(__file__).resolve().parents[1] / "pyproject.toml").read_text(encoding="utf-8")
    )
    dependencies = pyproject["project"]["dependencies"]
    pins: dict[str, str] = {}
    for requirement in dependencies:
        for package in PINNED_PACKAGES:
            if requirement.startswith(f"{package}=="):
                assert pins.get(package) is None, f"duplicate pin for {package}"
                pins[package] = requirement.split("==", 1)[1]
    assert sorted(pins) == sorted(PINNED_PACKAGES)
    for package, pinned in pins.items():
        assert pinned.count(".") == 2
        assert importlib.metadata.version(package) == pinned


@pytest.mark.parametrize("language", list(SNIPPETS))
def test_pinned_grammars_load_with_a_compatible_abi_and_parse_clean(language: Language) -> None:
    import tree_sitter

    source, expected_root = SNIPPETS[language]
    grammar = grammar_language(language)
    assert grammar.abi_version >= tree_sitter.MIN_COMPATIBLE_LANGUAGE_VERSION
    assert grammar.abi_version <= tree_sitter.LANGUAGE_VERSION
    assert grammar_language(language) is grammar  # cached
    tree = parse(language, source)
    assert tree.root_node.type == expected_root
    assert tree.root_node.has_error is False


def test_jsx_shares_the_javascript_grammar() -> None:
    assert grammar_language(Language.JSX) is grammar_language(Language.JAVASCRIPT)


def test_parse_marks_syntax_errors() -> None:
    tree = parse(Language.PYTHON, b"def broken(:\n    pass\n")
    assert tree.root_node.has_error is True
