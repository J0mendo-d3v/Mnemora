"""Lazy tree-sitter grammar loading and parsing for the code_intel context (S4, D1).

Grammars ship inside the pinned wheels; nothing is downloaded at index time (S4).
tree-sitter is imported lazily inside this module so the base install and the
domain packages never import it, and it stays confined to `mnemora.infra.codeintel`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from mnemora.code_intel.kinds import Language

if TYPE_CHECKING:
    from tree_sitter import Language as TreeSitterLanguage
    from tree_sitter import Tree

# The four grammars: JSX shares the JavaScript grammar in tree-sitter-javascript.
_GRAMMAR_NAMES: dict[Language, str] = {
    Language.PYTHON: "python",
    Language.TYPESCRIPT: "typescript",
    Language.TSX: "tsx",
    Language.JAVASCRIPT: "javascript",
    Language.JSX: "javascript",
}

_GRAMMAR_CACHE: dict[str, TreeSitterLanguage] = {}


def _load_capsule(grammar: str) -> object:
    if grammar == "python":
        import tree_sitter_python

        return tree_sitter_python.language()
    if grammar == "typescript":
        import tree_sitter_typescript

        return tree_sitter_typescript.language_typescript()
    if grammar == "tsx":
        import tree_sitter_typescript

        return tree_sitter_typescript.language_tsx()
    if grammar == "javascript":
        import tree_sitter_javascript

        return tree_sitter_javascript.language()
    raise ValueError(f"unknown tree-sitter grammar: {grammar!r}")


def grammar_language(language: Language) -> TreeSitterLanguage:
    """Return the cached tree-sitter `Language` for a domain language (lazy load)."""
    grammar = _GRAMMAR_NAMES[language]
    cached = _GRAMMAR_CACHE.get(grammar)
    if cached is not None:
        return cached
    from tree_sitter import Language as TreeSitterLanguageRuntime

    loaded = TreeSitterLanguageRuntime(_load_capsule(grammar))
    _GRAMMAR_CACHE[grammar] = loaded
    return loaded


def parse(language: Language, source: bytes) -> Tree:
    """Parse `source` bytes into a tree-sitter tree for the given domain language."""
    from tree_sitter import Parser

    return Parser(grammar_language(language)).parse(source)
