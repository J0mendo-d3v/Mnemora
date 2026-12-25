"""Deterministic reuse-rule proposals anchored to entry files and symbols (S5).

A reuse rule ("reuse this loader for X") is a memory of kind `convention`
anchored to an entry file (and an optional symbol), created only through the
proposals path. This module owns the pure validation, the bounded text fields
and the anchor lookup port used by the Curator service; nothing here writes
storage.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from mnemora.code_intel.paths import validate_relative_path
from mnemora.ingestion.sanitization import contains_secret_like
from mnemora.ingestion.trust import source_trust_for_channel
from mnemora.memory.enums import IngestionChannel, SourceTrust
from mnemora.proposals.enums import ProposalOrigin
from mnemora.proposals.errors import ProposalValidationError
from mnemora.proposals.models import MAX_SUMMARY_CHARS

MAX_REUSE_DOMAIN_CHARS = 64
MAX_REUSE_ENTRY_PATH_CHARS = 512
MAX_REUSE_SYMBOL_CHARS = 512
MAX_REUSE_GUIDANCE_CHARS = 500
REUSE_RULE_SOURCE_TYPE = "reuse_rule"
REUSE_RULE_EVIDENCE_TYPE = "reuse_rule"


@dataclass(frozen=True, slots=True)
class ReuseAnchorFacts:
    """What the indexed code of one project says about a reuse-rule anchor."""

    project_found: bool = False
    file_sha256: str | None = None
    symbol_found: bool | None = None


class ReuseAnchorIndex(Protocol):
    """Read-only lookup of the indexed file hash and symbol of one anchor."""

    def resolve(
        self,
        *,
        tenant_id: str,
        project_id: str,
        entry_path: str,
        qualified_name: str,
    ) -> ReuseAnchorFacts: ...


@dataclass(frozen=True, slots=True)
class ReuseRuleInput:
    """Validated, bounded reuse-rule fields ready to anchor."""

    tenant_id: str
    project_id: str
    domain_label: str
    entry_path: str
    symbol: str
    guidance: str
    actor: str


def _clean(value: object, *, field: str, max_chars: int, required: bool) -> str:
    if value is None:
        if required:
            raise ProposalValidationError(f"{field} is required")
        return ""
    if not isinstance(value, str):
        raise ProposalValidationError(f"{field} must be a string")
    stripped = value.strip()
    if required and not stripped:
        raise ProposalValidationError(f"{field} must not be blank")
    if len(stripped) > max_chars:
        raise ProposalValidationError(f"{field} must be at most {max_chars} characters")
    if "\x00" in stripped:
        raise ProposalValidationError(f"{field} must not contain NUL bytes")
    if contains_secret_like(stripped):
        raise ProposalValidationError(f"{field} must not contain credential-like content")
    return stripped


def validate_reuse_rule_input(
    *,
    tenant_id: str,
    project_id: str,
    domain_label: str,
    entry_path: str,
    symbol: str | None,
    guidance: str,
    actor: str,
) -> ReuseRuleInput:
    """Validate and normalize every reuse-rule field, rejecting secrets and bad paths."""
    clean_tenant = _clean(tenant_id, field="tenant_id", max_chars=200, required=True)
    clean_project = _clean(project_id, field="project_id", max_chars=200, required=True)
    clean_domain = _clean(
        domain_label, field="domain_label", max_chars=MAX_REUSE_DOMAIN_CHARS, required=True
    )
    raw_path = _clean(
        entry_path, field="entry_path", max_chars=MAX_REUSE_ENTRY_PATH_CHARS, required=True
    )
    try:
        clean_path = validate_relative_path(raw_path)
    except ValueError as exc:
        raise ProposalValidationError(f"invalid entry_path: {exc}") from exc
    if symbol is None:
        clean_symbol = ""
    else:
        clean_symbol = _clean(
            symbol, field="symbol", max_chars=MAX_REUSE_SYMBOL_CHARS, required=True
        )
    clean_guidance = _clean(
        guidance, field="guidance", max_chars=MAX_REUSE_GUIDANCE_CHARS, required=True
    )
    clean_actor = _clean(actor, field="actor", max_chars=128, required=True)
    return ReuseRuleInput(
        tenant_id=clean_tenant,
        project_id=clean_project,
        domain_label=clean_domain,
        entry_path=clean_path,
        symbol=clean_symbol,
        guidance=clean_guidance,
        actor=clean_actor,
    )


def reuse_rule_content(entry_path: str, symbol: str, domain_label: str, guidance: str) -> str:
    """Compose the bounded convention text naming what to reuse for which domain."""
    if symbol:
        return f"Reuse {symbol} in {entry_path} for {domain_label}: {guidance}"
    return f"Reuse {entry_path} for {domain_label}: {guidance}"


def reuse_rule_summary(domain_label: str, entry_path: str, symbol: str) -> str:
    """Build the bounded proposal summary naming the anchored code location."""
    if symbol:
        summary = f"Reuse rule for {domain_label}: {symbol} in {entry_path}"
    else:
        summary = f"Reuse rule for {domain_label}: {entry_path}"
    if len(summary) > MAX_SUMMARY_CHARS:
        return summary[: MAX_SUMMARY_CHARS - 3] + "..."
    return summary


def reuse_rule_origin(channel: IngestionChannel | str | None) -> ProposalOrigin:
    """Map the server ingestion channel to a human or agent proposal origin."""
    trust = source_trust_for_channel(channel)
    return ProposalOrigin.HUMAN if trust is SourceTrust.USER else ProposalOrigin.AGENT


__all__ = [
    "MAX_REUSE_DOMAIN_CHARS",
    "MAX_REUSE_ENTRY_PATH_CHARS",
    "MAX_REUSE_GUIDANCE_CHARS",
    "MAX_REUSE_SYMBOL_CHARS",
    "REUSE_RULE_EVIDENCE_TYPE",
    "REUSE_RULE_SOURCE_TYPE",
    "ReuseAnchorFacts",
    "ReuseAnchorIndex",
    "ReuseRuleInput",
    "reuse_rule_content",
    "reuse_rule_origin",
    "reuse_rule_summary",
    "validate_reuse_rule_input",
]
