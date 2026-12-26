export type JsonObject = Readonly<Record<string, unknown>>;

export type CaptureEventType =
  | 'SESSION_STARTED'
  | 'TOOL_EXECUTED'
  | 'TOOL_FAILED'
  | 'FILE_CHANGED'
  | 'SESSION_COMPACTED'
  | 'SESSION_ENDED';

export type CaptureOutcome = 'OK' | 'ERROR' | 'CANCELLED';

export interface CaptureEvent {
  readonly session_id: string;
  readonly source: string;
  readonly seq: number;
  readonly event_type: CaptureEventType;
  readonly occurred_at: string;
  readonly harness: string;
  readonly actor: string;
  readonly tool_name?: string | null;
  readonly outcome?: CaptureOutcome | null;
  readonly duration_ms?: number | null;
  readonly path_refs?: readonly string[];
  readonly counts?: Readonly<Record<string, number>>;
  readonly evidence_ref?: string | null;
}

export interface CaptureEventsRequest {
  readonly project_id: string;
  readonly events: readonly CaptureEvent[];
}

export interface CaptureWatermark {
  readonly session_id: string;
  readonly source: string;
  readonly last_seq: number;
  readonly last_contiguous_seq: number;
}

export interface CaptureSeqReport {
  readonly source: string;
  readonly seq: number;
  readonly last_seq_before: number;
  readonly last_contiguous_seq: number;
}

export interface CaptureEventsResponse {
  readonly accepted: number;
  readonly duplicates: number;
  readonly redactions: number;
  readonly watermarks: readonly CaptureWatermark[];
  readonly gaps: readonly CaptureSeqReport[];
  readonly out_of_order: readonly CaptureSeqReport[];
}

export interface CaptureSnapshot {
  readonly algorithm_version: number;
  readonly tenant_id: string;
  readonly project_id: string;
  readonly session_id: string;
  readonly started_at: string | null;
  readonly ended_at: string | null;
  readonly event_counts: Readonly<Record<string, number>>;
  readonly tool_counts: Readonly<Record<string, number>>;
  readonly tool_failure_counts: Readonly<Record<string, number>>;
  readonly modified_files: readonly string[];
  readonly modified_files_total: number;
  readonly compaction_count: number;
  readonly last_seq_by_source: Readonly<Record<string, number>>;
  readonly sources_total: number;
  readonly sources_truncated: boolean;
  readonly pending_verdicts: number;
  readonly snapshot_hash: string;
}

export interface CaptureSession {
  readonly tenant_id: string;
  readonly project_id: string;
  readonly session_id: string;
  readonly harness: string;
  readonly first_seen_at: string;
  readonly last_seen_at: string;
  readonly ended_at: string | null;
  readonly event_count: number;
}

export interface CaptureSessionListResponse {
  readonly project_id: string;
  readonly limit: number;
  readonly offset: number;
  readonly results: readonly CaptureSession[];
}

export interface ReadyResponse {
  readonly status: 'ready';
  readonly migrations: number;
}

export type MemoryType = 'PROJECT_MEMORY' | 'PERSONAL_GLOBAL_KNOWLEDGE' | 'USER_MEMORY';
export type MemoryState = 'CANDIDATE' | 'ACTIVE' | 'UNCERTAIN' | 'DEPRECATED' | 'DELETED';
export type MemoryScope = 'project' | 'global';
export type MemoryConfidence = 'LOW' | 'MEDIUM' | 'HIGH' | 'VERIFIED';
export type AdvisorConfidence = 'LOW' | 'MEDIUM' | 'HIGH';
export type Impact = 'LOW' | 'MEDIUM' | 'HIGH' | 'IRREVERSIBLE' | 'LEGAL' | 'PRIVACY' | 'SECURITY';
export type InterventionLevel = 'OBSERVATION' | 'OBJECTION' | 'BLOCK' | 'ESCALATION';
export type VerdictStatus = 'PROPOSED' | 'ACCEPTED' | 'REJECTED' | 'SUPERSEDED';
export type DecisionOutcome = 'ACCEPT' | 'REJECT';
export type ProposalOrigin = 'agent' | 'reflect' | 'rationale' | 'human';
export type ProposalStatus =
  'PENDING' | 'APPLIED' | 'REJECTED' | 'STALE' | 'AUTO_APPLIED' | 'VETOED' | 'REVERTED';
export type ProposalTier = 2 | 3;
export type SourceTrust = 'USER' | 'AGENT' | 'UNTRUSTED';
export type ProposalOperationName =
  'create' | 'supersede' | 'reinforce' | 'merge' | 'deprecate' | 'promote';
export type MemoryKind =
  'fact' | 'decision' | 'constraint' | 'convention' | 'gotcha' | 'dead_end' | 'preference';
export type ContextItemKind =
  'CONSTRAINT' | 'MEMORY' | 'EVIDENCE' | 'CODE_SYMBOL' | 'DECISION' | 'UNCERTAIN_FACT';
export type Language = 'python' | 'typescript' | 'tsx' | 'javascript' | 'jsx';

export interface MemoryIngestRequest {
  readonly project_id: string;
  readonly memory_type: MemoryType;
  readonly content: string;
  readonly actor: string;
  readonly session_id: string;
  readonly harness: string;
  readonly timestamp: string;
  readonly event_type: string;
  readonly idempotency_key: string;
  readonly confidence?: MemoryConfidence;
  readonly evidence_refs?: readonly string[];
  readonly evidence_type?: string;
  readonly source_type?: string;
  readonly artifact_ref?: string | null;
}

export interface MemoryIngestResponse {
  readonly memory_id: string;
  readonly state: MemoryState;
  readonly duplicate: boolean;
  // Suggested kind from the backend when it reports one; the adapter shows it in the
  // save activity line and never changes the stored kind with it.
  readonly suggested_kind?: MemoryKind | null;
}

export interface MemorySearchResult {
  readonly memory_id: string;
  readonly tenant_id: string;
  readonly project_id: string;
  readonly memory_type: MemoryType;
  readonly state: MemoryState;
  readonly confidence: MemoryConfidence;
  readonly content: string;
  readonly score: number;
  readonly scope: MemoryScope;
}

export interface MemorySearchResponse {
  readonly results: readonly MemorySearchResult[];
}

export interface MemoryDetailResponse {
  readonly memory_id: string;
  readonly tenant_id: string;
  readonly project_id: string;
  readonly memory_type: MemoryType;
  readonly state: MemoryState;
  readonly confidence: MemoryConfidence;
  readonly content: string;
  readonly version_id: string;
  readonly version_number: number;
}

export interface MemorySessionIndexItem {
  readonly ref: string;
  readonly memory_id: string;
  readonly kind: MemoryKind;
  readonly content: string;
  readonly valid_from: string | null;
  readonly scope: MemoryScope;
}

export interface MemorySessionIndexResponse {
  readonly tenant_id: string;
  readonly project_id: string;
  readonly text: string;
  readonly current_count: number;
  readonly candidate_count: number;
  readonly items: readonly MemorySessionIndexItem[];
}

export interface FirstTurnSignalResponse {
  readonly tenant_id: string;
  readonly project_id: string;
  readonly pending_proposals: number;
  readonly changed_anchored_memories: number;
}

export interface CodeExploreRequest {
  readonly query: string;
  readonly focus_paths?: readonly string[];
  readonly focus_symbols?: readonly string[];
  readonly max_bytes?: number;
  readonly max_chars?: number;
  readonly max_depth?: number;
  readonly max_edges?: number;
  readonly max_nodes?: number;
  readonly max_snippet_lines?: number;
  readonly max_snippets?: number;
  readonly unresolved_limit?: number;
}

export interface CodeExploreResponse {
  readonly query: string;
  readonly summary: string;
  readonly relevant_symbols: readonly JsonObject[];
  readonly relations: readonly JsonObject[];
  readonly call_paths: readonly JsonObject[];
  readonly dependencies: readonly JsonObject[];
  // Additive anchoring fields; older backends and unanchored queries omit them.
  readonly anchors?: readonly JsonObject[];
  readonly anchor_path_status?: string | null;
  readonly anchor_call_paths?: readonly JsonObject[] | null;
  readonly unresolved_callers?: readonly CodeUnresolvedRef[];
  readonly snippets: readonly JsonObject[];
  readonly impact: JsonObject;
  readonly unresolved_refs: readonly JsonObject[];
  readonly evidence: readonly JsonObject[];
  readonly freshness: JsonObject;
  readonly context_limits: JsonObject;
}

export interface CodeSymbolSummary {
  readonly id: string;
  readonly kind: string;
  readonly name: string;
  readonly qualified_name: string;
  readonly file_path: string;
  readonly start_line: number;
}

export interface CodeSearchResult extends CodeSymbolSummary {
  readonly score: number;
}

export interface CodeSearchResponse {
  readonly results: readonly CodeSearchResult[];
  readonly limit: number;
  readonly offset: number;
}

export interface CodeGraphNode {
  readonly depth: number;
  readonly symbol: CodeSymbolSummary;
}

