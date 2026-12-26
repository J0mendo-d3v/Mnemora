import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';

interface OpenApiSchema {
  $ref?: string;
  properties?: Record<string, unknown>;
  items?: OpenApiSchema;
  anyOf?: OpenApiSchema[];
  allOf?: OpenApiSchema[];
}

interface OpenApiOperation {
  parameters?: { name: string; in?: string }[];
  requestBody?: {
    content?: Record<string, { schema?: OpenApiSchema }>;
  };
  responses?: Record<string, { content?: Record<string, { schema?: OpenApiSchema }> }>;
}

interface OpenApiDocument {
  paths: Record<string, Record<string, OpenApiOperation>>;
  components: { schemas: Record<string, OpenApiSchema> };
}

const doc = JSON.parse(
  readFileSync(new URL('../../../contracts/openapi.json', import.meta.url), 'utf8'),
) as OpenApiDocument;

const schemaFields: Record<string, string[]> = {
  CaptureEventsRequest: ['project_id', 'events'],
  CaptureEventRequest: [
    'session_id',
    'source',
    'seq',
    'event_type',
    'occurred_at',
    'harness',
    'actor',
    'tool_name',
    'outcome',
    'duration_ms',
    'path_refs',
    'counts',
    'evidence_ref',
  ],
  CaptureEventsResponse: [
    'accepted',
    'duplicates',
    'redactions',
    'watermarks',
    'gaps',
    'out_of_order',
  ],
  CaptureWatermarkModel: ['session_id', 'source', 'last_seq', 'last_contiguous_seq'],
  CaptureSeqReportModel: ['source', 'seq', 'last_seq_before', 'last_contiguous_seq'],
  CaptureSessionListResponse: ['project_id', 'limit', 'offset', 'results'],
  CaptureSessionModel: [
    'tenant_id',
    'project_id',
    'session_id',
    'harness',
    'first_seen_at',
    'last_seen_at',
    'ended_at',
    'event_count',
  ],
  CaptureSnapshotResponse: [
    'algorithm_version',
    'tenant_id',
    'project_id',
    'session_id',
    'started_at',
    'ended_at',
    'event_counts',
    'tool_counts',
    'tool_failure_counts',
    'modified_files',
    'modified_files_total',
    'compaction_count',
    'last_seq_by_source',
    'sources_total',
    'sources_truncated',
    'pending_verdicts',
    'snapshot_hash',
  ],
  ReadyResponse: ['status', 'migrations'],
  NotReadyResponse: ['status', 'reason'],
  CuratorModelRequestRequest: ['project_id', 'memory_id', 'candidate_ids', 'profile'],
  CuratorModelProfileRequest: ['provider_id', 'model_id', 'reasoning_effort'],
  CuratorModelRequestResponse: ['tenant_id', 'project_id', 'profile_id', 'request'],
  CuratorModelDraftRequest: ['project_id', 'memory_id', 'candidate_ids', 'profile', 'response'],
  CuratorModelDraftResponse: ['tenant_id', 'project_id', 'proposals'],
  CuratorModelResponse: ['relations', 'kind', 'topic_key'],
  MemoryIngestRequest: [
    'project_id',
    'memory_type',
    'content',
    'actor',
    'session_id',
    'harness',
    'timestamp',
    'event_type',
    'idempotency_key',
    'confidence',
    'evidence_refs',
    'evidence_type',
    'source_type',
    'artifact_ref',
  ],
  MemoryIngestResponse: ['memory_id', 'state', 'duplicate'],
  MemorySearchResponse: ['results'],
  MemorySearchResult: [
    'memory_id',
    'tenant_id',
    'project_id',
    'memory_type',
    'state',
    'confidence',
    'content',
    'score',
    'scope',
  ],
  MemoryDetailResponse: [
    'memory_id',
    'tenant_id',
    'project_id',
    'memory_type',
    'state',
    'confidence',
    'content',
    'version_id',
    'version_number',
  ],
  MemorySessionIndexResponse: [
    'tenant_id',
    'project_id',
    'text',
    'current_count',
    'candidate_count',
    'items',
  ],
  SessionIndexItem: ['ref', 'memory_id', 'kind', 'content', 'valid_from', 'scope'],
  FirstTurnSignalResponse: [
    'tenant_id',
    'project_id',
    'pending_proposals',
    'changed_anchored_memories',
  ],
  CodeExploreRequest: [
    'query',
    'focus_paths',
    'focus_symbols',
    'max_bytes',
    'max_chars',
    'max_depth',
    'max_edges',
    'max_nodes',
    'max_snippet_lines',
    'max_snippets',
    'unresolved_limit',
  ],
  CodeExploreResponseModel: [
    'query',
    'summary',
    'relevant_symbols',
    'relations',
    'call_paths',
    'dependencies',
    'snippets',
    'impact',
    'unresolved_refs',
    'evidence',
    'freshness',
    'context_limits',
  ],
  CodeSearchResponseModel: ['results', 'limit', 'offset'],
  CodeGraphResponseModel: [
    'root',
    'nodes',
    'relations',
    'assumptions',
    'returned_nodes',
    'returned_edges',
    'truncated',
    'unresolved_callers',
  ],
  CodeImpactResponseModel: [
    'root',
    'direct',
    'transitive',
    'assumptions',
    'returned_nodes',
    'returned_edges',
    'truncated',
    'unresolved_callers',
  ],
  CodeUnresolvedModel: [
    'source_id',
    'source_qualified_name',
    'source_file_path',
    'kind',
    'name',
    'confidence',
    'reason',
    'candidates',
    'evidence_source',
    'strategy',
    'ref_start_line',
    'ref_start_column',
    'ref_end_line',
    'ref_end_column',
    'retry_state',
  ],
  ContextBuildRequest: [
    'project_id',
    'query',
    'budget_bytes',
    'channels',
    'date_from',
    'date_to',
    'focus_paths',
    'focus_symbols',
    'languages',
    'source_kinds',
    'state_filter',
  ],
  ContextBuildResponse: ['package', 'diagnostics'],
  ContextPackageModel: [
    'items_by_section',
    'citations',
    'budget',
    'recoverable_pointers',
    'algorithm_version',
    'pip_version',
    'context_hash',
  ],
  BuildDiagnosticsModel: [
    'algorithm_version',
    'pip_version',
    'channels',
    'fused_candidates',
    'scope_violations_dropped',
    'redactions',
  ],
  CitationModel: ['citation_id', 'kind', 'label', 'locator'],
  AdvisorEvaluateRequest: [
    'project_id',
    'question',
    'alternatives',
    'impact',
    'context_budget_bytes',
  ],
  AdvisorEvaluateResponse: [
    'verdict_id',
    'status',
    'dictamen',
    'intervention_level',
    'context_hash',
    'citations',
    'pip_version',
    'generator_id',
    'generator_version',
    'context_diagnostics_unavailable',
    'diagnostics',
  ],
  DictamenModel: [
    'question',
    'context_and_constraints',
    'alternatives_considered',
    'evidence_and_sources',
    'evaluation_and_risks',
    'recommendation',
    'confidence',
    'authority_required',
    'intervention_level',
    'pip_version',
    'effective_config',
    'context_hash',
    'generator_id',
    'generator_version',
  ],
  VerdictListResponse: ['project_id', 'status', 'total', 'limit', 'offset', 'results'],
  VerdictResponseModel: [
    'id',
    'tenant_id',
    'project_id',
    'created_at',
    'question',
    'impact',
    'status',
    'confidence',
    'intervention_level',
    'dictamen',
    'context_hash',
    'pip_version',
    'effective_config',
    'generator_id',
    'generator_version',
    'output_hash',
  ],
  DecisionRequest: ['outcome', 'reason'],
  DecisionResponse: [
    'id',
    'tenant_id',
    'project_id',
    'verdict_id',
    'decided_by',
    'outcome',
    'reason',
    'created_at',
  ],
  SpendEntriesRequest: ['project_id', 'entries'],
  SpendEntriesResponse: ['accepted', 'duplicates'],
  SpendEntryRequest: [
    'entry_id',
    'session_id',
    'source',
    'feature',
    'reason_code',
    'characters',
    'created_at',
    'actual_tokens',
    'used',
  ],
  ProposalResponse: ['id', 'status', 'summary', 'operations', 'operations_digest'],
  ProposalDecisionRequest: ['actor', 'idempotency_key', 'operations_digest'],
  ProposalDecisionResponse: ['proposal', 'changed_memory_ids', 'stale_memory_id'],
};

