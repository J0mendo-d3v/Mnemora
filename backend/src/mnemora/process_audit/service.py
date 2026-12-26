"""Process auditor service: findings, warnings, pending register and rates (P1).

The service is deterministic and makes no model call and no network call. It
records findings idempotently by stable key, applies the settled-warnings rule
and the per-session warning budget, escalates repeated unresolved findings,
keeps the pending register with exponential backoff and a digest list, and
reads the per-rule measurement counts of S13.
"""

from __future__ import annotations

import hashlib
import re
from datetime import UTC, datetime, timedelta

from mnemora.process_audit.enums import (
    ActorKind,
    FindingClass,
    FindingSeverity,
    FindingStatus,
)
from mnemora.process_audit.errors import (
    ProcessAuditConflictError,
    ProcessAuditLimitError,
    ProcessAuditNotFoundError,
    ProcessAuditValidationError,
)
from mnemora.process_audit.lifecycle import validate_transition
from mnemora.process_audit.models import (
    BACKOFF_SCHEDULE_SECONDS,
    DEFAULT_PAGE_SIZE,
    ESCALATION_REPEAT_THRESHOLD,
    MAX_FINDINGS_PER_PROJECT,
    MAX_PAGE_SIZE,
    MAX_PENDING_DISPLAY_ITEMS,
    MAX_PENDING_UNCHANGED_REPEATS,
    MAX_WARNINGS_PER_SESSION,
    RULE_ID_PATTERN,
    SCOPE_ID_PATTERN,
    DisplaySelection,
    Finding,
    FindingInput,
    FindingPage,
    LifecycleEvent,
    PendingAddResult,
    PendingDisplay,
    PendingItem,
    PendingItemInput,
    RecordFindingResult,
    RuleStatsReport,
    TransitionInput,
    TransitionResult,
    ensure_utc,
    escalation_rule_id,
    stable_key_for,
)
from mnemora.process_audit.ports import ProcessAuditRepositories, ProcessAuditUnitOfWork

_SCOPE_ID = re.compile(SCOPE_ID_PATTERN)
_RULE_ID = re.compile(RULE_ID_PATTERN)
_REFERENCE = re.compile(r"^[A-Za-z0-9._:/#@-]{1,256}$")


def deterministic_id(prefix: str, *parts: str) -> str:
    """Return a deterministic bounded id derived from the scoped key parts."""
    digest = hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()
    return f"{prefix}-{digest[:32]}"


def _now(now: datetime | None) -> datetime:
    if now is None:
        return datetime.now(UTC)
    try:
        return ensure_utc(now, field="now")
    except ValueError as exc:
        raise ProcessAuditValidationError(str(exc)) from exc


def _require_scope(value: object, field: str) -> str:
    if not isinstance(value, str) or _SCOPE_ID.fullmatch(value) is None:
        raise ProcessAuditValidationError(f"{field} must be a bounded scope identifier")
    return value


def _require_text(value: object, field: str, *, maximum: int) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ProcessAuditValidationError(f"{field} must be a non-empty string")
    if len(value) > maximum:
        raise ProcessAuditLimitError(f"{field} must be at most {maximum} characters")
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ProcessAuditValidationError(f"{field} must not contain control characters")
    return value


def _require_reference(value: object, field: str, *, maximum: int) -> str:
    if not isinstance(value, str) or _REFERENCE.fullmatch(value) is None:
        raise ProcessAuditValidationError(f"{field} must be a bounded reference identifier")
    if len(value) > maximum:
        raise ProcessAuditLimitError(f"{field} must be at most {maximum} characters")
    return value


