"""Language-to-extractor/resolver composition for the code indexer (D1, D9)."""

from __future__ import annotations

from mnemora.code_intel.kinds import Language
from mnemora.code_intel.ports import LanguageExtractor, ReferenceResolver
from mnemora.infra.codeintel.python_extractor import PythonExtractor
from mnemora.infra.codeintel.python_resolver import PythonResolver
from mnemora.infra.codeintel.typescript_extractor import TypeScriptExtractor
from mnemora.infra.codeintel.typescript_resolver import TypeScriptResolver


class DefaultCodeLanguageRegistry:
    """Default registry covering the Python and TypeScript/JS language families."""

    def __init__(self) -> None:
        python_extractor = PythonExtractor()
        python_resolver = PythonResolver()
        typescript_extractor = TypeScriptExtractor()
        typescript_resolver = TypeScriptResolver()
        self._extractors: dict[Language, LanguageExtractor] = {
            Language.PYTHON: python_extractor,
            Language.TYPESCRIPT: typescript_extractor,
            Language.TSX: typescript_extractor,
            Language.JAVASCRIPT: typescript_extractor,
            Language.JSX: typescript_extractor,
        }
        self._resolvers: dict[Language, ReferenceResolver] = {
            Language.PYTHON: python_resolver,
            Language.TYPESCRIPT: typescript_resolver,
            Language.TSX: typescript_resolver,
            Language.JAVASCRIPT: typescript_resolver,
            Language.JSX: typescript_resolver,
        }

    def extractor_for(self, language: Language) -> LanguageExtractor:
        extractor = self._extractors.get(language)
        if extractor is None:
            raise ValueError(f"no extractor registered for language {language.value!r}")
        return extractor

    def extractor_version_for(self, language: Language) -> str:
        """Return the version key of the registered extractor for a language.

        Any change to an extractor's output must bump its version so a later
        sync re-extracts the already indexed files (W9, B4).
        """
        extractor = self.extractor_for(language)
        return str(getattr(extractor, "VERSION", "")) or "1"

    def resolver_for(self, language: Language) -> ReferenceResolver:
        resolver = self._resolvers.get(language)
        if resolver is None:
            raise ValueError(f"no resolver registered for language {language.value!r}")
        return resolver