export interface CodeEdge {
  readonly edge_kind: string;
  readonly source_qualified_name: string;
  readonly target_qualified_name: string;
  readonly depth: number;
}

export interface CodeUnresolvedRef {
  readonly source_id: string;
  readonly source_qualified_name: string;
  readonly source_file_path: string;
  readonly kind: string;
  readonly name: string;
  readonly confidence: string;
  readonly reason: string;
  readonly candidates: readonly string[];
  readonly evidence_source: string;
  readonly strategy: string;
  readonly ref_start_line: number;
  readonly ref_start_column: number;
  readonly ref_end_line: number;
  readonly ref_end_column: number;
  readonly retry_state: string;
}

export interface CodeGraphResponse {
  readonly root: CodeSymbolSummary;
  readonly nodes: readonly CodeGraphNode[];
  readonly relations: readonly CodeEdge[];
  readonly assumptions: readonly string[];
  readonly returned_nodes: number;
  readonly returned_edges: number;
  readonly truncated: boolean;
  // Additive caller-side unresolved references; older backends omit the field.
  readonly unresolved_callers?: readonly CodeUnresolvedRef[];
}

export interface CodeImpactResponse {
  readonly root: CodeSymbolSummary;
  readonly direct: readonly CodeGraphNode[];
  readonly transitive: readonly CodeGraphNode[];
  readonly assumptions: readonly string[];
  readonly returned_nodes: number;
  readonly returned_edges: number;
  readonly truncated: boolean;
  readonly unresolved_callers?: readonly CodeUnresolvedRef[];
}

// Compact code guide (S4) and portable evidence validation (S6): read-only
// query surfaces exposed by the code tool.
export interface CodeGuideRequest {
  readonly intent: string;
  readonly max_bytes?: number;
}

export interface CodeGuideCaller {
  readonly qualified_name: string;
  readonly file_path: string;
  readonly start_line: number;
  readonly end_line: number;
}

export interface CodeGuideRelatedTest {
  readonly name: string;
  readonly path: string;
  readonly start_line: number;
  readonly end_line: number;
  readonly evidence: string;
}

export interface CodeGuideCoChangedFile {
  readonly path: string;
  readonly commits: number;
}

export interface CodeGuideCoChange {
  readonly files: readonly CodeGuideCoChangedFile[];
  readonly reason: string | null;
  readonly inspected_commits: number;
  readonly skipped_bulk_commits: number;
  readonly label: string;
}

export interface CodeGuideDuplicateHelper {
  readonly label: string;
  readonly name: string;
  readonly qualified_name: string;
  readonly file_path: string;
  readonly start_line: number;
  readonly end_line: number;
}

export interface CodeGuideReuseRule {
  readonly memory_id: string;
  readonly text: string;
  readonly relative_path: string;
  readonly qualified_name: string;
  readonly stale: boolean;
  readonly symbol_missing: boolean;
}

export interface CodeGuideItem {
  readonly qualified_name: string;
  readonly kind: string;
  readonly file_path: string;
  readonly start_line: number;
  readonly end_line: number;
  readonly read_hint: string;
  readonly evidence_token: string | null;
  readonly callers: readonly CodeGuideCaller[];
  readonly tests: readonly CodeGuideRelatedTest[];
  readonly co_changed: CodeGuideCoChange | null;
  readonly duplicate_helpers: readonly CodeGuideDuplicateHelper[];
  readonly reuse_rules: readonly CodeGuideReuseRule[];
}

export interface CodeGuideResponse {
  readonly primary: CodeGuideItem | null;
  readonly secondary: readonly CodeGuideItem[];
  readonly shown: number;
  readonly total: number;
  readonly partial: boolean;
  readonly partial_reason: string | null;
  readonly freshness: JsonObject;
  readonly text: string;
}

export interface CodeEvidenceValidationRequest {
  readonly token: string;
}

export interface CodeEvidenceValidation {
  readonly valid: boolean;
  readonly reason: string | null;
  readonly project_id: string | null;
  readonly path: string | null;
  readonly start_line: number | null;
  readonly end_line: number | null;
  readonly current_sha256: string | null;
}

// Autonomous code index contracts (S11, W9): registration, freshness status
// and an incremental sync run. The adapter only reads the freshness status and
// the run status; the rest of the payload stays an untyped JSON object.
export interface CodeFreshnessBlock {
  readonly status: string;
  readonly is_current: boolean;
}

export interface CodeProjectRegistration {
  readonly project_id: string;
  readonly canonical_root: string;
  readonly freshness: CodeFreshnessBlock;
}

export interface CodeProjectStatus {
  readonly project_id: string;
  readonly canonical_root: string;
  readonly freshness: CodeFreshnessBlock;
}

export interface CodeSyncResult {
  readonly run_id: string;
  readonly status: string;
  readonly freshness: CodeFreshnessBlock;
}

export interface CodeProjectRegistrationRequest {
  readonly root: string;
  readonly languages?: readonly string[];
  readonly extra_ignores?: readonly string[];
}

export interface ChannelSelection {
  readonly code?: boolean;
  readonly lexical?: boolean;
  readonly semantic?: boolean;
}

export interface ContextBuildRequest {
  readonly project_id: string;
  readonly query: string;
  readonly budget_bytes?: number;
  readonly channels?: ChannelSelection;
  readonly date_from?: string | null;
  readonly date_to?: string | null;
  readonly focus_paths?: readonly string[];
  readonly focus_symbols?: readonly string[];
  readonly languages?: readonly Language[];
  readonly source_kinds?: readonly string[];
  readonly state_filter?: MemoryState;
}

export interface Citation {
  readonly citation_id: string;
  readonly kind: ContextItemKind;
  readonly label: string;
  readonly locator: string | null;
}

export interface ContextPackage {
  readonly items_by_section: Readonly<Record<string, readonly JsonObject[]>>;
  readonly citations: readonly Citation[];
  readonly budget: JsonObject;
  readonly recoverable_pointers: readonly string[];
  readonly algorithm_version: string;
  readonly pip_version: number;
  readonly context_hash: string;
}

export interface BuildDiagnostics {
  readonly algorithm_version: string;
  readonly pip_version: number;
  readonly channels: readonly JsonObject[];
  readonly fused_candidates: number;
  readonly scope_violations_dropped: number;
  readonly redactions: number;
}

export interface ContextBuildResponse {
  readonly package: ContextPackage;
  readonly diagnostics: BuildDiagnostics;
}

export interface AdvisorAlternative {
  readonly id: string;
  readonly title: string;
  readonly description?: string;
}

export interface AdvisorEvaluateRequest {
  readonly project_id: string;
  readonly question: string;
  readonly alternatives?: readonly AdvisorAlternative[];
  readonly impact?: Impact;
  readonly context_budget_bytes?: number;
}

export interface Dictamen {
  readonly question: string;
  readonly context_and_constraints: string;
  readonly alternatives_considered: readonly JsonObject[];
  readonly evidence_and_sources: readonly string[];
  readonly evaluation_and_risks: string;
  readonly recommendation: string;
  readonly confidence: AdvisorConfidence;
  readonly authority_required: 'USER';
  readonly intervention_level: InterventionLevel;
  readonly pip_version: number;
  readonly effective_config: JsonObject;
  readonly context_hash: string;
  readonly generator_id: string;
  readonly generator_version: string;
}

export interface AdvisorEvaluateResponse {
  readonly verdict_id: string;
  readonly status: VerdictStatus;
  readonly dictamen: Dictamen;
  readonly intervention_level: InterventionLevel;
  readonly context_hash: string;
  readonly citations: readonly Citation[];
  readonly pip_version: number;
  readonly generator_id: string;
  readonly generator_version: string;
  readonly context_diagnostics_unavailable: boolean;
  readonly diagnostics: JsonObject | null;
}

export interface Verdict {
  readonly id: string;
  readonly tenant_id: string;
  readonly project_id: string;
  readonly created_at: string;
  readonly question: string;
  readonly impact: Impact;
  readonly status: VerdictStatus;
  readonly confidence: AdvisorConfidence;
  readonly intervention_level: InterventionLevel;
  readonly dictamen: Dictamen;
  readonly context_hash: string;
  readonly pip_version: number;
  readonly effective_config: JsonObject;
  readonly generator_id: string;
  readonly generator_version: string;
  readonly output_hash: string;
}

export interface VerdictListResponse {
  readonly project_id: string;
  readonly status: VerdictStatus | null;
  readonly total: number;
  readonly limit: number;
  readonly offset: number;
  readonly results: readonly Verdict[];
}

export interface DecisionResponse {
  readonly id: string;
  readonly tenant_id: string;
  readonly project_id: string;
  readonly verdict_id: string;
  readonly decided_by: string;
  readonly outcome: DecisionOutcome;
  readonly reason: string;
  readonly created_at: string;
}

