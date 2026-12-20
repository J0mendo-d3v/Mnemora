"""Advisor service: evaluate requests and record human decisions (S6-S9; D5-D7).

The service is deterministic and never calls an external model. Evaluation
reads the profile, builds context and generates the dictamen outside any write
lock, then opens the write transaction only for persistence and audit.
"""

from __future__ import annotations

from pydantic import ConfigDict

from mnemora.advisor import rules
from mnemora.advisor.enums import DecisionOutcome
from mnemora.advisor.errors import AdvisorValidationError, ProfileChangedError
from mnemora.advisor.models import (
    AdvisorModel,
    AdvisorRequest,
    DecisionRecord,
    Dictamen,
    VerdictEvidenceRef,
    VerdictRecord,
    compute_output_hash,
)
from mnemora.advisor.ports import AdvisorRepositories, AdvisorUnitOfWork, DictamenGenerator
from mnemora.audit.models import AuditEvent
from mnemora.config.pip import ProjectProfile
from mnemora.context_engine.models import ContextPackage, ContextRequest
from mnemora.context_engine.ports import ContextBuilder

REASON_MAX_LENGTH = rules.REASON_MAX_LENGTH
EVALUATE_ACTION = "advisor.evaluate"
DECISION_ACTION = "advisor.decision"
VERDICT_SUBJECT_TYPE = "advisor_verdict"


