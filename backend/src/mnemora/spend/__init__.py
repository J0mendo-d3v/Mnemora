"""Spending ledger context: what Mnemora spends tokens on (W1, S2, S11, S13).

The domain imports no SQLite, web framework, network or write-port modules. It
stores bounded metadata only (never content text), refuses unknown reason codes
and labels every estimated figure as an estimate.
"""

from mnemora.spend.enums import SpendSource
from mnemora.spend.errors import SpendDomainError, SpendLimitError, SpendValidationError
from mnemora.spend.estimation import (
    CHARS_PER_TOKEN,
    ESTIMATE_LABEL,
    ESTIMATE_METHOD,
    estimate_tokens,
)
from mnemora.spend.models import (
    DEFAULT_SUMMARY_DAYS,
    IDENTIFIER_PATTERN,
    MAX_ACTUAL_TOKENS,
    MAX_BATCH_BYTES,
    MAX_BATCH_ENTRIES,
    MAX_CHARACTERS,
    MAX_ENTRY_ID_LENGTH,
    MAX_FEATURE_LENGTH,
    MAX_PROJECT_LENGTH,
    MAX_REASON_CODE_LENGTH,
    MAX_SESSION_ID_LENGTH,
    MAX_SUMMARY_BYTES,
    MAX_SUMMARY_DAYS,
    MAX_SUMMARY_ESTIMATED_TOKENS,
    MAX_SUMMARY_REFUSAL_CODE_CHARS,
    MAX_SUMMARY_REFUSAL_CODES,
    MAX_TENANT_LENGTH,
    SCOPE_ID_PATTERN,
    AppendSpendResult,
    SpendAggregate,
    SpendBatch,
    SpendEntry,
    SpendEstimateInfo,
    SpendModel,
    SpendRefusals,
    SpendSummary,
    SpendTotals,
    canonical_json,
    ensure_utc,
    serialized_bytes,
)
from mnemora.spend.ports import (
    SpendLedgerRepository,
    SpendRepositories,
    SpendUnitOfWork,
)
from mnemora.spend.registry import (
    REASON_CODES,
    REASON_REGISTRY_VERSION,
    is_known_reason_code,
    require_reason_code,
)
from mnemora.spend.service import SpendService

__all__ = [
    "CHARS_PER_TOKEN",
    "DEFAULT_SUMMARY_DAYS",
    "ESTIMATE_LABEL",
    "ESTIMATE_METHOD",
    "IDENTIFIER_PATTERN",
    "MAX_ACTUAL_TOKENS",
    "MAX_BATCH_BYTES",
    "MAX_BATCH_ENTRIES",
    "MAX_CHARACTERS",
    "MAX_ENTRY_ID_LENGTH",
    "MAX_FEATURE_LENGTH",
    "MAX_PROJECT_LENGTH",
    "MAX_REASON_CODE_LENGTH",
    "MAX_SESSION_ID_LENGTH",
    "MAX_SUMMARY_BYTES",
    "MAX_SUMMARY_DAYS",
    "MAX_SUMMARY_ESTIMATED_TOKENS",
    "MAX_SUMMARY_REFUSAL_CODES",
    "MAX_SUMMARY_REFUSAL_CODE_CHARS",
    "MAX_TENANT_LENGTH",
    "REASON_CODES",
    "REASON_REGISTRY_VERSION",
    "SCOPE_ID_PATTERN",
    "AppendSpendResult",
    "SpendAggregate",
    "SpendBatch",
    "SpendDomainError",
    "SpendEntry",
    "SpendEstimateInfo",
    "SpendLedgerRepository",
    "SpendLimitError",
    "SpendModel",
    "SpendRefusals",
    "SpendRepositories",
    "SpendService",
    "SpendSource",
    "SpendSummary",
    "SpendTotals",
    "SpendUnitOfWork",
    "SpendValidationError",
    "canonical_json",
    "ensure_utc",
    "estimate_tokens",
    "is_known_reason_code",
    "require_reason_code",
    "serialized_bytes",
]