export interface ProposalOperation {
  readonly op: ProposalOperationName;
  readonly memory_id?: string;
  readonly version_id?: string;
  readonly content?: string;
  readonly kind?: MemoryKind;
  readonly topic_key?: string | null;
  readonly applies_to?: readonly string[] | null;
  readonly reason?: string;
  readonly since?: string;
  readonly evidence_refs?: readonly string[];
  readonly excerpt?: string | null;
  readonly sources?: readonly { readonly memory_id: string; readonly version_id: string }[];
}

export type CuratorModelRelationKind = 'same' | 'replaces' | 'different';

export interface CuratorModelProfileRequest {
  readonly provider_id: string;
  readonly model_id: string;
  readonly reasoning_effort?: string;
}

export interface CuratorModelMemoryPayload {
  readonly memory_id: string;
  readonly content: string;
  readonly memory_type: string;
  readonly kind: MemoryKind;
  readonly topic_key: string | null;
}

export interface CuratorModelRequestPayload {
  readonly task: string;
  readonly memory: CuratorModelMemoryPayload;
  readonly candidates: readonly CuratorModelMemoryPayload[];
  readonly excerpts: readonly string[];
}

export interface CuratorModelRequestRequest {
  readonly project_id: string;
  readonly memory_id: string;
  readonly candidate_ids?: readonly string[];
  readonly profile: CuratorModelProfileRequest;
}

export interface CuratorModelRequestResponse {
  readonly tenant_id: string;
  readonly project_id: string;
  readonly profile_id: string;
  readonly request: CuratorModelRequestPayload;
}

export interface CuratorModelRelation {
  readonly memory_id: string;
  readonly relation: CuratorModelRelationKind;
  readonly reason: string;
}

export interface CuratorModelResponse {
  readonly relations: readonly CuratorModelRelation[];
  readonly kind?: MemoryKind;
  readonly topic_key?: string;
}

export interface CuratorModelDraftRequest {
  readonly project_id: string;
  readonly memory_id: string;
  readonly candidate_ids: readonly string[];
  readonly profile: CuratorModelProfileRequest;
  readonly response: CuratorModelResponse;
}

export interface CuratorModelDraftResponse {
  readonly tenant_id: string;
  readonly project_id: string;
  readonly proposals: readonly MemoryProposal[];
}

export type SpendSource = 'injection' | 'tool_result' | 'curator_model' | 'consultant';

export interface SpendEntry {
  readonly entry_id: string;
  readonly session_id: string;
  readonly source: SpendSource;
  readonly feature: string;
  readonly reason_code: string;
  readonly characters: number;
  readonly created_at: string;
  readonly actual_tokens?: number;
  readonly used?: boolean;
}

export interface SpendEntriesRequest {
  readonly project_id: string;
  readonly entries: readonly SpendEntry[];
}

export interface SpendEntriesResponse {
  readonly accepted: number;
  readonly duplicates: number;
}

export interface MemoryProposal {
  readonly id: string;
  readonly tenant_id: string;
  readonly project_id: string;
  readonly origin: ProposalOrigin;
  readonly status: ProposalStatus;
  readonly tier: ProposalTier;
  readonly summary: string;
  readonly operations: readonly ProposalOperation[];
  // Deterministic digest of the operations; absent from a backend that predates it.
  readonly operations_digest?: string;
  readonly base_versions: Readonly<Record<string, string>>;
  readonly created_at: string;
  readonly decided_at: string | null;
  readonly decided_by: string | null;
}

export interface ProposalListResponse {
  readonly proposals: readonly MemoryProposal[];
}

export interface Tier2DigestEntry {
  readonly proposal_id: string;
  readonly summary: string;
  readonly operations: readonly ProposalOperation[];
  readonly evidence_trust: readonly SourceTrust[];
  readonly applied_at: string;
  readonly window_end: string;
  readonly undo_available: boolean;
}

export interface Tier2Digest {
  readonly tenant_id: string;
  readonly project_id: string;
  readonly generated_at: string;
  readonly limit: number;
  readonly entries: readonly Tier2DigestEntry[];
}

export interface Tier2Config {
  readonly tenant_id: string;
  readonly project_id: string;
  readonly enabled: boolean;
  readonly veto_window_seconds: number;
  readonly updated_at: string | null;
  readonly updated_by: string | null;
}

export interface ProposalDecisionResponse {
  readonly proposal: MemoryProposal;
  readonly changed_memory_ids: readonly string[];
  readonly stale_memory_id: string | null;
}

export interface MemoryHistoryEntry {
  readonly memory_id: string;
  readonly tenant_id: string;
  readonly project_id: string;
  readonly kind: MemoryKind;
  readonly topic_key: string | null;
  readonly state: MemoryState;
  readonly content: string | null;
  readonly valid_from: string | null;
  readonly valid_to: string | null;
  readonly superseded_by: string | null;
  readonly applies_to: readonly string[] | null;
  readonly suggested_kind: MemoryKind | null;
}

export interface MemoryHistoryResponse {
  readonly entries: readonly MemoryHistoryEntry[];
}

export interface MemoryOriginDeleteResponse {
  readonly session_id: string;
  readonly tenant_id: string;
  readonly project_id: string;
  readonly deleted_memory_ids: readonly string[];
  readonly kept_memory_ids: readonly string[];
  readonly removed_evidence: number;
  readonly removed_sources: number;
  readonly updated_proposals: number;
  readonly updated_verdicts: number;
  readonly removed_verdict_evidence: number;
  readonly removed_supersede_rows: number;
  readonly audit_event_id: string;
}

type UnknownRecord = Record<string, unknown>;

function isRecord(value: unknown): value is UnknownRecord {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function isString(value: unknown): value is string {
  return typeof value === 'string';
}

function isNumber(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value);
}

function isInteger(value: unknown): value is number {
  return isNumber(value) && Number.isInteger(value);
}

function isStringArray(value: unknown): value is readonly string[] {
  return Array.isArray(value) && value.every(isString);
}

function isObjectArray(value: unknown): value is readonly JsonObject[] {
  return Array.isArray(value) && value.every(isRecord);
}

function isNumberRecord(value: unknown): value is Readonly<Record<string, number>> {
  return isRecord(value) && Object.values(value).every(isNumber);
}

function isOneOf<T extends string>(value: unknown, values: readonly T[]): value is T {
  return typeof value === 'string' && (values as readonly string[]).includes(value);
}

const MEMORY_TYPES = ['PROJECT_MEMORY', 'PERSONAL_GLOBAL_KNOWLEDGE', 'USER_MEMORY'] as const;
const MEMORY_STATES = ['CANDIDATE', 'ACTIVE', 'UNCERTAIN', 'DEPRECATED', 'DELETED'] as const;
const MEMORY_SCOPES = ['project', 'global'] as const;
const MEMORY_CONFIDENCES = ['LOW', 'MEDIUM', 'HIGH', 'VERIFIED'] as const;
const ADVISOR_CONFIDENCES = ['LOW', 'MEDIUM', 'HIGH'] as const;
const IMPACTS = ['LOW', 'MEDIUM', 'HIGH', 'IRREVERSIBLE', 'LEGAL', 'PRIVACY', 'SECURITY'] as const;
const INTERVENTION_LEVELS = ['OBSERVATION', 'OBJECTION', 'BLOCK', 'ESCALATION'] as const;
const VERDICT_STATUSES = ['PROPOSED', 'ACCEPTED', 'REJECTED', 'SUPERSEDED'] as const;
const DECISION_OUTCOMES = ['ACCEPT', 'REJECT'] as const;
const CONTEXT_KINDS = [
  'CONSTRAINT',
  'MEMORY',
  'EVIDENCE',
  'CODE_SYMBOL',
  'DECISION',
  'UNCERTAIN_FACT',
] as const;
const PROPOSAL_ORIGINS = ['agent', 'reflect', 'rationale', 'human'] as const;
const PROPOSAL_STATUSES = [
  'PENDING',
  'APPLIED',
  'REJECTED',
  'STALE',
  'AUTO_APPLIED',
  'VETOED',
  'REVERTED',
] as const;
const SOURCE_TRUSTS = ['USER', 'AGENT', 'UNTRUSTED'] as const;
const PROPOSAL_OPERATIONS = [
  'create',
  'supersede',
  'reinforce',
  'merge',
  'deprecate',
  'promote',
] as const;
const MEMORY_KINDS = [
  'fact',
  'decision',
  'constraint',
  'convention',
  'gotcha',
  'dead_end',
  'preference',
] as const;

function isStringRecord(value: unknown): value is Readonly<Record<string, string>> {
  return isRecord(value) && Object.values(value).every(isString);
}

function isNullableString(value: unknown): value is string | null {
  return value === null || isString(value);
}

function isNullableStringArray(value: unknown): value is readonly string[] | null {
  return value === null || isStringArray(value);
}

export function parseReadyResponse(value: unknown): ReadyResponse | null {
  if (!isRecord(value) || value.status !== 'ready') return null;
  if (!isInteger(value.migrations) || value.migrations < 0) return null;
  return { status: 'ready', migrations: value.migrations };
}

