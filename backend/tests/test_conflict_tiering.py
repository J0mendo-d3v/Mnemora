"""S7 relation proposals always fail closed to Tier 3."""

from __future__ import annotations

from mnemora.memory.enums import MemoryKind, SourceTrust
from mnemora.proposals.enums import ProposalTier
from mnemora.proposals.models import MergeOperation, MergeSource, SupersedeOperation
from mnemora.proposals.tiering import TierEvidence, TierMemory, classify_proposal_tier

NOW = "2026-01-02T03:04:05+00:00"


def test_relation_merge_and_supersede_operations_are_always_tier_3() -> None:
    memories = {
        "older": TierMemory(memory_id="older", kind=MemoryKind.FACT, source_trust=SourceTrust.USER),
        "newer": TierMemory(
            memory_id="newer", kind=MemoryKind.FACT, source_trust=SourceTrust.AGENT
        ),
    }
    evidence = [
        TierEvidence(memory_id="older", source_trust=SourceTrust.USER, origin="s1"),
        TierEvidence(memory_id="newer", source_trust=SourceTrust.AGENT, origin="s2"),
    ]
    operations = [
        MergeOperation(
            op="merge",
            memory_id="newer",
            version_id="newer-v1",
            sources=(MergeSource(memory_id="older", version_id="older-v1"),),
            reason="possible relation (same, replaces, or different); suggested: same",
        ),
        SupersedeOperation(
            op="supersede",
            memory_id="older",
            version_id="older-v1",
            content="replacement content",
            since=NOW,
            reason="possible relation (same, replaces, or different); suggested: replaces",
            replacement_memory_id="newer",
            replacement_version_id="newer-v1",
        ),
    ]

    for operation in operations:
        assert (
            classify_proposal_tier(
                (operation,),
                evidence=evidence,
                memories=memories,
            )
            is ProposalTier.TIER_3
        )
