import type {
  CodeGraphResponse,
  CodeImpactResponse,
  CodeSearchResponse,
  MemoryDetailResponse,
  MemoryIngestResponse,
} from '../../src/contracts';
import {
  sampleCodeExplore,
  sampleMemoryDetail,
  sampleMemoryIngest,
  sampleMemorySearch,
  sampleTimestamp,
  sampleVerdict,
} from '../samples';

export const sampleCodeSymbol = {
  id: 'sym-1',
  kind: 'function',
  name: 'handler',
  qualified_name: 'app.handler',
  file_path: 'src/app.py',
  start_line: 10,
};

export const sampleCodeSearch: CodeSearchResponse = {
  results: [{ ...sampleCodeSymbol, score: 1.5 }],
  limit: 5,
  offset: 0,
};

export const sampleCodeGraph: CodeGraphResponse = {
  root: sampleCodeSymbol,
  nodes: [{ depth: 1, symbol: { ...sampleCodeSymbol, id: 'sym-2', qualified_name: 'app.main' } }],
  relations: [
    {
      edge_kind: 'CALLS',
      source_qualified_name: 'app.main',
      target_qualified_name: 'app.handler',
      depth: 1,
    },
  ],
  assumptions: ['only definitive CALLS edges'],
  returned_nodes: 1,
  returned_edges: 1,
  truncated: false,
};

export const sampleCodeImpact: CodeImpactResponse = {
  root: sampleCodeSymbol,
  direct: [{ depth: 1, symbol: { ...sampleCodeSymbol, id: 'sym-2', qualified_name: 'app.main' } }],
  transitive: [],
  assumptions: [],
  returned_nodes: 1,
  returned_edges: 0,
  truncated: false,
};

export const sampleCodeUnresolved = {
  source_id: 'sym-2',
  source_qualified_name: 'app.main',
  source_file_path: 'src/app.py',
  kind: 'CALLS',
  name: 'deps.report',
  confidence: 'UNRESOLVED',
  reason: 'no_definition',
  candidates: [],
  evidence_source: 'static',
  strategy: 'member_lookup',
  ref_start_line: 12,
  ref_start_column: 4,
  ref_end_line: 12,
  ref_end_column: 16,
  retry_state: 'PENDING',
} as const;

export const sampleCodeGuideItem = {
  qualified_name: 'app.handler',
  kind: 'function',
  file_path: 'src/app.py',
  start_line: 10,
  end_line: 20,
  read_hint: 'src/app.py:10-20',
  evidence_token: 'mnev1.payload.0123456789abcdef',
  callers: [{ qualified_name: 'app.main', file_path: 'src/app.py', start_line: 1, end_line: 5 }],
  tests: [
    {
      name: 'test_handler',
      path: 'tests/test_app.py',
      start_line: 3,
      end_line: 8,
      evidence: 'verified',
    },
  ],
  co_changed: null,
  duplicate_helpers: [],
  reuse_rules: [],
};

export const sampleCodeGuide = {
  primary: sampleCodeGuideItem,
  secondary: [],
  shown: 1,
  total: 1,
  partial: false,
  partial_reason: null,
  freshness: { status: 'SYNCED', is_current: true },
  text: 'freshness: SYNCED\napp.handler [function] src/app.py:10-20 (read src/app.py:10-20)',
};

export const sampleCodeEvidenceValid = {
  valid: true,
  reason: null,
  project_id: 'proj',
  path: 'src/app.py',
  start_line: 10,
  end_line: 20,
  current_sha256: 'a'.repeat(64),
};

export const sampleCodeEvidenceInvalid = {
  valid: false,
  reason: 'stale_hash',
  project_id: null,
  path: null,
  start_line: null,
  end_line: null,
  current_sha256: null,
};

export {
  sampleCodeExplore,
  sampleMemoryDetail,
  sampleMemoryIngest,
  sampleMemorySearch,
  sampleTimestamp,
  sampleVerdict,
};

export const sampleMemoryDetailLong = (content: string): MemoryDetailResponse => ({
  memory_id: 'mem-1',
  tenant_id: 'default',
  project_id: 'proj',
  memory_type: 'PROJECT_MEMORY',
  state: 'ACTIVE',
  confidence: 'HIGH',
  content,
  version_id: 'v1',
  version_number: 1,
});

export const sampleMemoryIngestDuplicate: MemoryIngestResponse = {
  memory_id: 'mem-1',
  state: 'CANDIDATE',
  duplicate: true,
};

export const sampleVerdictListWith = (
  total: number,
  count: number,
  recommendation = 'do the safe thing',
): {
  project_id: string;
  status: 'PROPOSED';
  total: number;
  limit: number;
  offset: number;
  results: (typeof sampleVerdict)[];
} => ({
  project_id: 'proj',
  status: 'PROPOSED',
  total,
  limit: 100,
  offset: 0,
  results: Array.from({ length: count }, (_, index) => ({
    ...sampleVerdict,
    id: `ver-${index + 1}`,
    dictamen: { ...sampleVerdict.dictamen, recommendation },
  })),
});