class ProcessAuditService:
    """Application service over the process auditor unit of work."""

    def __init__(self, *, unit_of_work: ProcessAuditUnitOfWork) -> None:
        self._unit_of_work = unit_of_work

    def record_finding(
        self, finding: FindingInput, *, now: datetime | None = None
    ) -> RecordFindingResult:
        """Record one finding idempotently by its stable key (S2, S10, S19)."""
        moment = _now(now)
        tenant_id = _require_scope(finding.tenant_id, "tenant_id")
        project_id = _require_scope(finding.project_id, "project_id")
        key = finding.stable_key
        with self._unit_of_work.transaction() as repos:
            existing = repos.audit.get_finding_by_key(
                tenant_id=tenant_id, project_id=project_id, stable_key=key
            )
            if existing is None:
                self._ensure_project_capacity(repos, tenant_id=tenant_id, project_id=project_id)
                record = self._new_finding(finding, moment=moment)
                repos.audit.insert_finding(record)
                return RecordFindingResult(finding=record, created=True, duplicate=False)
            if existing.status is FindingStatus.CORRECTED:
                reopened = existing.model_copy(
                    update={
                        "status": FindingStatus.OPEN,
                        "reverted": True,
                        "updated_at": moment,
                    }
                )
                repos.audit.update_finding(reopened)
                repos.audit.append_event(
                    tenant_id=tenant_id,
                    project_id=project_id,
                    event=LifecycleEvent.parse(
                        {
                            "finding_id": existing.finding_id,
                            "from_status": FindingStatus.CORRECTED,
                            "to_status": FindingStatus.OPEN,
                            "actor_kind": ActorKind.CHECK.value,
                            "reason": "revert: corrected finding observed again",
                            "evidence_ref": None,
                            "created_at": moment,
                        }
                    ),
                )
                return RecordFindingResult(
                    finding=reopened, created=False, duplicate=True, reverted=True
                )
            if existing.status in {FindingStatus.OPEN, FindingStatus.ACKNOWLEDGED}:
                repeat = existing.repeat_count + 1
                updated = existing.model_copy(update={"repeat_count": repeat, "updated_at": moment})
                repos.audit.update_finding(updated)
                escalation: Finding | None = None
                if repeat == ESCALATION_REPEAT_THRESHOLD:
                    escalation = self._create_escalation(
                        repos, existing, tenant_id=tenant_id, project_id=project_id, moment=moment
                    )
                return RecordFindingResult(
                    finding=updated,
                    created=False,
                    duplicate=True,
                    escalation=escalation,
                )
            return RecordFindingResult(finding=existing, created=False, duplicate=True)

    def transition_finding(
        self, request: TransitionInput, *, now: datetime | None = None
    ) -> TransitionResult:
        """Apply one legal lifecycle transition and append its event (S19)."""
        moment = _now(now)
        tenant_id = _require_scope(request.tenant_id, "tenant_id")
        project_id = _require_scope(request.project_id, "project_id")
        with self._unit_of_work.transaction() as repos:
            finding = repos.audit.get_finding(
                tenant_id=tenant_id, project_id=project_id, finding_id=request.finding_id
            )
            if finding is None:
                raise ProcessAuditNotFoundError("finding not found")
            validate_transition(
                finding_class=finding.finding_class,
                from_status=finding.status,
                to_status=request.status,
                actor_kind=request.actor_kind,
                reason=request.reason,
                evidence_ref=request.evidence_ref,
            )
            event = LifecycleEvent.parse(
                {
                    "finding_id": finding.finding_id,
                    "from_status": finding.status.value,
                    "to_status": request.status.value,
                    "actor_kind": request.actor_kind.value,
                    "reason": request.reason,
                    "evidence_ref": request.evidence_ref,
                    "created_at": moment,
                }
            )
            updated = finding.model_copy(update={"status": request.status, "updated_at": moment})
            repos.audit.update_finding(updated)
            repos.audit.append_event(tenant_id=tenant_id, project_id=project_id, event=event)
            return TransitionResult(finding=updated, event=event)

    def list_findings(
        self,
        *,
        tenant_id: str,
        project_id: str,
        status: FindingStatus | None = None,
        rule_id: str | None = None,
        severity: FindingSeverity | None = None,
        finding_class: FindingClass | None = None,
        finding_id: str | None = None,
        limit: int = DEFAULT_PAGE_SIZE,
    ) -> FindingPage:
        """Return one bounded, filtered page of findings scoped to a project."""
        scope_tenant = _require_scope(tenant_id, "tenant_id")
        scope_project = _require_scope(project_id, "project_id")
        if rule_id is not None and _RULE_ID.fullmatch(rule_id) is None:
            raise ProcessAuditValidationError("rule_id must be a bounded rule identifier")
        if finding_id is not None:
            _require_text(finding_id, "finding_id", maximum=128)
        if isinstance(limit, bool) or not isinstance(limit, int):
            raise ProcessAuditValidationError("limit must be an integer")
        if limit < 1:
            raise ProcessAuditValidationError("limit must be at least 1")
        if limit > MAX_PAGE_SIZE:
            raise ProcessAuditLimitError(f"limit must be at most {MAX_PAGE_SIZE}")
        with self._unit_of_work.read() as repos:
            return repos.audit.list_findings(
                tenant_id=scope_tenant,
                project_id=scope_project,
                status=status,
                rule_id=rule_id,
                severity=severity,
                finding_class=finding_class,
                finding_id=finding_id,
                limit=limit,
            )

    def select_findings_for_display(
        self,
        *,
        tenant_id: str,
        project_id: str,
        session_id: str,
        now: datetime | None = None,
        budget: int = MAX_WARNINGS_PER_SESSION,
    ) -> DisplaySelection:
        """Select warnings for a session under the settled and budget rules."""
        scope_tenant = _require_scope(tenant_id, "tenant_id")
        scope_project = _require_scope(project_id, "project_id")
        scope_session = _require_scope(session_id, "session_id")
        if isinstance(budget, bool) or not isinstance(budget, int):
            raise ProcessAuditValidationError("budget must be an integer")
        if budget < 1:
            raise ProcessAuditValidationError("budget must be at least 1")
        if budget > MAX_WARNINGS_PER_SESSION:
            raise ProcessAuditLimitError(f"budget must be at most {MAX_WARNINGS_PER_SESSION}")
        moment = _now(now)
        with self._unit_of_work.transaction() as repos:
            already_shown = repos.audit.session_shown_count(
                tenant_id=scope_tenant, project_id=scope_project, session_id=scope_session
            )
            remaining = max(budget - already_shown, 0)
            candidates, truncated = repos.audit.display_candidates(
                tenant_id=scope_tenant,
                project_id=scope_project,
                session_id=scope_session,
                now=moment,
                limit=MAX_PAGE_SIZE,
            )
            shown = candidates[:remaining]
            digest = candidates[remaining:]
            if shown:
                repos.audit.mark_shown(
                    tenant_id=scope_tenant,
                    project_id=scope_project,
                    session_id=scope_session,
                    finding_ids=tuple(item.finding_id for item in shown),
                    now=moment,
                )
                shown = tuple(
                    item.model_copy(
                        update={
                            "shown_count": item.shown_count + 1,
                            "last_shown_at": moment,
                        }
                    )
                    for item in shown
                )
            return DisplaySelection(
                session_id=scope_session,
                shown=shown,
                digest=digest,
                budget_remaining=remaining - len(shown),
                truncated=truncated,
            )

    def add_pending_item(
        self, item: PendingItemInput, *, now: datetime | None = None
    ) -> PendingAddResult:
        """Add one pending register item idempotently by its key (S9)."""
        moment = _now(now)
        tenant_id = _require_scope(item.tenant_id, "tenant_id")
        project_id = _require_scope(item.project_id, "project_id")
        opened_at = moment if item.opened_at is None else item.opened_at
        with self._unit_of_work.transaction() as repos:
            existing = repos.audit.get_pending_by_key(
                tenant_id=tenant_id, project_id=project_id, item_key=item.key
            )
            if existing is not None:
                return PendingAddResult(item=existing, created=False)
            pending = PendingItem.parse(
                {
                    "tenant_id": tenant_id,
                    "project_id": project_id,
                    "pending_id": deterministic_id("pp", tenant_id, project_id, item.key),
                    "item_key": item.key,
                    "title": item.title,
                    "source": item.source,
                    "opened_at": opened_at,
                    "last_shown_at": None,
                    "backoff_stage": 0,
                    "closed_at": None,
                    "closure_ref": None,
                    "waived_by": None,
                    "waiver_reason": None,
                }
            )
            repos.audit.insert_pending(pending)
            return PendingAddResult(item=pending, created=True)

    def close_pending_item(
        self,
        *,
        tenant_id: str,
        project_id: str,
        pending_id: str,
        closure_ref: str,
        now: datetime | None = None,
    ) -> PendingItem:
        """Close one open pending item citing a commit or a record (S9)."""
        scope_tenant = _require_scope(tenant_id, "tenant_id")
        scope_project = _require_scope(project_id, "project_id")
        scope_pending = _require_text(pending_id, "pending_id", maximum=128)
        reference = _require_reference(closure_ref, "closure_ref", maximum=256)
        moment = _now(now)
        with self._unit_of_work.transaction() as repos:
            item = self._load_open_pending(
                repos,
                tenant_id=scope_tenant,
                project_id=scope_project,
                pending_id=scope_pending,
            )
            closed = item.model_copy(update={"closed_at": moment, "closure_ref": reference})
            repos.audit.update_pending(closed)
            return closed

    def waive_pending_item(
        self,
        *,
        tenant_id: str,
        project_id: str,
        pending_id: str,
        waived_by: str,
        waiver_reason: str,
        now: datetime | None = None,
    ) -> PendingItem:
        """Waive one open pending item by a person, with a reason (S9)."""
        scope_tenant = _require_scope(tenant_id, "tenant_id")
        scope_project = _require_scope(project_id, "project_id")
        scope_pending = _require_text(pending_id, "pending_id", maximum=128)
        waver = _require_text(waived_by, "waived_by", maximum=128)
        reason = _require_text(waiver_reason, "waiver_reason", maximum=500)
        moment = _now(now)
        with self._unit_of_work.transaction() as repos:
            item = self._load_open_pending(
                repos,
                tenant_id=scope_tenant,
                project_id=scope_project,
                pending_id=scope_pending,
            )
            waived = item.model_copy(
                update={
                    "closed_at": moment,
                    "waived_by": waver,
                    "waiver_reason": reason,
                }
            )
            repos.audit.update_pending(waived)
            return waived

    def due_pending(
        self,
        *,
        tenant_id: str,
        project_id: str,
        now: datetime | None = None,
    ) -> PendingDisplay:
        """Return pending items due for display and the digest of the rest (S9)."""
        scope_tenant = _require_scope(tenant_id, "tenant_id")
        scope_project = _require_scope(project_id, "project_id")
        moment = _now(now)
        with self._unit_of_work.read() as repos:
            open_items = repos.audit.list_open_pending(
                tenant_id=scope_tenant, project_id=scope_project
            )
        due: list[PendingItem] = []
        digest: list[PendingItem] = []
        for item in open_items:
            if item.backoff_stage >= MAX_PENDING_UNCHANGED_REPEATS:
                digest.append(item)
            elif _pending_is_due(item, moment):
                due.append(item)
        display = due[:MAX_PENDING_DISPLAY_ITEMS]
        digest = due[MAX_PENDING_DISPLAY_ITEMS:] + digest
        digest.sort(key=lambda item: (item.opened_at, item.pending_id))
        return PendingDisplay(due=tuple(display), digest=tuple(digest), truncated=False)

    def mark_pending_shown(
        self,
        *,
        tenant_id: str,
        project_id: str,
        pending_id: str,
        now: datetime | None = None,
    ) -> PendingItem:
        """Record one display of a pending item and advance its backoff stage."""
        scope_tenant = _require_scope(tenant_id, "tenant_id")
        scope_project = _require_scope(project_id, "project_id")
        scope_pending = _require_text(pending_id, "pending_id", maximum=128)
        moment = _now(now)
        with self._unit_of_work.transaction() as repos:
            item = self._load_open_pending(
                repos,
                tenant_id=scope_tenant,
                project_id=scope_project,
                pending_id=scope_pending,
            )
            stage = min(item.backoff_stage + 1, MAX_PENDING_UNCHANGED_REPEATS)
            shown = item.model_copy(update={"last_shown_at": moment, "backoff_stage": stage})
            repos.audit.update_pending(shown)
            return shown

    def rule_stats(
        self,
        *,
        tenant_id: str,
        project_id: str,
        rule_id: str | None = None,
    ) -> RuleStatsReport:
        """Return per-rule measurement counts for one project scope (S13)."""
        scope_tenant = _require_scope(tenant_id, "tenant_id")
        scope_project = _require_scope(project_id, "project_id")
        if rule_id is not None and _RULE_ID.fullmatch(rule_id) is None:
            raise ProcessAuditValidationError("rule_id must be a bounded rule identifier")
        with self._unit_of_work.read() as repos:
            stats = repos.audit.rule_stats(
                tenant_id=scope_tenant, project_id=scope_project, rule_id=rule_id
            )
        return RuleStatsReport(project_id=scope_project, rules=stats)

    def _load_open_pending(
        self,
        repos: ProcessAuditRepositories,
        *,
        tenant_id: str,
        project_id: str,
        pending_id: str,
    ) -> PendingItem:
        item = repos.audit.get_pending(
            tenant_id=tenant_id, project_id=project_id, pending_id=pending_id
        )
        if item is None:
            raise ProcessAuditNotFoundError("pending item not found")
        if not item.is_open:
            raise ProcessAuditConflictError("pending item is already closed or waived")
        return item

    def _ensure_project_capacity(
        self,
        repos: ProcessAuditRepositories,
        *,
        tenant_id: str,
        project_id: str,
    ) -> None:
        count = repos.audit.count_findings(tenant_id=tenant_id, project_id=project_id)
        while count >= MAX_FINDINGS_PER_PROJECT:
            evicted = repos.audit.evict_oldest_expired(tenant_id=tenant_id, project_id=project_id)
            if evicted is None:
                raise ProcessAuditLimitError(
                    f"project finding cap {MAX_FINDINGS_PER_PROJECT} reached "
                    "with no expired finding to evict"
                )
            count -= 1

    def _new_finding(self, finding: FindingInput, *, moment: datetime) -> Finding:
        key = finding.stable_key
        return Finding.parse(
            {
                "tenant_id": finding.tenant_id,
                "project_id": finding.project_id,
                "finding_id": deterministic_id("pf", finding.tenant_id, finding.project_id, key),
                "rule_id": finding.rule_id,
                "location": finding.location,
                "stable_key": key,
                "severity": finding.severity,
                "confidence": finding.confidence,
                "finding_class": finding.finding_class,
                "specification_ids": list(finding.specification_ids),
                "evidence_refs": [ref.model_dump(mode="json") for ref in finding.evidence_refs],
                "status": FindingStatus.OPEN,
                "shown_count": 0,
                "repeat_count": 0,
                "reverted": False,
                "last_shown_at": None,
                "created_at": moment,
                "updated_at": moment,
                "expires_at": finding.expires_at,
            }
        )

    def _create_escalation(
        self,
        repos: ProcessAuditRepositories,
        original: Finding,
        *,
        tenant_id: str,
        project_id: str,
        moment: datetime,
    ) -> Finding:
        rule_id = escalation_rule_id(original.rule_id, original.location)
        key = stable_key_for(rule_id, original.location)
        existing = repos.audit.get_finding_by_key(
            tenant_id=tenant_id, project_id=project_id, stable_key=key
        )
        if existing is not None:
            return existing
        self._ensure_project_capacity(repos, tenant_id=tenant_id, project_id=project_id)
        escalation = Finding.parse(
            {
                "tenant_id": tenant_id,
                "project_id": project_id,
                "finding_id": deterministic_id("pf", tenant_id, project_id, key),
                "rule_id": rule_id,
                "location": original.location,
                "stable_key": key,
                "severity": original.severity,
                "confidence": original.confidence,
                "finding_class": original.finding_class,
                "specification_ids": list(original.specification_ids),
                "evidence_refs": [ref.model_dump(mode="json") for ref in original.evidence_refs],
                "status": FindingStatus.OPEN,
                "shown_count": 0,
                "repeat_count": 0,
                "reverted": False,
                "last_shown_at": None,
                "created_at": moment,
                "updated_at": moment,
                "expires_at": original.expires_at,
            }
        )
        repos.audit.insert_finding(escalation)
        return escalation


def _pending_is_due(item: PendingItem, moment: datetime) -> bool:
    if item.last_shown_at is None:
        return True
    index = min(max(item.backoff_stage - 1, 0), len(BACKOFF_SCHEDULE_SECONDS) - 1)
    delay = timedelta(seconds=BACKOFF_SCHEDULE_SECONDS[index])
    return moment >= item.last_shown_at + delay


__all__ = ["ProcessAuditService", "deterministic_id"]
