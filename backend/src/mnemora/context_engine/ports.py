"""Ports for the context engine context (D2, D3)."""

from typing import Protocol

from mnemora.context_engine.models import ContextPackage, ContextRequest


class ContextBuilder(Protocol):
    """Builds one deterministic, budgeted context package from a request (S4, S5)."""

    def build(self, request: ContextRequest) -> ContextPackage: ...
