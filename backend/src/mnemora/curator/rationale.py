"""Turn marked code comments into reviewable rationale proposals (S9, S16)."""

from __future__ import annotations

from collections.abc import Sequence

import structlog

from mnemora.code_intel.extraction import ExtractedComment
from mnemora.curator.service import CuratorService
from mnemora.ingestion.sanitization import contains_secret_like
from mnemora.proposals.enums import ProposalOrigin
from mnemora.proposals.models import MAX_SUMMARY_CHARS, CreateOperation, MemoryProposal

logger = structlog.get_logger("mnemora.curator.rationale")

RATIONALE_ACTOR = "system:rationale"
MAX_COMMENTS_PER_FILE = 20


def rationale_summary(relative_path: str, qualified_name: str, marker: str) -> str:
    """Build the bounded proposal summary naming the anchored code location."""
    location = f"{relative_path} ({qualified_name})" if qualified_name else relative_path
    summary = f"Rationale comment ({marker}) in {location}"
    if len(summary) > MAX_SUMMARY_CHARS:
        return summary[: MAX_SUMMARY_CHARS - 3] + "..."
    return summary


class RationaleProposalSink:
    """Create idempotent Tier 3 rationale proposals for extracted comments."""

    def __init__(self, curator: CuratorService) -> None:
        self._curator = curator

    def _existing_keys(self, *, tenant_id: str, project_id: str) -> set[tuple[str, str, str]]:
        keys: set[tuple[str, str, str]] = set()
        for proposal in self._curator.list_proposals(
            tenant_id=tenant_id, project_id=project_id, status=None
        ):
            if proposal.origin is not ProposalOrigin.RATIONALE:
                continue
            for operation in proposal.operations:
                if isinstance(operation, CreateOperation) and operation.anchor_path is not None:
                    keys.add(
                        (
                            operation.anchor_path,
                            operation.anchor_qualified_name,
                            operation.content,
                        )
                    )
        return keys

    def record_comments(
        self,
        *,
        tenant_id: str,
        project_id: str,
        relative_path: str,
        file_sha256: str,
        comments: Sequence[ExtractedComment],
    ) -> tuple[MemoryProposal, ...]:
        """Store one proposal per new marked comment; unchanged comments replay."""
        if not comments:
            return ()
        if contains_secret_like(relative_path):
            return ()
        existing = self._existing_keys(tenant_id=tenant_id, project_id=project_id)
        created: list[MemoryProposal] = []
        for comment in comments[:MAX_COMMENTS_PER_FILE]:
            if contains_secret_like(comment.text) or contains_secret_like(comment.qualified_name):
                logger.info(
                    "rationale.comment_filtered",
                    tenant_id=tenant_id,
                    project_id=project_id,
                    path=relative_path,
                )
                continue
            key = (relative_path, comment.qualified_name, comment.text)
            if key in existing:
                continue
            operation = CreateOperation(
                op="create",
                content=comment.text,
                artifact_ref=relative_path,
                evidence_refs=(relative_path,),
                evidence_type="code_comment",
                actor=RATIONALE_ACTOR,
                session_id="code-index",
                harness="code-index",
                source_type="code_index",
                anchor_path=relative_path,
                anchor_qualified_name=comment.qualified_name,
                anchor_file_sha256=file_sha256,
            )
            proposal = self._curator.create_proposal(
                tenant_id=tenant_id,
                project_id=project_id,
                origin=ProposalOrigin.RATIONALE,
                summary=rationale_summary(relative_path, comment.qualified_name, comment.marker),
                actor=RATIONALE_ACTOR,
                operations=(operation,),
            )
            existing.add(key)
            created.append(proposal)
        return tuple(created)
