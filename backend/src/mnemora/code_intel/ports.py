"""Ports implemented by infrastructure adapters for the code intelligence context (D1)."""

from collections.abc import Sequence
from typing import Protocol

from mnemora.code_intel.extraction import ExtractionResult
from mnemora.code_intel.resolution import ProjectIndex, ResolutionResult


class LanguageExtractor(Protocol):
    """Extracts symbols and references from one source file (S3).

    Implementations live under `mnemora.infra.codeintel`; the domain never imports
    tree-sitter.
    """

    def extract(self, source: bytes, relative_path: str) -> ExtractionResult: ...


class ReferenceResolver(Protocol):
    """Resolves extracted references into definitive edges and open references (S3, S7).

    `project_index` carries the project symbols/files already known, so relative and
    import-based references can be bound across files.
    """

    def resolve(
        self,
        extractions: Sequence[ExtractionResult],
        project_index: ProjectIndex,
    ) -> ResolutionResult: ...