interface OperationCheck {
  path: string;
  method: string;
  params: string[];
  request?: { schema: string };
  response: { status: string; schema: string };
}

const checks: OperationCheck[] = [
  {
    path: '/ready',
    method: 'get',
    params: [],
    response: { status: '200', schema: 'ReadyResponse' },
  },
  {
    path: '/v1/capture/events',
    method: 'post',
    params: [],
    request: { schema: 'CaptureEventsRequest' },
    response: { status: '200', schema: 'CaptureEventsResponse' },
  },
  {
    path: '/v1/capture/sessions',
    method: 'get',
    params: ['project_id', 'limit', 'offset'],
    response: { status: '200', schema: 'CaptureSessionListResponse' },
  },
  {
    path: '/v1/capture/sessions/{session_id}/snapshot',
    method: 'get',
    params: ['session_id', 'project_id'],
    response: { status: '200', schema: 'CaptureSnapshotResponse' },
  },
  {
    path: '/v1/memory/search',
    method: 'get',
    params: ['q', 'project_id', 'limit'],
    response: { status: '200', schema: 'MemorySearchResponse' },
  },
  {
    path: '/v1/memory/{memory_id}',
    method: 'get',
    params: ['memory_id', 'project_id'],
    response: { status: '200', schema: 'MemoryDetailResponse' },
  },
  {
    path: '/v1/memory/session-index',
    method: 'get',
    params: ['project_id'],
    response: { status: '200', schema: 'MemorySessionIndexResponse' },
  },
  {
    path: '/v1/memory/first-turn',
    method: 'get',
    params: ['project_id'],
    response: { status: '200', schema: 'FirstTurnSignalResponse' },
  },
  {
    path: '/v1/memory/proposals/model-requests',
    method: 'post',
    params: [],
    request: { schema: 'CuratorModelRequestRequest' },
    response: { status: '200', schema: 'CuratorModelRequestResponse' },
  },
  {
    path: '/v1/memory/proposals/model-drafts',
    method: 'post',
    params: [],
    request: { schema: 'CuratorModelDraftRequest' },
    response: { status: '201', schema: 'CuratorModelDraftResponse' },
  },
  {
    path: '/v1/memory/ingest',
    method: 'post',
    params: [],
    request: { schema: 'MemoryIngestRequest' },
    response: { status: '200', schema: 'MemoryIngestResponse' },
  },
  {
    path: '/v1/projects/{project_id}/code/explore',
    method: 'post',
    params: ['project_id'],
    request: { schema: 'CodeExploreRequest' },
    response: { status: '200', schema: 'CodeExploreResponseModel' },
  },
  {
    path: '/v1/projects/{project_id}/code/search',
    method: 'get',
    params: ['project_id', 'q', 'limit', 'path_prefix'],
    response: { status: '200', schema: 'CodeSearchResponseModel' },
  },
  {
    path: '/v1/projects/{project_id}/code/callers',
    method: 'get',
    params: ['project_id', 'qualified_name', 'max_nodes'],
    response: { status: '200', schema: 'CodeGraphResponseModel' },
  },
  {
    path: '/v1/projects/{project_id}/code/callees',
    method: 'get',
    params: ['project_id', 'qualified_name', 'max_nodes'],
    response: { status: '200', schema: 'CodeGraphResponseModel' },
  },
  {
    path: '/v1/projects/{project_id}/code/impact',
    method: 'get',
    params: ['project_id', 'qualified_name', 'max_nodes'],
    response: { status: '200', schema: 'CodeImpactResponseModel' },
  },
  {
    path: '/v1/context/build',
    method: 'post',
    params: [],
    request: { schema: 'ContextBuildRequest' },
    response: { status: '200', schema: 'ContextBuildResponse' },
  },
  {
    path: '/v1/advisor/evaluate',
    method: 'post',
    params: [],
    request: { schema: 'AdvisorEvaluateRequest' },
    response: { status: '200', schema: 'AdvisorEvaluateResponse' },
  },
  {
    path: '/v1/advisor/verdicts',
    method: 'get',
    params: ['project_id', 'status', 'limit'],
    response: { status: '200', schema: 'VerdictListResponse' },
  },
  {
    path: '/v1/advisor/verdicts/{verdict_id}/decision',
    method: 'post',
    params: ['verdict_id', 'project_id'],
    request: { schema: 'DecisionRequest' },
    response: { status: '200', schema: 'DecisionResponse' },
  },
  {
    path: '/v1/memory/proposals/{proposal_id}/apply',
    method: 'post',
    params: ['proposal_id', 'project_id'],
    request: { schema: 'ProposalDecisionRequest' },
    response: { status: '200', schema: 'ProposalDecisionResponse' },
  },
  {
    path: '/v1/spend',
    method: 'post',
    params: [],
    request: { schema: 'SpendEntriesRequest' },
    response: { status: '200', schema: 'SpendEntriesResponse' },
  },
];

