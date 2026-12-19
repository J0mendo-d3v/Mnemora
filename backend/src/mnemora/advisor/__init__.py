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
    ProfileChangedError,
)
from mnemora.advisor.generator import RuleBasedDictamenGenerator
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
    AdvisorRepositories,
    AdvisorUnitOfWork,
    AdvisorVerdictEvidenceRepository,
    AdvisorVerdictRepository,
    DictamenGenerator,
)
from mnemora.advisor.service import AdvisorService, EvaluationResult

__all__ = [
    "AdvisorDecisionRepository",
    "AdvisorDomainError",
    "AdvisorNotFoundError",
    "AdvisorProfileRepository",
    "AdvisorRepositories",
    "AdvisorRequest",
    "AdvisorService",
    "AdvisorUnitOfWork",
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
    "EvaluationResult",
    "EvidenceStance",
    "Impact",
    "InterventionLevel",
    "InvalidVerdictTransitionError",
    "ProfileChangedError",
    "RuleBasedDictamenGenerator",
    "VerdictEvidenceKind",
    "VerdictEvidenceRef",
    "VerdictRecord",
    "VerdictStatus",
    "VerdictSupersession",
    "compute_output_hash",
]
