"""Context Engine context: filtered, fused context packages for the Advisor (S4, S5).

The domain imports no SQLite, web framework or ML runtime modules; reads only.
"""

from mnemora.context_engine.budget import (
    BUDGET_OVERHEAD_BYTES,
    DEFAULT_PROTECTED_KINDS,
    ELLIPSIS_MARKER,
    POINTER_REASON_DROPPED,
    POINTER_REASON_SHRUNK,
    BudgetResult,
    ContextBudgetManager,
    ContextPointer,
    item_key,
    measure_item_bytes,
)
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
from mnemora.context_engine.rrf import FusedEntry, reciprocal_rank_fusion
from mnemora.context_engine.validation import (
    translate_validation_error,
    validate_context_request,
)

__all__ = [
    "ALGORITHM_VERSION",
    "BUDGET_OVERHEAD_BYTES",
    "DEFAULT_CONTEXT_BUDGET_BYTES",
    "DEFAULT_PROTECTED_KINDS",
    "DEFAULT_RRF_CANDIDATE_LIMIT",
    "DEFAULT_RRF_K",
    "DEFAULT_RRF_WEIGHT",
    "ELLIPSIS_MARKER",
    "HARD_MAX_CONTEXT_BUDGET_BYTES",
    "MIN_CONTEXT_BUDGET_BYTES",
    "POINTER_REASON_DROPPED",
    "POINTER_REASON_SHRUNK",
    "BudgetReport",
    "BudgetResult",
    "ChannelSelection",
    "ChannelWeights",
    "Citation",
    "ContextBudgetManager",
    "ContextBuilder",
    "ContextEngineError",
    "ContextItem",
    "ContextItemKind",
    "ContextPackage",
    "ContextPointer",
    "ContextRequest",
    "ContextValidationError",
    "FusedEntry",
    "Provenance",
    "RrfParams",
    "Span",
    "compute_context_hash",
    "item_key",
    "measure_item_bytes",
    "reciprocal_rank_fusion",
    "translate_validation_error",
    "validate_context_request",
]
