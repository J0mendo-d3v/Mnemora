import type { CaptureEvent, MemoryIngestRequest } from '../src/contracts';

export const sampleTimestamp = '2026-02-03T12:00:05+00:00';

export const sampleCaptureEvent = {
  session_id: 'sess-1',
  source: 'pi',
  seq: 1,
  event_type: 'TOOL_EXECUTED',
  occurred_at: sampleTimestamp,
  harness: 'pi',
  actor: 'developer',
  tool_name: 'read',
  outcome: 'OK',
  duration_ms: 12,
  path_refs: ['src/example.py'],
  counts: { files: 1 },
} satisfies CaptureEvent;

export const sampleCaptureResponse = {
  accepted: 1,
  duplicates: 0,
  redactions: 0,
  watermarks: [{ session_id: 'sess-1', source: 'pi', last_seq: 1, last_contiguous_seq: 1 }],
  gaps: [],
  out_of_order: [],
};

export const sampleSnapshot = {
  algorithm_version: 1,
  tenant_id: 'default',
  project_id: 'proj',
  session_id: 'sess-1',
  started_at: sampleTimestamp,
  ended_at: null,
  event_counts: { TOOL_EXECUTED: 1 },
  tool_counts: { read: 1 },
  tool_failure_counts: {},
  modified_files: ['src/example.py'],
  modified_files_total: 1,
  compaction_count: 0,
  last_seq_by_source: { pi: 1 },
  sources_total: 1,
  sources_truncated: false,
  pending_verdicts: 0,
  snapshot_hash: 'a'.repeat(64),
};

export const sampleSession = {
  tenant_id: 'default',
  project_id: 'proj',
  session_id: 'sess-1',
  harness: 'pi',
  first_seen_at: sampleTimestamp,
  last_seen_at: sampleTimestamp,
  ended_at: null,
  event_count: 2,
};

export const sampleSessionList = {
  project_id: 'proj',
  limit: 20,
  offset: 0,
  results: [sampleSession],
};

export const sampleReady = { status: 'ready', migrations: 11 };

export const sampleMemoryIngest = { memory_id: 'mem-1', state: 'CANDIDATE', duplicate: false };

export const sampleMemorySearch = {
  results: [
    {
      memory_id: 'mem-1',
      tenant_id: 'default',
      project_id: 'proj',
      memory_type: 'PROJECT_MEMORY',
      state: 'ACTIVE',
      confidence: 'HIGH',
      content: 'note',
      score: 0.5,
      scope: 'project',
    },
  ],
};

export const sampleMemoryDetail = {
  memory_id: 'mem-1',
  tenant_id: 'default',
  project_id: 'proj',
  memory_type: 'PROJECT_MEMORY',
  state: 'ACTIVE',
  confidence: 'HIGH',
  content: 'note',
  version_id: 'v1',
  version_number: 1,
};

export const sampleCodeExplore = {
  query: 'q',
  summary: 's',
  relevant_symbols: [],
  relations: [],
  call_paths: [],
  dependencies: [],
  snippets: [],
  impact: {},
  unresolved_refs: [],
  evidence: [],
  freshness: {},
  context_limits: {},
};

export const sampleContextBuild = {
  package: {
    items_by_section: {},
    citations: [],
    budget: {},
    recoverable_pointers: [],
    algorithm_version: '1',
    pip_version: 1,
    context_hash: 'h',
  },
  diagnostics: {
    algorithm_version: '1',
    pip_version: 1,
    channels: [],
    fused_candidates: 0,
    scope_violations_dropped: 0,
    redactions: 0,
  },
};

export const sampleDictamen = {
  question: 'q',
  context_and_constraints: 'c',
  alternatives_considered: [],
  evidence_and_sources: [],
  evaluation_and_risks: 'r',
  recommendation: 'ok',
  confidence: 'HIGH',
  authority_required: 'USER',
  intervention_level: 'OBSERVATION',
  pip_version: 1,
  effective_config: {},
  context_hash: 'h',
  generator_id: 'g',
  generator_version: '1',
};

export const sampleAdvisorEvaluate = {
  verdict_id: 'ver-1',
  status: 'PROPOSED',
  dictamen: sampleDictamen,
  intervention_level: 'OBSERVATION',
  context_hash: 'h',
  citations: [],
  pip_version: 1,
  generator_id: 'g',
  generator_version: '1',
  context_diagnostics_unavailable: false,
  diagnostics: null,
};

export const sampleVerdict = {
  id: 'ver-1',
  tenant_id: 'default',
  project_id: 'proj',
  created_at: sampleTimestamp,
  question: 'q',
  impact: 'LOW',
  status: 'PROPOSED',
  confidence: 'HIGH',
  intervention_level: 'OBSERVATION',
  dictamen: sampleDictamen,
  context_hash: 'h',
  pip_version: 1,
  effective_config: {},
  generator_id: 'g',
  generator_version: '1',
  output_hash: 'o',
};

export const sampleVerdictList = {
  project_id: 'proj',
  status: null,
  total: 1,
  limit: 20,
  offset: 0,
  results: [sampleVerdict],
};

export const sampleDecision = {
  id: 'dec-1',
  tenant_id: 'default',
  project_id: 'proj',
  verdict_id: 'ver-1',
  decided_by: 'human',
  outcome: 'ACCEPT',
  reason: 'ok',
  created_at: sampleTimestamp,
};

export const memoryIngestInput = {
  project_id: 'proj',
  memory_type: 'PROJECT_MEMORY',
  content: 'note',
  actor: 'developer',
  session_id: 'sess-1',
  harness: 'pi',
  timestamp: sampleTimestamp,
  event_type: 'LEARNED',
  idempotency_key: 'idem-1',
} satisfies MemoryIngestRequest;