function parseWatermark(value: unknown): CaptureWatermark | null {
  if (!isRecord(value)) return null;
  if (!isString(value.session_id) || !isString(value.source)) return null;
  if (!isInteger(value.last_seq) || !isInteger(value.last_contiguous_seq)) return null;
  return {
    session_id: value.session_id,
    source: value.source,
    last_seq: value.last_seq,
    last_contiguous_seq: value.last_contiguous_seq,
  };
}

function parseSeqReport(value: unknown): CaptureSeqReport | null {
  if (!isRecord(value)) return null;
  if (!isString(value.source)) return null;
  if (!isInteger(value.seq) || !isInteger(value.last_seq_before)) return null;
  if (!isInteger(value.last_contiguous_seq)) return null;
  return {
    source: value.source,
    seq: value.seq,
    last_seq_before: value.last_seq_before,
    last_contiguous_seq: value.last_contiguous_seq,
  };
}

function parseArray<T>(value: unknown, parse: (item: unknown) => T | null): T[] | null {
  if (!Array.isArray(value)) return null;
  const parsed: T[] = [];
  for (const item of value) {
    const result = parse(item);
    if (result === null) return null;
    parsed.push(result);
  }
  return parsed;
}

export function parseCaptureEventsResponse(value: unknown): CaptureEventsResponse | null {
  if (!isRecord(value)) return null;
  if (!isInteger(value.accepted) || !isInteger(value.duplicates)) return null;
  if (!isInteger(value.redactions)) return null;
  const watermarks = parseArray(value.watermarks, parseWatermark);
  const gaps = parseArray(value.gaps, parseSeqReport);
  const outOfOrder = parseArray(value.out_of_order, parseSeqReport);
  if (watermarks === null || gaps === null || outOfOrder === null) return null;
  return {
    accepted: value.accepted,
    duplicates: value.duplicates,
    redactions: value.redactions,
    watermarks,
    gaps,
    out_of_order: outOfOrder,
  };
}

export function parseCaptureSnapshot(value: unknown): CaptureSnapshot | null {
  if (!isRecord(value)) return null;
  if (
    !isInteger(value.algorithm_version) ||
    !isString(value.tenant_id) ||
    !isString(value.project_id) ||
    !isString(value.session_id) ||
    !(value.started_at === null || isString(value.started_at)) ||
    !(value.ended_at === null || isString(value.ended_at)) ||
    !isNumberRecord(value.event_counts) ||
    !isNumberRecord(value.tool_counts) ||
    !isNumberRecord(value.tool_failure_counts) ||
    !isStringArray(value.modified_files) ||
    !isInteger(value.modified_files_total) ||
    !isInteger(value.compaction_count) ||
    !isNumberRecord(value.last_seq_by_source) ||
    !isInteger(value.sources_total) ||
    typeof value.sources_truncated !== 'boolean' ||
    !isInteger(value.pending_verdicts) ||
    !isString(value.snapshot_hash)
  ) {
    return null;
  }
  return {
    algorithm_version: value.algorithm_version,
    tenant_id: value.tenant_id,
    project_id: value.project_id,
    session_id: value.session_id,
    started_at: value.started_at,
    ended_at: value.ended_at,
    event_counts: value.event_counts,
    tool_counts: value.tool_counts,
    tool_failure_counts: value.tool_failure_counts,
    modified_files: value.modified_files,
    modified_files_total: value.modified_files_total,
    compaction_count: value.compaction_count,
    last_seq_by_source: value.last_seq_by_source,
    sources_total: value.sources_total,
    sources_truncated: value.sources_truncated,
    pending_verdicts: value.pending_verdicts,
    snapshot_hash: value.snapshot_hash,
  };
}

export function parseCaptureSessionListResponse(value: unknown): CaptureSessionListResponse | null {
  if (!isRecord(value)) return null;
  if (
    !isString(value.project_id) ||
    !isInteger(value.limit) ||
    !isInteger(value.offset) ||
    !Array.isArray(value.results)
  ) {
    return null;
  }
  const results: CaptureSession[] = [];
  for (const item of value.results) {
    if (!isRecord(item)) return null;
    if (
      !isString(item.tenant_id) ||
      !isString(item.project_id) ||
      !isString(item.session_id) ||
      !isString(item.harness) ||
      !isString(item.first_seen_at) ||
      !isString(item.last_seen_at) ||
      !(item.ended_at === null || isString(item.ended_at)) ||
      !isInteger(item.event_count)
    ) {
      return null;
    }
    results.push({
      tenant_id: item.tenant_id,
      project_id: item.project_id,
      session_id: item.session_id,
      harness: item.harness,
      first_seen_at: item.first_seen_at,
      last_seen_at: item.last_seen_at,
      ended_at: item.ended_at,
      event_count: item.event_count,
    });
  }
  return {
    project_id: value.project_id,
    limit: value.limit,
    offset: value.offset,
    results,
  };
}

export function parseMemoryIngestResponse(value: unknown): MemoryIngestResponse | null {
  if (!isRecord(value)) return null;
  if (!isString(value.memory_id) || !isOneOf(value.state, MEMORY_STATES)) return null;
  if (typeof value.duplicate !== 'boolean') return null;
  const parsed: MemoryIngestResponse = {
    memory_id: value.memory_id,
    state: value.state,
    duplicate: value.duplicate,
  };
  // The suggested kind is display-only and optional: a value outside the known
  // kinds (for example from a newer backend) is dropped so version skew never
  // reports a saved memory as a failed ingest.
  if (isOneOf(value.suggested_kind, MEMORY_KINDS)) {
    return { ...parsed, suggested_kind: value.suggested_kind };
  }
  return parsed;
}

export function parseMemorySearchResponse(value: unknown): MemorySearchResponse | null {
  if (!isRecord(value) || !Array.isArray(value.results)) return null;
  const results: MemorySearchResult[] = [];
  for (const item of value.results) {
    if (!isRecord(item)) return null;
    if (!isString(item.memory_id) || !isString(item.tenant_id) || !isString(item.project_id)) {
      return null;
    }
    if (!isOneOf(item.memory_type, MEMORY_TYPES) || !isOneOf(item.state, MEMORY_STATES)) {
      return null;
    }
    if (!isOneOf(item.confidence, MEMORY_CONFIDENCES) || !isString(item.content)) return null;
    if (!isNumber(item.score) || !isOneOf(item.scope, MEMORY_SCOPES)) return null;
    results.push({
      memory_id: item.memory_id,
      tenant_id: item.tenant_id,
      project_id: item.project_id,
      memory_type: item.memory_type,
      state: item.state,
      confidence: item.confidence,
      content: item.content,
      score: item.score,
      scope: item.scope,
    });
  }
  return { results };
}

export function parseMemoryDetailResponse(value: unknown): MemoryDetailResponse | null {
  if (!isRecord(value)) return null;
  if (
    !isString(value.memory_id) ||
    !isString(value.tenant_id) ||
    !isString(value.project_id) ||
    !isOneOf(value.memory_type, MEMORY_TYPES) ||
    !isOneOf(value.state, MEMORY_STATES) ||
    !isOneOf(value.confidence, MEMORY_CONFIDENCES) ||
    !isString(value.content) ||
    !isString(value.version_id) ||
    !isInteger(value.version_number)
  ) {
    return null;
  }
  return {
    memory_id: value.memory_id,
    tenant_id: value.tenant_id,
    project_id: value.project_id,
    memory_type: value.memory_type,
    state: value.state,
    confidence: value.confidence,
    content: value.content,
    version_id: value.version_id,
    version_number: value.version_number,
  };
}

function parseMemorySessionIndexItem(value: unknown): MemorySessionIndexItem | null {
  if (!isRecord(value)) return null;
  if (
    !isString(value.ref) ||
    value.ref === '' ||
    !isString(value.memory_id) ||
    value.memory_id === '' ||
    !isOneOf(value.kind, MEMORY_KINDS) ||
    !isString(value.content)
  ) {
    return null;
  }
  const validFrom = value.valid_from === undefined ? null : value.valid_from;
  if (!isNullableString(validFrom)) return null;
  const scope = value.scope === undefined ? 'project' : value.scope;
  if (!isOneOf(scope, MEMORY_SCOPES)) return null;
  return {
    ref: value.ref,
    memory_id: value.memory_id,
    kind: value.kind,
    content: value.content,
    valid_from: validFrom,
    scope,
  };
}

export function parseMemorySessionIndexResponse(value: unknown): MemorySessionIndexResponse | null {
  if (!isRecord(value)) return null;
  if (
    !isString(value.tenant_id) ||
    value.tenant_id === '' ||
    !isString(value.project_id) ||
    value.project_id === '' ||
    !isString(value.text) ||
    !isInteger(value.current_count) ||
    value.current_count < 0 ||
    !isInteger(value.candidate_count) ||
    value.candidate_count < 0
  ) {
    return null;
  }
  const items = parseArray(value.items, parseMemorySessionIndexItem);
  if (items === null) return null;
  return {
    tenant_id: value.tenant_id,
    project_id: value.project_id,
    text: value.text,
    current_count: value.current_count,
    candidate_count: value.candidate_count,
    items,
  };
}

