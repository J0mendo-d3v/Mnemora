"""Export deterministic OpenAPI and JSON Schema artifacts for the public contracts.

Run with `uv run python -m mnemora.contracts.export` to refresh `contracts/`, or
with `--check` to fail when the committed files drift from the generated output.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from mnemora.api import create_app
from mnemora.api.advisor_schemas import (
    AdvisorEvaluateRequest,
    AdvisorEvaluateResponse,
    ContextBuildRequest,
    ContextBuildResponse,
    DecisionRequest,
    DecisionResponse,
    ProfileResponse,
    ProfileUpdateRequest,
    VerdictListResponse,
    VerdictResponseModel,
)
from mnemora.api.capture_schemas import (
    CaptureEventsRequest,
    CaptureEventsResponse,
    CaptureSessionListResponse,
    CaptureSnapshotResponse,
)
from mnemora.api.code_schemas import (
    CodeEvidenceValidateRequest,
    CodeEvidenceValidationModel,
    CodeExploreRequest,
    CodeExploreResponseModel,
    CodeGraphResponseModel,
    CodeGuideRequest,
    CodeGuideResponseModel,
    CodeImpactResponseModel,
    CodeIndexRunResponseModel,
    CodeProjectRegistrationRequest,
    CodeProjectResponseModel,
    CodeSearchResponseModel,
    CodeStatusResponseModel,
    CodeSymbolResponseModel,
)
from mnemora.api.console_schemas import (
    ConsoleEvaluationResponse,
    ConsoleMemoryListResponse,
    ConsoleOverviewResponse,
    ConsoleProjectIndexResponse,
    ConsoleProjectListResponse,
)
from mnemora.api.process_audit_schemas import (
    AddPendingRequest,
    AddPendingResponse,
    ClosePendingRequest,
    FindingListResponse,
    FindingResponse,
    LifecycleEventResponse,
    PendingDueResponse,
    PendingItemResponse,
    RecordFindingRequest,
    RecordFindingResponse,
    RuleStatResponse,
    RuleStatsResponse,
    TransitionFindingRequest,
    TransitionFindingResponse,
    WaivePendingRequest,
)
from mnemora.api.proposal_schemas import (
    CuratorModelDraftRequest,
    CuratorModelDraftResponse,
    CuratorModelRequestRequest,
    CuratorModelRequestResponse,
    ProposalCreateRequest,
    ProposalDecisionRequest,
    ProposalDecisionResponse,
    ProposalListResponse,
    ProposalRejectRequest,
    ProposalResponse,
    ProposalUndoRequest,
    ReflectRequest,
    ReflectResponse,
    RelationDetectionRequest,
    RelationDetectionResponse,
    ReuseRuleCreateRequest,
    Tier2ConfigResponse,
    Tier2ConfigUpdateRequest,
)
from mnemora.api.routers.ready import NotReadyResponse, ReadyResponse
from mnemora.api.schemas import (
    ErrorResponse,
    MemoryApprovalRequest,
    MemoryApprovalResponse,
    MemoryDeleteRequest,
    MemoryDeleteResponse,
    MemoryDetailResponse,
    MemoryFeedbackRequest,
    MemoryFeedbackResponse,
    MemoryIngestRequest,
    MemoryIngestResponse,
    MemoryMaintenanceRequest,
    MemoryMaintenanceResponse,
    MemoryOriginDeleteRequest,
    MemoryOriginDeleteResponse,
    MemorySearchResponse,
    MemorySessionIndexResponse,
)
from mnemora.api.spend_schemas import (
    SpendEntriesRequest,
    SpendEntriesResponse,
    SpendSummaryResponse,
)
from mnemora.config.pip import ProjectProfile
from mnemora.config.settings import Settings
from mnemora.core.diagnostics import (
    DiagnosticsResponse,
    EmbeddingDiagnostics,
    MigrationsDiagnostics,
)
from mnemora.core.health import HealthResponse
from mnemora.proposals.models import Tier2Digest, Tier2DigestEntry

REPO_ROOT = Path(__file__).resolve().parents[4]
CONTRACTS_DIR = REPO_ROOT / "contracts"

SCHEMA_MODELS: dict[str, type[BaseModel]] = {
    "advisor-decision-request.json": DecisionRequest,
    "advisor-decision-response.json": DecisionResponse,
    "advisor-evaluate-request.json": AdvisorEvaluateRequest,
    "advisor-evaluate-response.json": AdvisorEvaluateResponse,
    "advisor-verdict-list-response.json": VerdictListResponse,
    "advisor-verdict-response.json": VerdictResponseModel,
    "capture-events-request.json": CaptureEventsRequest,
    "curator-model-draft-request.json": CuratorModelDraftRequest,
    "curator-model-draft-response.json": CuratorModelDraftResponse,
    "curator-model-request-request.json": CuratorModelRequestRequest,
    "curator-model-request-response.json": CuratorModelRequestResponse,
    "capture-events-response.json": CaptureEventsResponse,
    "capture-session-list-response.json": CaptureSessionListResponse,
    "capture-snapshot-response.json": CaptureSnapshotResponse,
    "spend-entries-request.json": SpendEntriesRequest,
    "spend-entries-response.json": SpendEntriesResponse,
    "spend-summary-response.json": SpendSummaryResponse,
    "process-audit-finding-list-response.json": FindingListResponse,
    "process-audit-finding-record-response.json": RecordFindingResponse,
    "process-audit-finding-request.json": RecordFindingRequest,
    "process-audit-finding-response.json": FindingResponse,
    "process-audit-finding-transition-request.json": TransitionFindingRequest,
    "process-audit-finding-transition-response.json": TransitionFindingResponse,
    "process-audit-lifecycle-event-response.json": LifecycleEventResponse,
    "process-audit-pending-add-response.json": AddPendingResponse,
    "process-audit-pending-close-request.json": ClosePendingRequest,
    "process-audit-pending-due-response.json": PendingDueResponse,
    "process-audit-pending-item-response.json": PendingItemResponse,
    "process-audit-pending-request.json": AddPendingRequest,
    "process-audit-pending-waive-request.json": WaivePendingRequest,
    "process-audit-rule-stat-response.json": RuleStatResponse,
    "process-audit-stats-response.json": RuleStatsResponse,
    "code-evidence-validate-request.json": CodeEvidenceValidateRequest,
    "code-evidence-validation.json": CodeEvidenceValidationModel,
    "code-explore-request.json": CodeExploreRequest,
    "code-explore-response.json": CodeExploreResponseModel,
    "code-graph-response.json": CodeGraphResponseModel,
    "code-guide-request.json": CodeGuideRequest,
    "code-guide-response.json": CodeGuideResponseModel,
    "code-impact-response.json": CodeImpactResponseModel,
    "code-index-run-response.json": CodeIndexRunResponseModel,
    "code-project-registration-request.json": CodeProjectRegistrationRequest,
    "code-project-response.json": CodeProjectResponseModel,
    "code-search-response.json": CodeSearchResponseModel,
    "code-status-response.json": CodeStatusResponseModel,
    "code-symbol-response.json": CodeSymbolResponseModel,
    "console-evaluation-response.json": ConsoleEvaluationResponse,
    "console-memory-list-response.json": ConsoleMemoryListResponse,
    "console-overview-response.json": ConsoleOverviewResponse,
    "console-project-index-response.json": ConsoleProjectIndexResponse,
    "console-project-list-response.json": ConsoleProjectListResponse,
    "context-build-request.json": ContextBuildRequest,
    "context-build-response.json": ContextBuildResponse,
    "diagnostics-response.json": DiagnosticsResponse,
    "embedding-diagnostics.json": EmbeddingDiagnostics,
    "error-response.json": ErrorResponse,
    "health-response.json": HealthResponse,
    "memory-approval-request.json": MemoryApprovalRequest,
    "memory-approval-response.json": MemoryApprovalResponse,
    "memory-delete-request.json": MemoryDeleteRequest,
    "memory-delete-response.json": MemoryDeleteResponse,
    "memory-detail-response.json": MemoryDetailResponse,
    "memory-feedback-request.json": MemoryFeedbackRequest,
    "memory-feedback-response.json": MemoryFeedbackResponse,
    "memory-ingest-request.json": MemoryIngestRequest,
    "memory-ingest-response.json": MemoryIngestResponse,
    "memory-maintenance-request.json": MemoryMaintenanceRequest,
    "memory-maintenance-response.json": MemoryMaintenanceResponse,
    "memory-origin-delete-request.json": MemoryOriginDeleteRequest,
    "memory-origin-delete-response.json": MemoryOriginDeleteResponse,
    "memory-proposal-create-request.json": ProposalCreateRequest,
    "memory-proposal-decision-request.json": ProposalDecisionRequest,
    "memory-proposal-decision-response.json": ProposalDecisionResponse,
    "memory-proposal-list-response.json": ProposalListResponse,
    "memory-proposal-reject-request.json": ProposalRejectRequest,
    "memory-proposal-reflect-request.json": ReflectRequest,
    "memory-proposal-reflect-response.json": ReflectResponse,
    "memory-proposal-relation-detect-request.json": RelationDetectionRequest,
    "memory-proposal-relation-detect-response.json": RelationDetectionResponse,
    "memory-reuse-rule-create-request.json": ReuseRuleCreateRequest,
    "memory-proposal-response.json": ProposalResponse,
    "memory-proposal-undo-request.json": ProposalUndoRequest,
    "memory-tier2-config-update-request.json": Tier2ConfigUpdateRequest,
    "memory-tier2-config-response.json": Tier2ConfigResponse,
    "memory-tier2-digest-entry.json": Tier2DigestEntry,
    "memory-tier2-digest-response.json": Tier2Digest,
    "memory-search-response.json": MemorySearchResponse,
    "memory-session-index-response.json": MemorySessionIndexResponse,
    "migrations-diagnostics.json": MigrationsDiagnostics,
    "project-profile.json": ProjectProfile,
    "project-profile-response.json": ProfileResponse,
    "project-profile-update-request.json": ProfileUpdateRequest,
    "ready-not-ready-response.json": NotReadyResponse,
    "ready-response.json": ReadyResponse,
}


def render_json(payload: Any) -> str:
    """Serialize contract payloads deterministically (sorted keys, stable layout)."""
    return json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def build_openapi_document() -> dict[str, Any]:
    """Build the OpenAPI document from the app factory using a throwaway database."""
    with tempfile.TemporaryDirectory(prefix="mnemora-contracts-") as scratch:
        settings = Settings(
            database_path=Path(scratch) / "mnemora.db",
            sqlite_busy_timeout_ms=1000,
        )
        app = create_app(settings)
        document: dict[str, Any] = app.openapi()
        return document


def build_json_schemas() -> dict[str, dict[str, Any]]:
    """Build JSON Schema artifacts for the public Pydantic contract models."""
    return {name: model.model_json_schema() for name, model in SCHEMA_MODELS.items()}


def rendered_contracts() -> dict[str, str]:
    """Return every contract artifact keyed by its repository-relative path."""
    artifacts: dict[str, str] = {"openapi.json": render_json(build_openapi_document())}
    for name, schema in build_json_schemas().items():
        artifacts[f"schemas/{name}"] = render_json(schema)
    return artifacts


def find_drift(contracts_dir: Path = CONTRACTS_DIR) -> list[str]:
    """Return relative paths whose committed content differs from generated output."""
    expected = rendered_contracts()
    drift: list[str] = []

    for relative_path, content in expected.items():
        artifact = contracts_dir / relative_path
        if not artifact.is_file():
            drift.append(f"missing: {relative_path}")
        elif artifact.read_text(encoding="utf-8") != content:
            drift.append(f"outdated: {relative_path}")

    schemas_dir = contracts_dir / "schemas"
    if schemas_dir.is_dir():
        expected_schemas = {
            Path(relative_path).name
            for relative_path in expected
            if relative_path.startswith("schemas/")
        }
        for artifact in sorted(schemas_dir.glob("*.json")):
            if artifact.name not in expected_schemas:
                drift.append(f"unexpected: schemas/{artifact.name}")

    return drift


def export_contracts(contracts_dir: Path = CONTRACTS_DIR) -> list[Path]:
    """Write every contract artifact under `contracts_dir` and return the paths."""
    written: list[Path] = []
    for relative_path, content in rendered_contracts().items():
        artifact = contracts_dir / relative_path
        artifact.parent.mkdir(parents=True, exist_ok=True)
        artifact.write_text(content, encoding="utf-8")
        written.append(artifact)
    return written


def main(argv: list[str] | None = None) -> int:
    """CLI entry point for exporting or checking contract artifacts."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        default=CONTRACTS_DIR,
        help="contracts directory to write or check (default: repository contracts/)",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="verify committed artifacts match generated output without writing",
    )
    args = parser.parse_args(argv)
    output: Path = args.output

    if args.check:
        drift = find_drift(output)
        if drift:
            print("Contract drift detected:", file=sys.stderr)
            for entry in drift:
                print(f"  - {entry}", file=sys.stderr)
            print("Run `uv run python -m mnemora.contracts.export`.", file=sys.stderr)
            return 1
        print(f"Contracts up to date in {output}")
        return 0

    written = export_contracts(output)
    for artifact in written:
        print(f"wrote {artifact}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
