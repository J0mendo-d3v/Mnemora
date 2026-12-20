import { z } from 'zod';

// Backend enums may add values before the console updates. Responses accept any
// string; known values document the current set and unknown values render as-is.
// Input filters still validate against the known sets in `src/lib/params.ts`.
function tolerantEnum(_known: readonly string[]) {
  return z.string();
}

const memoryStateSchema = tolerantEnum([
  'CANDIDATE',
  'ACTIVE',
  'UNCERTAIN',
  'DEPRECATED',
  'DELETED',
]);

const memoryTypeSchema = tolerantEnum([
  'PROJECT_MEMORY',
  'PERSONAL_GLOBAL_KNOWLEDGE',
  'USER_MEMORY',
]);

const memoryConfidenceSchema = tolerantEnum(['LOW', 'MEDIUM', 'HIGH', 'VERIFIED']);
const languageSchema = tolerantEnum(['python', 'typescript', 'tsx', 'javascript', 'jsx']);
const freshnessStatusSchema = tolerantEnum(['SYNCED', 'PENDING', 'DEGRADED']);

export const evaluationSchema = z.object({
  schema_version: z.number().int(),
  generated_at: z.string().min(1),
  summary: z.record(z.string(), z.unknown()),
});

export const diagnosticsSchema = z.object({
  database: tolerantEnum(['reachable']),
  migrations_applied: z.number().int(),
});

export const overviewSchema = z.object({
  version: z.string(),
  health: z.object({
    status: tolerantEnum(['ok']),
    uptime_seconds: z.number().nonnegative(),
  }),
  readiness: z.object({
    status: tolerantEnum(['ready', 'not_ready']),
    reason: tolerantEnum(['database', 'migrations']).nullable().optional(),
    migrations: z.number().int().nullable().optional(),
  }),
  diagnostics: diagnosticsSchema.nullable().optional(),
  memory_counts_by_state: z.record(z.string(), z.number().int().nonnegative()),
  memory_counts_by_type: z.record(z.string(), z.number().int().nonnegative()),
  memory_total: z.number().int().nonnegative(),
  capture_session_count: z.number().int().nonnegative(),
  pending_verdict_count: z.number().int().nonnegative(),
  last_evaluation: evaluationSchema.nullable().optional(),
});

export const projectSummarySchema = z.object({
  project_id: z.string(),
  memories: z.number().int().nonnegative(),
  code_files: z.number().int().nonnegative(),
  code_symbols: z.number().int().nonnegative(),
  capture_sessions: z.number().int().nonnegative(),
  pending_verdicts: z.number().int().nonnegative(),
});

export const projectListSchema = z.object({
  limit: z.number().int().nonnegative(),
  offset: z.number().int().nonnegative(),
  results: z.array(projectSummarySchema),
});

export const freshnessSchema = z.object({
  status: freshnessStatusSchema,
  is_current: z.boolean(),
  created: z.number().int().nonnegative(),
  modified: z.number().int().nonnegative(),
  deleted: z.number().int().nonnegative(),
  unchanged: z.number().int().nonnegative(),
  skipped: z.number().int().nonnegative(),
  parse_errors: z.number().int().nonnegative(),
  reasons: z.array(z.string()),
});

export const projectIndexSchema = z.object({
  project_id: z.string(),
  registered: z.boolean(),
  files: z.number().int().nonnegative(),
  symbols: z.number().int().nonnegative(),
  edges: z.number().int().nonnegative(),
  languages: z.array(
    z.object({
      language: languageSchema,
      files: z.number().int().nonnegative(),
    }),
  ),
  last_indexed_at: z.string().nullable().optional(),
  freshness: freshnessSchema.nullable().optional(),
});

export const memorySummarySchema = z.object({
  id: z.string(),
  project_id: z.string(),
  type: memoryTypeSchema,
  state: memoryStateSchema,
  summary: z.string(),
  confidence: memoryConfidenceSchema,
  created_at: z.string(),
  updated_at: z.string(),
});

export const memoryListSchema = z.object({
  limit: z.number().int().nonnegative(),
  offset: z.number().int().nonnegative(),
  results: z.array(memorySummarySchema),
});

export const memorySearchSchema = z.object({
  results: z.array(
    z.object({
      memory_id: z.string(),
      project_id: z.string(),
      tenant_id: z.string(),
      memory_type: memoryTypeSchema,
      state: memoryStateSchema,
      confidence: memoryConfidenceSchema,
      content: z.string(),
      score: z.number(),
    }),
  ),
});