export function parseFirstTurnSignalResponse(value: unknown): FirstTurnSignalResponse | null {
  if (!isRecord(value)) return null;
  if (
    !isString(value.tenant_id) ||
    value.tenant_id === '' ||
    !isString(value.project_id) ||
    value.project_id === '' ||
    !isInteger(value.pending_proposals) ||
    value.pending_proposals < 0 ||
    !isInteger(value.changed_anchored_memories) ||
    value.changed_anchored_memories < 0
  ) {
    return null;
  }
  return {
    tenant_id: value.tenant_id,
    project_id: value.project_id,
    pending_proposals: value.pending_proposals,
    changed_anchored_memories: value.changed_anchored_memories,
  };
}

export function parseCodeExploreResponse(value: unknown): CodeExploreResponse | null {
  if (!isRecord(value)) return null;
  if (!isString(value.query) || !isString(value.summary)) return null;
  const arrayFields = [
    'relevant_symbols',
    'relations',
    'call_paths',
    'dependencies',
    'snippets',
    'unresolved_refs',
    'evidence',
  ] as const;
  for (const field of arrayFields) {
    if (!isObjectArray(value[field])) return null;
  }
  if (!isRecord(value.impact) || !isRecord(value.freshness) || !isRecord(value.context_limits)) {
    return null;
  }
  const optional: {
    anchors?: readonly JsonObject[];
    anchor_path_status?: string | null;
    anchor_call_paths?: readonly JsonObject[] | null;
    unresolved_callers?: readonly CodeUnresolvedRef[];
  } = {};
  if (value.anchors !== undefined) {
    if (!isObjectArray(value.anchors)) return null;
    optional.anchors = value.anchors;
  }
  if (value.anchor_path_status !== undefined) {
    if (!isNullableString(value.anchor_path_status)) return null;
    optional.anchor_path_status = value.anchor_path_status;
  }
  if (value.anchor_call_paths !== undefined) {
    if (value.anchor_call_paths !== null && !isObjectArray(value.anchor_call_paths)) return null;
    optional.anchor_call_paths = value.anchor_call_paths;
  }
  if (value.unresolved_callers !== undefined) {
    const unresolved = parseArray(value.unresolved_callers, parseCodeUnresolvedRef);
    if (unresolved === null) return null;
    optional.unresolved_callers = unresolved;
  }
  return {
    query: value.query,
    summary: value.summary,
    relevant_symbols: value.relevant_symbols as readonly JsonObject[],
    relations: value.relations as readonly JsonObject[],
    call_paths: value.call_paths as readonly JsonObject[],
    dependencies: value.dependencies as readonly JsonObject[],
    snippets: value.snippets as readonly JsonObject[],
    impact: value.impact,
    unresolved_refs: value.unresolved_refs as readonly JsonObject[],
    evidence: value.evidence as readonly JsonObject[],
    freshness: value.freshness,
    context_limits: value.context_limits,
    ...optional,
  };
}

function parseCodeSymbolSummary(value: unknown): CodeSymbolSummary | null {
  if (!isRecord(value)) return null;
  if (
    !isString(value.id) ||
    !isString(value.kind) ||
    !isString(value.name) ||
    !isString(value.qualified_name) ||
    !isString(value.file_path) ||
    !isInteger(value.start_line)
  ) {
    return null;
  }
  return {
    id: value.id,
    kind: value.kind,
    name: value.name,
    qualified_name: value.qualified_name,
    file_path: value.file_path,
    start_line: value.start_line,
  };
}

function parseCodeSearchResult(value: unknown): CodeSearchResult | null {
  const summary = parseCodeSymbolSummary(value);
  if (summary === null || !isRecord(value) || !isNumber(value.score)) return null;
  return { ...summary, score: value.score };
}

export function parseCodeSearchResponse(value: unknown): CodeSearchResponse | null {
  if (!isRecord(value) || !isInteger(value.limit) || !isInteger(value.offset)) return null;
  const results = parseArray(value.results, parseCodeSearchResult);
  if (results === null) return null;
  return { results, limit: value.limit, offset: value.offset };
}

function parseCodeGraphNode(value: unknown): CodeGraphNode | null {
  if (!isRecord(value) || !isInteger(value.depth)) return null;
  const symbol = parseCodeSymbolSummary(value.symbol);
  if (symbol === null) return null;
  return { depth: value.depth, symbol };
}

function parseCodeEdge(value: unknown): CodeEdge | null {
  if (!isRecord(value)) return null;
  if (
    !isString(value.edge_kind) ||
    !isString(value.source_qualified_name) ||
    !isString(value.target_qualified_name) ||
    !isInteger(value.depth)
  ) {
    return null;
  }
  return {
    edge_kind: value.edge_kind,
    source_qualified_name: value.source_qualified_name,
    target_qualified_name: value.target_qualified_name,
    depth: value.depth,
  };
}

function parseGraphTail(value: UnknownRecord): {
  readonly assumptions: readonly string[];
  readonly returned_nodes: number;
  readonly returned_edges: number;
  readonly truncated: boolean;
} | null {
  if (!isStringArray(value.assumptions)) return null;
  if (!isInteger(value.returned_nodes) || !isInteger(value.returned_edges)) return null;
  if (typeof value.truncated !== 'boolean') return null;
  return {
    assumptions: value.assumptions,
    returned_nodes: value.returned_nodes,
    returned_edges: value.returned_edges,
    truncated: value.truncated,
  };
}

function parseCodeUnresolvedRef(value: unknown): CodeUnresolvedRef | null {
  if (!isRecord(value)) return null;
  if (
    !isString(value.source_id) ||
    !isString(value.source_qualified_name) ||
    !isString(value.source_file_path) ||
    !isString(value.kind) ||
    !isString(value.name) ||
    !isString(value.confidence) ||
    !isString(value.reason) ||
    !isStringArray(value.candidates) ||
    !isString(value.evidence_source) ||
    !isString(value.strategy) ||
    !isInteger(value.ref_start_line) ||
    !isInteger(value.ref_start_column) ||
    !isInteger(value.ref_end_line) ||
    !isInteger(value.ref_end_column) ||
    !isString(value.retry_state)
  ) {
    return null;
  }
  return {
    source_id: value.source_id,
    source_qualified_name: value.source_qualified_name,
    source_file_path: value.source_file_path,
    kind: value.kind,
    name: value.name,
    confidence: value.confidence,
    reason: value.reason,
    candidates: value.candidates,
    evidence_source: value.evidence_source,
    strategy: value.strategy,
    ref_start_line: value.ref_start_line,
    ref_start_column: value.ref_start_column,
    ref_end_line: value.ref_end_line,
    ref_end_column: value.ref_end_column,
    retry_state: value.retry_state,
  };
}

function parseUnresolvedCallers(
  value: UnknownRecord,
):
  | { readonly ok: true; readonly unresolved: readonly CodeUnresolvedRef[] | undefined }
  | { readonly ok: false } {
  if (value.unresolved_callers === undefined) return { ok: true, unresolved: undefined };
  const unresolved = parseArray(value.unresolved_callers, parseCodeUnresolvedRef);
  if (unresolved === null) return { ok: false };
  return { ok: true, unresolved };
}

export function parseCodeGraphResponse(value: unknown): CodeGraphResponse | null {
  if (!isRecord(value)) return null;
  const root = parseCodeSymbolSummary(value.root);
  const tail = parseGraphTail(value);
  if (root === null || tail === null) return null;
  const nodes = parseArray(value.nodes, parseCodeGraphNode);
  const relations = parseArray(value.relations, parseCodeEdge);
  if (nodes === null || relations === null) return null;
  const unresolved = parseUnresolvedCallers(value);
  if (!unresolved.ok) return null;
  return {
    root,
    nodes,
    relations,
    ...tail,
    ...(unresolved.unresolved === undefined ? {} : { unresolved_callers: unresolved.unresolved }),
  };
}

function parseCodeFreshnessBlock(value: unknown): CodeFreshnessBlock | null {
  if (!isRecord(value)) return null;
  if (!isString(value.status)) return null;
  if (typeof value.is_current !== 'boolean') return null;
  return { status: value.status, is_current: value.is_current };
}

export function parseCodeProjectRegistration(value: unknown): CodeProjectRegistration | null {
  if (!isRecord(value)) return null;
  if (!isString(value.project_id) || !isString(value.canonical_root)) return null;
  const freshness = parseCodeFreshnessBlock(value.freshness);
  if (freshness === null) return null;
  return {
    project_id: value.project_id,
    canonical_root: value.canonical_root,
    freshness,
  };
}

export function parseCodeProjectStatus(value: unknown): CodeProjectStatus | null {
  if (!isRecord(value)) return null;
  if (!isString(value.project_id) || !isString(value.canonical_root)) return null;
  const freshness = parseCodeFreshnessBlock(value.freshness);
  if (freshness === null) return null;
  return {
    project_id: value.project_id,
    canonical_root: value.canonical_root,
    freshness,
  };
}