function refName(schema: OpenApiSchema | undefined): string | null {
  const ref = schema?.$ref;
  if (typeof ref !== 'string') return null;
  const prefix = '#/components/schemas/';
  return ref.startsWith(prefix) ? ref.slice(prefix.length) : null;
}

describe('OpenAPI contract guard', () => {
  it('covers every schema field the client relies on', () => {
    for (const [schemaName, fields] of Object.entries(schemaFields)) {
      const schema = doc.components.schemas[schemaName];
      expect(schema, schemaName).toBeDefined();
      const properties = schema?.properties ?? {};
      for (const field of fields) {
        expect(properties, `${schemaName}.${field}`).toHaveProperty(field);
      }
    }
  });

  it('covers every path, method, parameter and payload schema used by the client', () => {
    for (const check of checks) {
      const pathItem = doc.paths[check.path];
      expect(pathItem, check.path).toBeDefined();
      const operation = pathItem?.[check.method];
      expect(operation, `${check.method} ${check.path}`).toBeDefined();
      const params = new Set((operation?.parameters ?? []).map((param) => param.name));
      for (const param of check.params) {
        expect(params, `${check.method} ${check.path} param ${param}`).toContain(param);
      }
      if (check.request) {
        const bodySchema = operation?.requestBody?.content?.['application/json']?.schema;
        expect(refName(bodySchema), `${check.path} request schema`).toBe(check.request.schema);
      }
      const responseSchema =
        operation?.responses?.[check.response.status]?.content?.['application/json']?.schema;
      expect(refName(responseSchema), `${check.path} response schema`).toBe(check.response.schema);
    }
  });
});