export const memoryDetailSchema = z.object({
  memory_id: z.string(),
  project_id: z.string(),
  tenant_id: z.string(),
  version_id: z.string(),
  version_number: z.number().int(),
  memory_type: memoryTypeSchema,
  state: memoryStateSchema,
  confidence: memoryConfidenceSchema,
  content: z.string(),
});

const symbolKindSchema = tolerantEnum([
  'project',
  'file',
  'module',
  'class',
  'interface',
  'function',
  'method',
  'property',
  'variable',
  'constant',
  'type_alias',
  'enum',
]);

const resolutionConfidenceSchema = tolerantEnum([
  'RESOLVED_EXACT',
  'RESOLVED_STATIC',
  'AMBIGUOUS',
  'UNRESOLVED',
  'UNSUPPORTED_DYNAMIC',
]);

const resolutionStrategySchema = tolerantEnum([
  'declaration',
  'local_definition',
  'import_resolution',
  'member_lookup',
  'name_only',
]);

const edgeKindSchema = tolerantEnum([
  'CONTAINS',
  'IMPORTS',
  'EXPORTS',
  'CALLS',
  'REFERENCES',
  'EXTENDS',
  'IMPLEMENTS',
  'TYPE_OF',
  'RETURNS',
  'INSTANTIATES',
  'OVERRIDES',
]);

const referenceKindSchema = tolerantEnum([
  'CALLS',
  'IMPORTS',
  'EXTENDS',
  'IMPLEMENTS',
  'REFERENCES',
  'EXPORTS',
]);

const unresolvedReasonSchema = tolerantEnum([
  'module_not_found',
  'no_definition',
  'multiple_candidates',
  'external_dependency',
  'tsconfig_path',
  'dynamic_dispatch',
  'unsupported_syntax',
  'target_removed',
]);

const codeSymbolSchema = z.object({
  id: z.string(),
  project_id: z.string(),
  tenant_id: z.string(),
  kind: symbolKindSchema,
  language: languageSchema,
  name: z.string(),
  qualified_name: z.string(),
  file_path: z.string(),
  start_line: z.number().int(),
  start_column: z.number().int(),
  end_line: z.number().int(),
  end_column: z.number().int(),
  exported: z.boolean(),
  signature: z.string().nullable(),
});

const codeEdgeSchema = z.object({
  edge_kind: edgeKindSchema,
  source_id: z.string(),
  source_kind: symbolKindSchema,
  source_qualified_name: z.string(),
  source_file_path: z.string(),
  target_id: z.string(),
  target_kind: symbolKindSchema,
  target_qualified_name: z.string(),
  target_file_path: z.string(),
  confidence: resolutionConfidenceSchema,
  strategy: resolutionStrategySchema,
  evidence_source: z.string(),
  ref_start_line: z.number().int(),
  ref_start_column: z.number().int(),
  ref_end_line: z.number().int(),
  ref_end_column: z.number().int(),
  depth: z.number().int(),
});

const codeRunCountsSchema = z.object({
  created: z.number().int(),
  deleted: z.number().int(),
  discovered: z.number().int(),
  duplicates_dropped: z.number().int(),
  edges: z.number().int(),
  errors: z.number().int(),
  modified: z.number().int(),
  moved: z.number().int(),
  skipped: z.number().int(),
  symbols: z.number().int(),
  unchanged: z.number().int(),
  unresolved: z.number().int(),
  unsupported_constructs: z.number().int(),
});

const codeFreshnessSchema = z.object({
  age_ms: z.number(),
  cached: z.boolean(),
  created: z.number().int(),
  deleted: z.number().int(),
  is_current: z.boolean(),
  last_run: z
    .object({
      counts: codeRunCountsSchema,
      run_id: z.string(),
      kind: z.string(),
      status: z.string(),
      started_at: z.string(),
      finished_at: z.string().nullable(),
      duration_ms: z.number(),
      error_summary: z.string().nullable(),
    })
    .nullable(),
  modified: z.number().int(),
  parse_errors: z.number().int(),
  reasons: z.array(z.string()),
  sample_paths: z.array(z.string()),
  skipped: z.number().int(),
  status: freshnessStatusSchema,
  unchanged: z.number().int(),
});