export function parseCodeSyncResult(value: unknown): CodeSyncResult | null {
  if (!isRecord(value)) return null;
  if (!isString(value.run_id) || !isString(value.status)) return null;
  const freshness = parseCodeFreshnessBlock(value.freshness);
  if (freshness === null) return null;
  return { run_id: value.run_id, status: value.status, freshness };
}

export function parseCodeImpactResponse(value: unknown): CodeImpactResponse | null {
  if (!isRecord(value)) return null;
  const root = parseCodeSymbolSummary(value.root);
  const tail = parseGraphTail(value);
  if (root === null || tail === null) return null;
  const direct = parseArray(value.direct, parseCodeGraphNode);
  const transitive = parseArray(value.transitive, parseCodeGraphNode);
  if (direct === null || transitive === null) return null;
  const unresolved = parseUnresolvedCallers(value);
  if (!unresolved.ok) return null;
  return {
    root,
    direct,
    transitive,
    ...tail,
    ...(unresolved.unresolved === undefined ? {} : { unresolved_callers: unresolved.unresolved }),
  };
}

function isNullableInteger(value: unknown): value is number | null {
  return value === null || isInteger(value);
}

function parseCodeGuideCaller(value: unknown): CodeGuideCaller | null {
  if (!isRecord(value)) return null;
  if (
    !isString(value.qualified_name) ||
    !isString(value.file_path) ||
    !isInteger(value.start_line) ||
    !isInteger(value.end_line)
  ) {
    return null;
  }
  return {
    qualified_name: value.qualified_name,
    file_path: value.file_path,
    start_line: value.start_line,
    end_line: value.end_line,
  };
}

function parseCodeGuideRelatedTest(value: unknown): CodeGuideRelatedTest | null {
  if (!isRecord(value)) return null;
  if (
    !isString(value.name) ||
    !isString(value.path) ||
    !isInteger(value.start_line) ||
    !isInteger(value.end_line) ||
    !isString(value.evidence)
  ) {
    return null;
  }
  return {
    name: value.name,
    path: value.path,
    start_line: value.start_line,
    end_line: value.end_line,
    evidence: value.evidence,
  };
}

function parseCodeGuideCoChangedFile(value: unknown): CodeGuideCoChangedFile | null {
  if (!isRecord(value) || !isString(value.path) || !isInteger(value.commits)) return null;
  return { path: value.path, commits: value.commits };
}

function parseCodeGuideCoChange(value: unknown): CodeGuideCoChange | null {
  if (!isRecord(value)) return null;
  const files = parseArray(value.files, parseCodeGuideCoChangedFile);
  if (files === null) return null;
  if (
    !isNullableString(value.reason) ||
    !isInteger(value.inspected_commits) ||
    !isInteger(value.skipped_bulk_commits) ||
    !isString(value.label)
  ) {
    return null;
  }
  return {
    files,
    reason: value.reason,
    inspected_commits: value.inspected_commits,
    skipped_bulk_commits: value.skipped_bulk_commits,
    label: value.label,
  };
}

function parseCodeGuideDuplicateHelper(value: unknown): CodeGuideDuplicateHelper | null {
  if (!isRecord(value)) return null;
  if (
    !isString(value.label) ||
    !isString(value.name) ||
    !isString(value.qualified_name) ||
    !isString(value.file_path) ||
    !isInteger(value.start_line) ||
    !isInteger(value.end_line)
  ) {
    return null;
  }
  return {
    label: value.label,
    name: value.name,
    qualified_name: value.qualified_name,
    file_path: value.file_path,
    start_line: value.start_line,
    end_line: value.end_line,
  };
}

function parseCodeGuideReuseRule(value: unknown): CodeGuideReuseRule | null {
  if (!isRecord(value)) return null;
  if (
    !isString(value.memory_id) ||
    !isString(value.text) ||
    !isString(value.relative_path) ||
    !isString(value.qualified_name) ||
    typeof value.stale !== 'boolean' ||
    typeof value.symbol_missing !== 'boolean'
  ) {
    return null;
  }
  return {
    memory_id: value.memory_id,
    text: value.text,
    relative_path: value.relative_path,
    qualified_name: value.qualified_name,
    stale: value.stale,
    symbol_missing: value.symbol_missing,
  };
}

function parseCodeGuideItem(value: unknown): CodeGuideItem | null {
  if (!isRecord(value)) return null;
  if (
    !isString(value.qualified_name) ||
    !isString(value.kind) ||
    !isString(value.file_path) ||
    !isInteger(value.start_line) ||
    !isInteger(value.end_line) ||
    !isString(value.read_hint)
  ) {
    return null;
  }
  const callers = parseArray(value.callers, parseCodeGuideCaller);
  const tests = parseArray(value.tests, parseCodeGuideRelatedTest);
  if (callers === null || tests === null) return null;
  const token = value.evidence_token;
  if (token !== undefined && !isNullableString(token)) return null;
  const coChangedRaw = value.co_changed;
  let coChanged: CodeGuideCoChange | null = null;
  if (coChangedRaw !== undefined && coChangedRaw !== null) {
    const parsed = parseCodeGuideCoChange(coChangedRaw);
    if (parsed === null) return null;
    coChanged = parsed;
  }
  const duplicateHelpersRaw = value.duplicate_helpers;
  let duplicateHelpers: readonly CodeGuideDuplicateHelper[] = [];
  if (duplicateHelpersRaw !== undefined) {
    const parsed = parseArray(duplicateHelpersRaw, parseCodeGuideDuplicateHelper);
    if (parsed === null) return null;
    duplicateHelpers = parsed;
  }
  const reuseRulesRaw = value.reuse_rules;
  let reuseRules: readonly CodeGuideReuseRule[] = [];
  if (reuseRulesRaw !== undefined) {
    const parsed = parseArray(reuseRulesRaw, parseCodeGuideReuseRule);
    if (parsed === null) return null;
    reuseRules = parsed;
  }
  return {
    qualified_name: value.qualified_name,
    kind: value.kind,
    file_path: value.file_path,
    start_line: value.start_line,
    end_line: value.end_line,
    read_hint: value.read_hint,
    evidence_token: token === undefined ? null : token,
    callers,
    tests,
    co_changed: coChanged,
    duplicate_helpers: duplicateHelpers,
    reuse_rules: reuseRules,
  };
}

export function parseCodeGuideResponse(value: unknown): CodeGuideResponse | null {
  if (!isRecord(value)) return null;
  let primary: CodeGuideItem | null = null;
  if (value.primary !== null && value.primary !== undefined) {
    const parsed = parseCodeGuideItem(value.primary);
    if (parsed === null) return null;
    primary = parsed;
  }
  const secondary = parseArray(value.secondary, parseCodeGuideItem);
  if (secondary === null) return null;
  if (
    !isInteger(value.shown) ||
    !isInteger(value.total) ||
    typeof value.partial !== 'boolean' ||
    !isNullableString(value.partial_reason) ||
    !isRecord(value.freshness) ||
    !isString(value.text)
  ) {
    return null;
  }
  return {
    primary,
    secondary,
    shown: value.shown,
    total: value.total,
    partial: value.partial,
    partial_reason: value.partial_reason,
    freshness: value.freshness,
    text: value.text,
  };
}

export function parseCodeEvidenceValidation(value: unknown): CodeEvidenceValidation | null {
  if (!isRecord(value)) return null;
  if (
    typeof value.valid !== 'boolean' ||
    !isNullableString(value.reason) ||
    !isNullableString(value.project_id) ||
    !isNullableString(value.path) ||
    !isNullableInteger(value.start_line) ||
    !isNullableInteger(value.end_line) ||
    !isNullableString(value.current_sha256)
  ) {
    return null;
  }
  return {
    valid: value.valid,
    reason: value.reason,
    project_id: value.project_id,
    path: value.path,
    start_line: value.start_line,
    end_line: value.end_line,
    current_sha256: value.current_sha256,
  };
}

function parseCitation(value: unknown): Citation | null {
  if (!isRecord(value)) return null;
  if (!isString(value.citation_id) || !isOneOf(value.kind, CONTEXT_KINDS)) return null;
  if (!isString(value.label)) return null;
  if (!(value.locator === null || isString(value.locator))) return null;
  return {
    citation_id: value.citation_id,
    kind: value.kind,
    label: value.label,
    locator: value.locator,
  };
}

function parseContextPackage(value: unknown): ContextPackage | null {
  if (!isRecord(value)) return null;
  if (!isRecord(value.items_by_section)) return null;
  const sections: Record<string, readonly JsonObject[]> = {};
  for (const [key, items] of Object.entries(value.items_by_section)) {
    if (!isObjectArray(items)) return null;
    sections[key] = items;
  }
  const citations = parseArray(value.citations, parseCitation);
  if (citations === null || !isRecord(value.budget)) return null;
  if (!isStringArray(value.recoverable_pointers)) return null;
  if (!isString(value.algorithm_version) || !isInteger(value.pip_version)) return null;
  if (!isString(value.context_hash)) return null;
  return {
    items_by_section: sections,
    citations,
    budget: value.budget,
    recoverable_pointers: value.recoverable_pointers,
    algorithm_version: value.algorithm_version,
    pip_version: value.pip_version,
    context_hash: value.context_hash,
  };
}