class EvaluationResult(AdvisorModel):
    """One persisted verdict plus the evidence rows traceable to it."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    verdict: VerdictRecord
    evidence_refs: tuple[VerdictEvidenceRef, ...] = ()


def _require_text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise AdvisorValidationError(f"{field} must be a non-empty string")
    return value


def _coerce_outcome(outcome: object) -> DecisionOutcome:
    message = f"decision outcome must be ACCEPT or REJECT, got {outcome!r}"
    if isinstance(outcome, DecisionOutcome):
        return outcome
    if isinstance(outcome, str):
        try:
            return DecisionOutcome(outcome)
        except ValueError as exc:
            raise AdvisorValidationError(message) from exc
    raise AdvisorValidationError(message)


def _validate_reason(reason: object) -> str:
    if not isinstance(reason, str):
        raise AdvisorValidationError("decision reason must be a string")
    if len(reason) > REASON_MAX_LENGTH:
        raise AdvisorValidationError(
            f"decision reason must be at most {REASON_MAX_LENGTH} characters"
        )
    return reason


class AdvisorService:
    """Orchestrates context building, dictamen generation and persistence."""

    def __init__(
        self,
        *,
        unit_of_work: AdvisorUnitOfWork,
        context_builder: ContextBuilder,
        generator: DictamenGenerator,
    ) -> None:
        self._unit_of_work = unit_of_work
        self._context_builder = context_builder
        self._generator = generator

    def evaluate(self, request: AdvisorRequest) -> EvaluationResult:
        """Build context and dictamen outside the write lock, then persist.

        Raises ProfileChangedError when the stored profile differs at write time;
        callers may retry once.
        """
        validated = rules.revalidate_request(request)
        with self._unit_of_work.read() as repos:
            profile = self._profile_for(repos, validated)
        rules.ensure_profile_allowed(profile)
        package = self._context_builder.build(self._context_request(validated, profile))
        dictamen = self._generator.generate(validated, package, profile)
        resolved = rules.citation_ids(package)
        refs = rules.evidence_refs_for(package, dictamen, resolved)
        verdict = self._verdict(validated, dictamen)
        with self._unit_of_work.transaction() as repos:
            current = self._profile_for(repos, validated)
            if current != profile:
                raise ProfileChangedError(
                    f"profile for tenant {validated.tenant_id!r} project "
                    f"{validated.project_id!r} changed from version "
                    f"{profile.profile_version} to {current.profile_version}"
                )
            repos.verdicts.add_verdict_with_evidence(verdict, refs)
            repos.audit.append(self._evaluation_event(validated, verdict, package, refs))
            return EvaluationResult(verdict=verdict, evidence_refs=refs)

    def record_decision(
        self,
        verdict_id: str,
        outcome: DecisionOutcome,
        reason: str,
        decided_by: str,
        *,
        tenant_id: str,
        project_id: str,
    ) -> DecisionRecord:
        """Append the human decision and transition the PROPOSED verdict atomically."""
        validated_outcome = _coerce_outcome(outcome)
        validated_reason = _validate_reason(reason)
        validated_actor = _require_text(decided_by, "decided_by")
        validated_verdict = _require_text(verdict_id, "verdict_id")
        validated_tenant = _require_text(tenant_id, "tenant_id")
        validated_project = _require_text(project_id, "project_id")
        with self._unit_of_work.transaction() as repos:
            decision = repos.decisions.append(
                DecisionRecord.parse(
                    {
                        "tenant_id": validated_tenant,
                        "project_id": validated_project,
                        "verdict_id": validated_verdict,
                        "decided_by": validated_actor,
                        "outcome": validated_outcome,
                        "reason": validated_reason,
                    }
                )
            )
            repos.audit.append(self._decision_event(decision))
            return decision

    def _profile_for(self, repos: AdvisorRepositories, request: AdvisorRequest) -> ProjectProfile:
        stored = repos.profiles.get(request.tenant_id, request.project_id)
        if stored is not None:
            return stored
        return rules.default_profile(request.tenant_id, request.project_id)

    def _context_request(self, request: AdvisorRequest, profile: ProjectProfile) -> ContextRequest:
        return ContextRequest(
            tenant_id=request.tenant_id,
            project_id=request.project_id,
            query=request.question,
            channels=profile.channels,
            budget_bytes=min(request.context_budget_bytes, profile.context_budget_bytes),
            state_filter=profile.default_state_filter,
        )

    def _verdict(self, request: AdvisorRequest, dictamen: Dictamen) -> VerdictRecord:
        return VerdictRecord.parse(
            {
                "tenant_id": request.tenant_id,
                "project_id": request.project_id,
                "question": request.question,
                "impact": request.impact,
                "confidence": dictamen.confidence,
                "intervention_level": dictamen.intervention_level,
                "dictamen": dictamen,
                "context_hash": dictamen.context_hash,
                "pip_version": dictamen.pip_version,
                "effective_config": dictamen.effective_config,
                "generator_id": dictamen.generator_id,
                "generator_version": dictamen.generator_version,
                "output_hash": compute_output_hash(dictamen),
            }
        )

    def _evaluation_event(
        self,
        request: AdvisorRequest,
        verdict: VerdictRecord,
        package: ContextPackage,
        refs: tuple[VerdictEvidenceRef, ...],
    ) -> AuditEvent:
        item_count = sum(len(items) for items in package.items_by_section.values())
        return AuditEvent.parse(
            {
                "tenant_id": verdict.tenant_id,
                "project_id": verdict.project_id,
                "actor": rules.ADVISOR_ACTOR,
                "action": EVALUATE_ACTION,
                "subject_type": VERDICT_SUBJECT_TYPE,
                "subject_id": verdict.id,
                "payload": {
                    "verdict_id": verdict.id,
                    "question_sha256": rules.sha256_text(verdict.question),
                    "question_length": len(verdict.question),
                    "context_hash": verdict.context_hash,
                    "output_hash": verdict.output_hash,
                    "pip_version": verdict.pip_version,
                    "generator_id": verdict.generator_id,
                    "generator_version": verdict.generator_version,
                    "confidence": verdict.confidence.value,
                    "intervention_level": verdict.intervention_level.value,
                    "impact": verdict.impact.value,
                    "alternative_count": len(request.alternatives),
                    "context_item_count": item_count,
                    "evidence_count": len(refs),
                },
            }
        )

    def _decision_event(self, decision: DecisionRecord) -> AuditEvent:
        return AuditEvent.parse(
            {
                "tenant_id": decision.tenant_id,
                "project_id": decision.project_id,
                "actor": decision.decided_by,
                "action": DECISION_ACTION,
                "subject_type": VERDICT_SUBJECT_TYPE,
                "subject_id": decision.verdict_id,
                "payload": {
                    "verdict_id": decision.verdict_id,
                    "decision_id": decision.id,
                    "outcome": decision.outcome.value,
                    "decided_by": decision.decided_by,
                    "reason_length": len(decision.reason),
                    "reason_sha256": rules.sha256_text(decision.reason),
                },
            }
        )
