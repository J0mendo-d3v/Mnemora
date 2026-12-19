"""Context Engine context: filtered, fused context packages for the Advisor (S4, S5).

The domain imports no SQLite, web framework or ML runtime modules; reads only.
"""

from mnemora.context_engine.enums import ContextItemKind
from mnemora.context_engine.errors import ContextEngineError, ContextValidationError
from mnemora.context_engine.models import (
    ALGORITHM_VERSION,
    DEFAULT_CONTEXT_BUDGET_BYTES,
    DEFAULT_RRF_CANDIDATE_LIMIT,
    DEFAULT_RRF_K,
    DEFAULT_RRF_WEIGHT,
    HARD_MAX_CONTEXT_BUDGET_BYTES,
    MIN_CONTEXT_BUDGET_BYTES,
    BudgetReport,
    ChannelSelection,
    ChannelWeights,
    Citation,
    ContextItem,
    ContextPackage,
    ContextRequest,
    Provenance,
    RrfParams,
    Span,
    compute_context_hash,
)
from mnemora.context_engine.ports import ContextBuilder

__all__ = [
    "ALGORITHM_VERSION",
    "DEFAULT_CONTEXT_BUDGET_BYTES",
    "DEFAULT_RRF_CANDIDATE_LIMIT",
    "DEFAULT_RRF_K",
    "DEFAULT_RRF_WEIGHT",
    "HARD_MAX_CONTEXT_BUDGET_BYTES",
    "MIN_CONTEXT_BUDGET_BYTES",
    "BudgetReport",
    "ChannelSelection",
    "ChannelWeights",
    "Citation",
    "ContextBuilder",
    "ContextEngineError",
    "ContextItem",
    "ContextItemKind",
    "ContextPackage",
    "ContextRequest",
    "ContextValidationError",
    "Provenance",
    "RrfParams",
    "Span",
    "compute_context_hash",
]
