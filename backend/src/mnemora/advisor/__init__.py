"""Advisor context: assessments and evaluation; never mutates memory or repositories (spec 4.3)."""

from mnemora.advisor.enums import (
    AuthorityRequired,
    Confidence,
    DecisionOutcome,
    EvidenceStance,
    Impact,
    InterventionLevel,
    VerdictEvidenceKind,
    VerdictStatus,
)
from mnemora.advisor.errors import (
    AdvisorDomainError,
    AdvisorNotFoundError,
    AdvisorValidationError,
    InvalidVerdictTransitionError,
)
from mnemora.advisor.models import (
    AdvisorRequest,
    Alternative,
    AlternativeEvaluation,
    DecisionRecord,
    Dictamen,
    VerdictEvidenceRef,
    VerdictRecord,
    VerdictSupersession,
    compute_output_hash,
)
from mnemora.advisor.ports import (
    AdvisorDecisionRepository,
    AdvisorProfileRepository,
    AdvisorVerdictEvidenceRepository,
    AdvisorVerdictRepository,
    DictamenGenerator,
)

__all__ = [
    "AdvisorDecisionRepository",
    "AdvisorDomainError",
    "AdvisorNotFoundError",
    "AdvisorProfileRepository",
    "AdvisorRequest",
    "AdvisorValidationError",
    "AdvisorVerdictEvidenceRepository",
    "AdvisorVerdictRepository",
    "Alternative",
    "AlternativeEvaluation",
    "AuthorityRequired",
    "Confidence",
    "DecisionOutcome",
    "DecisionRecord",
    "Dictamen",
    "DictamenGenerator",
    "EvidenceStance",
    "Impact",
    "InterventionLevel",
    "InvalidVerdictTransitionError",
    "VerdictEvidenceKind",
    "VerdictEvidenceRef",
    "VerdictRecord",
    "VerdictStatus",
    "VerdictSupersession",
    "compute_output_hash",
]