const codeGraphNodeSchema = z.object({
  depth: z.number().int(),
  symbol: codeSymbolSchema,
});

const codeUnresolvedSchema = z.object({
  candidates: z.array(z.string()),
  confidence: resolutionConfidenceSchema,
  evidence_source: z.string(),
  kind: referenceKindSchema,
  name: z.string(),
  reason: unresolvedReasonSchema,
  ref_end_column: z.number().int(),
  ref_end_line: z.number().int(),
  ref_start_column: z.number().int(),
  ref_start_line: z.number().int(),
  retry_state: z.string(),
  source_file_path: z.string(),
  source_id: z.string(),
  source_qualified_name: z.string(),
  strategy: resolutionStrategySchema,
});

export const codeExploreSchema = z.object({
  query: z.string(),
  summary: z.string(),
  freshness: codeFreshnessSchema,
  context_limits: z.object({
    dropped_blocks: z.array(z.string()),
    max_bytes: z.number().int(),
    max_chars: z.number().int(),
    max_depth: z.number().int(),
    max_edges: z.number().int(),
    max_nodes: z.number().int(),
    max_snippet_lines: z.number().int(),
    max_snippets: z.number().int(),
    query_truncated: z.boolean(),
    redacted_snippets: z.number().int(),
    response_bytes: z.number().int(),
    returned_chars: z.number().int(),
    returned_edges: z.number().int(),
    returned_nodes: z.number().int(),
    returned_snippets: z.number().int(),
    stale_snippets: z.number().int(),
    truncated: z.boolean(),
    truncated_call_paths: z.boolean(),
    truncated_chars: z.boolean(),
    truncated_dependencies: z.boolean(),
    truncated_depth: z.boolean(),
    truncated_edges: z.boolean(),
    truncated_evidence: z.boolean(),
    truncated_impact: z.boolean(),
    truncated_nodes: z.boolean(),
    truncated_relations: z.boolean(),
    truncated_relevant_symbols: z.boolean(),
    truncated_response_budget: z.boolean(),
    truncated_snippets: z.boolean(),
    truncated_summary: z.boolean(),
    truncated_unresolved_refs: z.boolean(),
    unresolved_budget_shrunk: z.boolean(),
    unresolved_effective_limit: z.number().int(),
    unresolved_limit: z.number().int(),
    unresolved_total: z.number().int(),
    unresolved_truncated: z.boolean(),
  }),
  relevant_symbols: z.array(
    z.object({
      id: z.string(),
      project_id: z.string(),
      tenant_id: z.string(),
      kind: symbolKindSchema,
      language: languageSchema,
      name: z.string(),
      qualified_name: z.string(),
      file_path: z.string(),
      start_line: z.number().int(),
      start_column: z.number().int(),
      end_line: z.number().int(),
      end_column: z.number().int(),
      exported: z.boolean(),
      focus: z.boolean(),
      score: z.number().nullable(),
      signature: z.string().nullable(),
    }),
  ),
  relations: z.array(codeEdgeSchema),
  call_paths: z.array(
    z.object({
      edges: z.array(codeEdgeSchema),
      nodes: z.array(z.string()),
      symbol_ids: z.array(z.string()),
    }),
  ),
  dependencies: z.array(codeEdgeSchema),
  snippets: z.array(
    z.object({
      symbol_id: z.string(),
      path: z.string(),
      qualified_name: z.string(),
      start_line: z.number().int(),
      end_line: z.number().int(),
      text: z.string(),
      stale: z.boolean(),
      redacted: z.boolean(),
      truncated: z.boolean(),
    }),
  ),
  impact: z.object({
    assumptions: z.array(z.string()),
    direct: z.array(codeGraphNodeSchema),
    relations: z.array(codeEdgeSchema),
    roots: z.array(z.string()),
    transitive: z.array(codeGraphNodeSchema),
    truncated: z.boolean(),
    truncated_depth: z.boolean(),
    truncated_edges: z.boolean(),
    truncated_nodes: z.boolean(),
  }),
  unresolved_refs: z.array(codeUnresolvedSchema),
  evidence: z.array(
    z.object({
      confidence: resolutionConfidenceSchema,
      evidence_source: z.string(),
      file_path: z.string(),
      ref_end_line: z.number().int(),
      ref_start_line: z.number().int(),
      relation_kind: edgeKindSchema,
      source: z.string(),
      strategy: resolutionStrategySchema,
      target: z.string(),
    }),
  ),
});
