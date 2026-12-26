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
