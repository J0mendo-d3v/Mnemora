"""Ports for the advisor context (D1, D2, D6)."""

from collections.abc import Sequence
from contextlib import AbstractContextManager
from typing import Protocol

from mnemora.advisor.enums import VerdictStatus
from mnemora.advisor.models import (
    AdvisorRequest,
    DecisionRecord,
    Dictamen,
    VerdictEvidenceRef,
    VerdictRecord,
    VerdictSupersession,
)
from mnemora.audit.ports import AuditEventRepository
from mnemora.config.pip import ProjectProfile
from mnemora.context_engine import ContextPackage

MAX_VERDICT_LIST_OFFSET = 10_000


class DictamenGenerator(Protocol):
    """Generates a deterministic, evidence-based dictamen (D1)."""

    def generate(
        self,
        request: AdvisorRequest,
        context_package: ContextPackage,
        profile: ProjectProfile,
    ) -> Dictamen: ...


class AdvisorProfileRepository(Protocol):
    """Persistence port for per-project PIP configurations (D6)."""

    def get(self, tenant_id: str, project_id: str) -> ProjectProfile | None: ...

    def upsert(self, profile: ProjectProfile) -> ProjectProfile: ...


class AdvisorVerdictRepository(Protocol):
    """Persistence port for verdict records (D6)."""

    def add(self, verdict: VerdictRecord) -> None: ...

    def add_verdict_with_evidence(
        self, verdict: VerdictRecord, refs: Sequence[VerdictEvidenceRef]
    ) -> None: ...

    def supersede(
        self,
        old_verdict_id: str,
        new_verdict_id: str,
        *,
        tenant_id: str,
        project_id: str,
    ) -> VerdictSupersession: ...

    def get(self, verdict_id: str, *, tenant_id: str, project_id: str) -> VerdictRecord | None: ...

    def list_for_project(
        self,
        *,
        tenant_id: str,
        project_id: str,
        status: VerdictStatus | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[VerdictRecord, ...]: ...

    def count_for_project(
        self,
        *,
        tenant_id: str,
        project_id: str,
        status: VerdictStatus | None = None,
    ) -> int: ...

    def list_by_project(
        self, *, tenant_id: str, project_id: str, limit: int = 20, offset: int = 0
    ) -> tuple[VerdictRecord, ...]: ...


class AdvisorVerdictEvidenceRepository(Protocol):
    """Persistence port for verdict evidence traceability rows (D6).

    ``add_many`` assigns positions deterministically from list order when a
    reference omits ``position`` and validates explicit uniqueness.
    """

    def add_many(
        self,
        tenant_id: str,
        project_id: str,
        verdict_id: str,
        refs: Sequence[VerdictEvidenceRef],
    ) -> None: ...

    def list_for_verdict(
        self, verdict_id: str, *, tenant_id: str, project_id: str
    ) -> tuple[VerdictEvidenceRef, ...]: ...


class AdvisorDecisionRepository(Protocol):
    """Append-only persistence port for human decisions on verdicts (D6)."""

    def append(self, decision: DecisionRecord) -> DecisionRecord: ...

    def list_for_verdict(
        self, verdict_id: str, *, tenant_id: str, project_id: str
    ) -> tuple[DecisionRecord, ...]: ...


class AdvisorRepositories(Protocol):
    """Repositories bound to one advisor unit-of-work transaction (D6).

    Only advisor and audit repositories exist here: the Advisor never reaches
    memory, code or ingestion write ports (S8; D2).
    """

    @property
    def verdicts(self) -> AdvisorVerdictRepository: ...

    @property
    def decisions(self) -> AdvisorDecisionRepository: ...

    @property
    def audit(self) -> AuditEventRepository: ...

    @property
    def profiles(self) -> AdvisorProfileRepository: ...


class AdvisorUnitOfWork(Protocol):
    """Opens read and write scopes and binds advisor repositories (D6)."""

    def read(self) -> AbstractContextManager[AdvisorRepositories]: ...

    def transaction(self) -> AbstractContextManager[AdvisorRepositories]: ...