function parseBuildDiagnostics(value: unknown): BuildDiagnostics | null {
  if (!isRecord(value)) return null;
  if (
    !isString(value.algorithm_version) ||
    !isInteger(value.pip_version) ||
    !isObjectArray(value.channels) ||
    !isInteger(value.fused_candidates) ||
    !isInteger(value.scope_violations_dropped) ||
    !isInteger(value.redactions)
  ) {
    return null;
  }
  return {
    algorithm_version: value.algorithm_version,
    pip_version: value.pip_version,
    channels: value.channels,
    fused_candidates: value.fused_candidates,
    scope_violations_dropped: value.scope_violations_dropped,
    redactions: value.redactions,
  };
}

export function parseContextBuildResponse(value: unknown): ContextBuildResponse | null {
  if (!isRecord(value)) return null;
  const contextPackage = parseContextPackage(value.package);
  const diagnostics = parseBuildDiagnostics(value.diagnostics);
  if (contextPackage === null || diagnostics === null) return null;
  return { package: contextPackage, diagnostics };
}

function parseDictamen(value: unknown): Dictamen | null {
  if (!isRecord(value)) return null;
  if (
    !isString(value.question) ||
    !isString(value.context_and_constraints) ||
    !isObjectArray(value.alternatives_considered) ||
    !isStringArray(value.evidence_and_sources) ||
    !isString(value.evaluation_and_risks) ||
    !isString(value.recommendation) ||
    !isOneOf(value.confidence, ADVISOR_CONFIDENCES) ||
    value.authority_required !== 'USER' ||
    !isOneOf(value.intervention_level, INTERVENTION_LEVELS) ||
    !isInteger(value.pip_version) ||
    !isRecord(value.effective_config) ||
    !isString(value.context_hash) ||
    !isString(value.generator_id) ||
    !isString(value.generator_version)
  ) {
    return null;
  }
  return {
    question: value.question,
    context_and_constraints: value.context_and_constraints,
    alternatives_considered: value.alternatives_considered,
    evidence_and_sources: value.evidence_and_sources,
    evaluation_and_risks: value.evaluation_and_risks,
    recommendation: value.recommendation,
    confidence: value.confidence,
    authority_required: 'USER',
    intervention_level: value.intervention_level,
    pip_version: value.pip_version,
    effective_config: value.effective_config,
    context_hash: value.context_hash,
    generator_id: value.generator_id,
    generator_version: value.generator_version,
  };
}

export function parseAdvisorEvaluateResponse(value: unknown): AdvisorEvaluateResponse | null {
  if (!isRecord(value)) return null;
  if (!isString(value.verdict_id) || !isOneOf(value.status, VERDICT_STATUSES)) return null;
  const dictamen = parseDictamen(value.dictamen);
  if (dictamen === null) return null;
  if (!isOneOf(value.intervention_level, INTERVENTION_LEVELS)) return null;
  if (!isString(value.context_hash)) return null;
  const citations = parseArray(value.citations, parseCitation);
  if (citations === null || !isInteger(value.pip_version)) return null;
  if (!isString(value.generator_id) || !isString(value.generator_version)) return null;
  let diagnosticsUnavailable = false;
  if (value.context_diagnostics_unavailable !== undefined) {
    if (typeof value.context_diagnostics_unavailable !== 'boolean') return null;
    diagnosticsUnavailable = value.context_diagnostics_unavailable;
  }
  let diagnostics: JsonObject | null = null;
  if (value.diagnostics !== undefined && value.diagnostics !== null) {
    if (!isRecord(value.diagnostics)) return null;
    diagnostics = value.diagnostics;
  }
  return {
    verdict_id: value.verdict_id,
    status: value.status,
    dictamen,
    intervention_level: value.intervention_level,
    context_hash: value.context_hash,
    citations,
    pip_version: value.pip_version,
    generator_id: value.generator_id,
    generator_version: value.generator_version,
    context_diagnostics_unavailable: diagnosticsUnavailable,
    diagnostics,
  };
}

function parseVerdict(value: unknown): Verdict | null {
  if (!isRecord(value)) return null;
  if (
    !isString(value.id) ||
    !isString(value.tenant_id) ||
    !isString(value.project_id) ||
    !isString(value.created_at) ||
    !isString(value.question) ||
    !isOneOf(value.impact, IMPACTS) ||
    !isOneOf(value.status, VERDICT_STATUSES) ||
    !isOneOf(value.confidence, ADVISOR_CONFIDENCES) ||
    !isOneOf(value.intervention_level, INTERVENTION_LEVELS) ||
    !isString(value.context_hash) ||
    !isInteger(value.pip_version) ||
    !isRecord(value.effective_config) ||
    !isString(value.generator_id) ||
    !isString(value.generator_version) ||
    !isString(value.output_hash)
  ) {
    return null;
  }
  const dictamen = parseDictamen(value.dictamen);
  if (dictamen === null) return null;
  return {
    id: value.id,
    tenant_id: value.tenant_id,
    project_id: value.project_id,
    created_at: value.created_at,
    question: value.question,
    impact: value.impact,
    status: value.status,
    confidence: value.confidence,
    intervention_level: value.intervention_level,
    dictamen,
    context_hash: value.context_hash,
    pip_version: value.pip_version,
    effective_config: value.effective_config,
    generator_id: value.generator_id,
    generator_version: value.generator_version,
    output_hash: value.output_hash,
  };
}

export function parseVerdictListResponse(value: unknown): VerdictListResponse | null {
  if (!isRecord(value)) return null;
  if (!isString(value.project_id)) return null;
  if (!(value.status === null || isOneOf(value.status, VERDICT_STATUSES))) return null;
  if (!isInteger(value.total) || !isInteger(value.limit) || !isInteger(value.offset)) return null;
  const results = parseArray(value.results, parseVerdict);
  if (results === null) return null;
  return {
    project_id: value.project_id,
    status: value.status,
    total: value.total,
    limit: value.limit,
    offset: value.offset,
    results,
  };
}

export function parseDecisionResponse(value: unknown): DecisionResponse | null {
  if (!isRecord(value)) return null;
  if (
    !isString(value.id) ||
    !isString(value.tenant_id) ||
    !isString(value.project_id) ||
    !isString(value.verdict_id) ||
    !isString(value.decided_by) ||
    !isOneOf(value.outcome, DECISION_OUTCOMES) ||
    !isString(value.reason) ||
    !isString(value.created_at)
  ) {
    return null;
  }
  return {
    id: value.id,
    tenant_id: value.tenant_id,
    project_id: value.project_id,
    verdict_id: value.verdict_id,
    decided_by: value.decided_by,
    outcome: value.outcome,
    reason: value.reason,
    created_at: value.created_at,
  };
}

function parseProposalOperation(value: unknown): ProposalOperation | null {
  if (!isRecord(value) || !isOneOf(value.op, PROPOSAL_OPERATIONS)) return null;
  const parsed: Record<string, unknown> = { op: value.op };
  for (const field of ['memory_id', 'version_id', 'content', 'reason', 'since'] as const) {
    if (value[field] === undefined) continue;
    if (!isString(value[field])) return null;
    parsed[field] = value[field];
  }
  if (value.kind !== undefined) {
    if (!isOneOf(value.kind, MEMORY_KINDS)) return null;
    parsed.kind = value.kind;
  }
  if (value.topic_key !== undefined) {
    if (!isNullableString(value.topic_key)) return null;
    parsed.topic_key = value.topic_key;
  }
  if (value.applies_to !== undefined) {
    if (!isNullableStringArray(value.applies_to)) return null;
    parsed.applies_to = value.applies_to;
  }
  if (value.evidence_refs !== undefined) {
    if (!isStringArray(value.evidence_refs)) return null;
    parsed.evidence_refs = value.evidence_refs;
  }
  if (value.excerpt !== undefined) {
    if (!isNullableString(value.excerpt)) return null;
    parsed.excerpt = value.excerpt;
  }
  if (value.sources !== undefined) {
    if (!Array.isArray(value.sources)) return null;
    const sources: { readonly memory_id: string; readonly version_id: string }[] = [];
    for (const source of value.sources) {
      if (!isRecord(source) || !isString(source.memory_id) || !isString(source.version_id)) {
        return null;
      }
      sources.push({ memory_id: source.memory_id, version_id: source.version_id });
    }
    parsed.sources = sources;
  }
  return parsed as unknown as ProposalOperation;
}

function isProposalTier(value: unknown): value is ProposalTier {
  return value === 2 || value === 3;
}

