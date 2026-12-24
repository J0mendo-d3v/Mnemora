"""Deterministic rule-based dictamen generator (S6, S7; D1, D5).

No language model, network or private reasoning chain is involved: the
dictamen carries only the structured S7 fields plus traceability.
"""

from __future__ import annotations

from mnemora.advisor import rules
from mnemora.advisor.enums import AuthorityRequired
from mnemora.advisor.models import AdvisorRequest, Dictamen
from mnemora.config.pip import ProjectProfile
from mnemora.context_engine.models import ContextPackage


class RuleBasedDictamenGenerator:
    """Builds an explainable dictamen purely from its three inputs."""

    generator_id: str = rules.GENERATOR_ID
    generator_version: str = rules.GENERATOR_VERSION

    def generate(
        self,
        request: AdvisorRequest,
        context_package: ContextPackage,
        profile: ProjectProfile,
    ) -> Dictamen:
        validated = rules.revalidate_request(request)
        resolved = rules.citation_ids(context_package)
        evaluations = [
            rules.evaluate_alternative(alternative, context_package, resolved)
            for alternative in validated.alternatives
        ]
        ranking = rules.rank_alternatives(evaluations)
        leader = ranking[0] if ranking else None
        runner = ranking[1] if len(ranking) > 1 else None
        has_margin = rules.margin_satisfied(leader, runner)
        has_support = leader is not None and bool(leader.active_supporting_refs)
        recommended = leader is not None and has_support and has_margin
        missing = rules.missing_evidence_kinds(
            validated, context_package, leader, has_margin=has_margin
        )
        objection = rules.objection_raised(leader) or any(entry.vetoed for entry in evaluations)
        level = rules.decide_intervention(validated.impact, objection=objection)
        block_recommended = validated.impact in rules.BLOCK_RECOMMENDED_IMPACTS and objection
        confidence = rules.decide_confidence(
            leader, recommended=recommended, package=context_package
        )
        recommendation = rules.build_recommendation(
            leader,
            has_alternatives=bool(validated.alternatives),
            recommended=recommended,
            missing=missing,
            block_recommended=block_recommended,
        )
        return Dictamen.parse(
            {
                "question": validated.question,
                "context_and_constraints": rules.summarize_context(context_package, resolved),
                "alternatives_considered": tuple(entry.evaluation for entry in evaluations),
                "evidence_and_sources": rules.evidence_and_sources_lines(context_package, resolved),
                "evaluation_and_risks": rules.evaluation_summary(evaluations, context_package),
                "recommendation": recommendation,
                "confidence": confidence,
                "authority_required": AuthorityRequired.USER,
                "intervention_level": level,
                "pip_version": profile.profile_version,
                "effective_config": rules.effective_config(profile),
                "context_hash": context_package.context_hash,
                "generator_id": self.generator_id,
                "generator_version": self.generator_version,
            }
        )