function parseMemoryProposal(value: unknown): MemoryProposal | null {
  if (!isRecord(value)) return null;
  if (
    !isString(value.id) ||
    !isString(value.tenant_id) ||
    !isString(value.project_id) ||
    !isOneOf(value.origin, PROPOSAL_ORIGINS) ||
    !isOneOf(value.status, PROPOSAL_STATUSES) ||
    !isProposalTier(value.tier) ||
    !isString(value.summary) ||
    !Array.isArray(value.operations) ||
    !isStringRecord(value.base_versions) ||
    !isString(value.created_at) ||
    !isNullableString(value.decided_at) ||
    !isNullableString(value.decided_by)
  ) {
    return null;
  }
  const operations = parseArray(value.operations, parseProposalOperation);
  if (operations === null) return null;
  if (value.operations_digest !== undefined && !isString(value.operations_digest)) return null;
  return {
    id: value.id,
    tenant_id: value.tenant_id,
    project_id: value.project_id,
    origin: value.origin,
    status: value.status,
    tier: value.tier,
    summary: value.summary,
    operations,
    ...(value.operations_digest === undefined
      ? {}
      : { operations_digest: value.operations_digest }),
    base_versions: value.base_versions,
    created_at: value.created_at,
    decided_at: value.decided_at,
    decided_by: value.decided_by,
  };
}

function parseCuratorModelMemory(value: unknown): CuratorModelMemoryPayload | null {
  if (!isRecord(value)) return null;
  if (
    !isString(value.memory_id) ||
    !isString(value.content) ||
    !isString(value.memory_type) ||
    !isOneOf(value.kind, MEMORY_KINDS) ||
    !isNullableString(value.topic_key)
  ) {
    return null;
  }
  return {
    memory_id: value.memory_id,
    content: value.content,
    memory_type: value.memory_type,
    kind: value.kind,
    topic_key: value.topic_key,
  };
}

export function parseCuratorModelRequestResponse(
  value: unknown,
): CuratorModelRequestResponse | null {
  if (!isRecord(value)) return null;
  if (
    !isString(value.tenant_id) ||
    !isString(value.project_id) ||
    !isString(value.profile_id) ||
    !isRecord(value.request)
  ) {
    return null;
  }
  const request = value.request;
  if (!isString(request.task) || !Array.isArray(request.candidates)) return null;
  if (!isStringArray(request.excerpts)) return null;
  const memory = parseCuratorModelMemory(request.memory);
  const candidates = parseArray(request.candidates, parseCuratorModelMemory);
  if (memory === null || candidates === null) return null;
  return {
    tenant_id: value.tenant_id,
    project_id: value.project_id,
    profile_id: value.profile_id,
    request: {
      task: request.task,
      memory,
      candidates,
      excerpts: request.excerpts,
    },
  };
}

export function parseCuratorModelDraftResponse(value: unknown): CuratorModelDraftResponse | null {
  if (!isRecord(value)) return null;
  if (
    !isString(value.tenant_id) ||
    !isString(value.project_id) ||
    !Array.isArray(value.proposals)
  ) {
    return null;
  }
  const proposals = parseArray(value.proposals, parseMemoryProposal);
  if (proposals === null) return null;
  return { tenant_id: value.tenant_id, project_id: value.project_id, proposals };
}

export function parseProposalResponse(value: unknown): MemoryProposal | null {
  return parseMemoryProposal(value);
}

export function parseProposalListResponse(value: unknown): ProposalListResponse | null {
  if (!isRecord(value)) return null;
  const proposals = parseArray(value.proposals, parseMemoryProposal);
  if (proposals === null) return null;
  return { proposals };
}

export function parseProposalDecisionResponse(value: unknown): ProposalDecisionResponse | null {
  if (!isRecord(value)) return null;
  const proposal = parseMemoryProposal(value.proposal);
  if (proposal === null) return null;
  if (!isStringArray(value.changed_memory_ids)) return null;
  if (!isNullableString(value.stale_memory_id)) return null;
  return {
    proposal,
    changed_memory_ids: value.changed_memory_ids,
    stale_memory_id: value.stale_memory_id,
  };
}

function parseTier2DigestEntry(value: unknown): Tier2DigestEntry | null {
  if (!isRecord(value)) return null;
  if (
    !isString(value.proposal_id) ||
    !isString(value.summary) ||
    !isString(value.applied_at) ||
    !isString(value.window_end) ||
    typeof value.undo_available !== 'boolean'
  ) {
    return null;
  }
  const operations = parseArray(value.operations, parseProposalOperation);
  const trust = parseArray(value.evidence_trust, (item) =>
    isOneOf(item, SOURCE_TRUSTS) ? item : null,
  );
  if (operations === null || trust === null) return null;
  return {
    proposal_id: value.proposal_id,
    summary: value.summary,
    operations,
    evidence_trust: trust,
    applied_at: value.applied_at,
    window_end: value.window_end,
    undo_available: value.undo_available,
  };
}

export function parseTier2DigestResponse(value: unknown): Tier2Digest | null {
  if (!isRecord(value)) return null;
  if (
    !isString(value.tenant_id) ||
    !isString(value.project_id) ||
    !isString(value.generated_at) ||
    !isInteger(value.limit) ||
    value.limit < 1
  ) {
    return null;
  }
  const entries = parseArray(value.entries, parseTier2DigestEntry);
  if (entries === null) return null;
  return {
    tenant_id: value.tenant_id,
    project_id: value.project_id,
    generated_at: value.generated_at,
    limit: value.limit,
    entries,
  };
}

export function parseTier2ConfigResponse(value: unknown): Tier2Config | null {
  if (!isRecord(value)) return null;
  if (
    !isString(value.tenant_id) ||
    !isString(value.project_id) ||
    typeof value.enabled !== 'boolean' ||
    !isInteger(value.veto_window_seconds) ||
    !isNullableString(value.updated_at) ||
    !isNullableString(value.updated_by)
  ) {
    return null;
  }
  return {
    tenant_id: value.tenant_id,
    project_id: value.project_id,
    enabled: value.enabled,
    veto_window_seconds: value.veto_window_seconds,
    updated_at: value.updated_at,
    updated_by: value.updated_by,
  };
}

function parseMemoryHistoryEntry(value: unknown): MemoryHistoryEntry | null {
  if (!isRecord(value)) return null;
  if (
    !isString(value.memory_id) ||
    !isString(value.tenant_id) ||
    !isString(value.project_id) ||
    !isOneOf(value.kind, MEMORY_KINDS) ||
    !isNullableString(value.topic_key) ||
    !isOneOf(value.state, MEMORY_STATES) ||
    !isNullableString(value.content) ||
    !isNullableString(value.valid_from) ||
    !isNullableString(value.valid_to) ||
    !isNullableString(value.superseded_by) ||
    !isNullableStringArray(value.applies_to) ||
    !(value.suggested_kind === null || isOneOf(value.suggested_kind, MEMORY_KINDS))
  ) {
    return null;
  }
  return {
    memory_id: value.memory_id,
    tenant_id: value.tenant_id,
    project_id: value.project_id,
    kind: value.kind,
    topic_key: value.topic_key,
    state: value.state,
    content: value.content,
    valid_from: value.valid_from,
    valid_to: value.valid_to,
    superseded_by: value.superseded_by,
    applies_to: value.applies_to,
    suggested_kind: value.suggested_kind,
  };
}

export function parseMemoryHistoryResponse(value: unknown): MemoryHistoryResponse | null {
  if (!isRecord(value)) return null;
  const entries = parseArray(value.entries, parseMemoryHistoryEntry);
  if (entries === null) return null;
  return { entries };
}

export function parseSpendEntriesResponse(value: unknown): SpendEntriesResponse | null {
  if (!isRecord(value)) return null;
  if (!isInteger(value.accepted) || !isInteger(value.duplicates)) return null;
  return { accepted: value.accepted, duplicates: value.duplicates };
}

export function parseMemoryOriginDeleteResponse(value: unknown): MemoryOriginDeleteResponse | null {
  if (!isRecord(value)) return null;
  if (
    !isString(value.session_id) ||
    !isString(value.tenant_id) ||
    !isString(value.project_id) ||
    !isStringArray(value.deleted_memory_ids) ||
    !isStringArray(value.kept_memory_ids) ||
    !isInteger(value.removed_evidence) ||
    !isInteger(value.removed_sources) ||
    !isInteger(value.updated_proposals) ||
    !isInteger(value.updated_verdicts) ||
    !isInteger(value.removed_verdict_evidence) ||
    !isInteger(value.removed_supersede_rows) ||
    !isString(value.audit_event_id)
  ) {
    return null;
  }
  return {
    session_id: value.session_id,
    tenant_id: value.tenant_id,
    project_id: value.project_id,
    deleted_memory_ids: value.deleted_memory_ids,
    kept_memory_ids: value.kept_memory_ids,
    removed_evidence: value.removed_evidence,
    removed_sources: value.removed_sources,
    updated_proposals: value.updated_proposals,
    updated_verdicts: value.updated_verdicts,
    removed_verdict_evidence: value.removed_verdict_evidence,
    removed_supersede_rows: value.removed_supersede_rows,
    audit_event_id: value.audit_event_id,
  };
}
