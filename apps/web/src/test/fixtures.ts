import type { components } from '@/contracts/api';

export type ConsoleOverview = components['schemas']['ConsoleOverviewResponse'];
export type ConsoleProjectList = components['schemas']['ConsoleProjectListResponse'];
export type ConsoleProjectIndex = components['schemas']['ConsoleProjectIndexResponse'];
export type ConsoleMemoryList = components['schemas']['ConsoleMemoryListResponse'];
export type MemorySearch = components['schemas']['MemorySearchResponse'];
export type MemoryDetail = components['schemas']['MemoryDetailResponse'];
export type CodeExplore = components['schemas']['CodeExploreResponseModel'];

export const overviewFixture: ConsoleOverview = {
  version: '0.1.0',
  health: { status: 'ok', uptime_seconds: 42.5 },
  readiness: { status: 'ready', reason: null, migrations: 11 },
  diagnostics: {
    sqlite_version: '3.45.0',
    journal_mode: 'wal',
    foreign_keys: true,
    integrity_ok: true,
    migrations_applied: 11,
    fts5_available: true,
    vector_extension_available: true,
    embedding_manifest_verified: false,
  },
  memory_counts_by_state: {
    CANDIDATE: 2,
    ACTIVE: 3,
    UNCERTAIN: 0,
    DEPRECATED: 1,
    DELETED: 0,
  },
  memory_counts_by_type: {
    PROJECT_MEMORY: 4,
    PERSONAL_GLOBAL_KNOWLEDGE: 1,
    USER_MEMORY: 1,
  },
  memory_total: 6,
  capture_session_count: 2,
  pending_verdict_count: 1,
  last_evaluation: {
    schema_version: 1,
    generated_at: '2026-02-03T12:00:00+00:00',
    summary: {
      quality: { memory_recall_at_k: 0.9, code_mrr: 0.7 },
      time: { memory_search_p95_ms: 12.5 },
      consumption: { peak_rss_mb: 180, database_mb: 4.2 },
      failures: { graceful: 4, crashes: 0 },
    },
  },
};

export const emptyOverviewFixture: ConsoleOverview = {
  ...overviewFixture,
  diagnostics: null,
  memory_counts_by_state: {
    CANDIDATE: 0,
    ACTIVE: 0,
    UNCERTAIN: 0,
    DEPRECATED: 0,
    DELETED: 0,
  },
  memory_counts_by_type: {
    PROJECT_MEMORY: 0,
    PERSONAL_GLOBAL_KNOWLEDGE: 0,
    USER_MEMORY: 0,
  },
  memory_total: 0,
  capture_session_count: 0,
  pending_verdict_count: 0,
  last_evaluation: null,
};

export const projectsFixture: ConsoleProjectList = {
  limit: 20,
  offset: 0,
  results: [
    {
      project_id: 'proj-alpha',
      memories: 3,
      code_files: 4,
      code_symbols: 12,
      capture_sessions: 2,
      pending_verdicts: 1,
    },
    {
      project_id: 'proj-beta',
      memories: 0,
      code_files: 0,
      code_symbols: 0,
      capture_sessions: 1,
      pending_verdicts: 0,
    },
  ],
};

export const projectIndexFixture: ConsoleProjectIndex = {
  project_id: 'proj-alpha',
  registered: true,
  files: 4,
  symbols: 12,
  edges: 8,
  languages: [
    { language: 'python', files: 3 },
    { language: 'typescript', files: 1 },
  ],
  last_indexed_at: '2026-02-03T12:00:00.000000+00:00',
  freshness: {
    status: 'SYNCED',
    is_current: true,
    created: 0,
    modified: 0,
    deleted: 0,
    unchanged: 4,
    skipped: 0,
    parse_errors: 0,
    reasons: [],
  },
};

export const unregisteredProjectIndexFixture: ConsoleProjectIndex = {
  ...projectIndexFixture,
  registered: false,
  files: 0,
  symbols: 0,
  edges: 0,
  languages: [],
  last_indexed_at: null,
  freshness: null,
};

export const memoriesFixture: ConsoleMemoryList = {
  limit: 20,
  offset: 0,
  results: [
    {
      id: 'memory-1',
      type: 'PROJECT_MEMORY',
      state: 'ACTIVE',
      summary: 'deploy uses wal mode',
      confidence: 'HIGH',
      created_at: '2026-02-03T12:00:00+00:00',
      updated_at: '2026-02-03T12:00:00+00:00',
      project_id: 'proj-alpha',
    },
    {
      id: 'memory-2',
      type: 'USER_MEMORY',
      state: 'CANDIDATE',
      summary: '<script>alert("xss")</script> texto literal',
      confidence: 'MEDIUM',
      created_at: '2026-02-02T12:00:00+00:00',
      updated_at: '2026-02-02T12:00:00+00:00',
      project_id: 'proj-alpha',
    },
  ],
};

export const memorySearchFixture: MemorySearch = {
  results: [
    {
      memory_id: 'memory-1',
      project_id: 'proj-alpha',
      tenant_id: 'default',
      memory_type: 'PROJECT_MEMORY',
      state: 'ACTIVE',
      confidence: 'HIGH',
      content: 'deploy uses wal mode',
      score: 1.5,
    },
  ],
};

export const memoryDetailFixture: MemoryDetail = {
  memory_id: 'memory-1',
  project_id: 'proj-alpha',
  tenant_id: 'default',
  version_id: 'version-1',
  version_number: 2,
  memory_type: 'PROJECT_MEMORY',
  state: 'ACTIVE',
  confidence: 'HIGH',
  content: '<script>alert("xss")</script>\ncontenido en texto plano',
};

export const codeExploreFixture: CodeExplore = {
  query: 'UserService',
  summary: 'Resumen de exploración de código.',
  freshness: {
    age_ms: 0,
    cached: false,
    created: 0,
    deleted: 0,
    is_current: true,
    last_run: null,
    modified: 0,
    parse_errors: 0,
    reasons: [],
    sample_paths: [],
    skipped: 0,
    status: 'SYNCED',
    unchanged: 0,
  },
  context_limits: {
    dropped_blocks: [],
    max_bytes: 65536,
    max_chars: 8000,
    max_depth: 2,
    max_edges: 500,
    max_nodes: 200,
    max_snippet_lines: 40,
    max_snippets: 20,
    query_truncated: false,
    redacted_snippets: 0,
    response_bytes: 1024,
    returned_chars: 120,
    returned_edges: 0,
    returned_nodes: 1,
    returned_snippets: 1,
    stale_snippets: 0,
    truncated: false,
    truncated_call_paths: false,
    truncated_chars: false,
    truncated_dependencies: false,
    truncated_depth: false,
    truncated_edges: false,
    truncated_evidence: false,
    truncated_impact: false,
    truncated_nodes: false,
    truncated_relations: false,
    truncated_relevant_symbols: false,
    truncated_response_budget: false,
    truncated_snippets: false,
    truncated_summary: false,
    truncated_unresolved_refs: false,
    unresolved_budget_shrunk: false,
    unresolved_effective_limit: 100,
    unresolved_limit: 100,
    unresolved_total: 0,
    unresolved_truncated: false,
  },
  relevant_symbols: [
    {
      id: 'symbol-1',
      project_id: 'proj-alpha',
      tenant_id: 'default',
      kind: 'class',
      language: 'python',
      name: 'UserService',
      qualified_name: 'app.users.UserService',
      file_path: 'src/users.py',
      start_line: 1,
      start_column: 1,
      end_line: 20,
      end_column: 1,
      exported: true,
      focus: false,
      score: 0.9,
      signature: 'class UserService',
    },
  ],
  relations: [],
  call_paths: [],
  dependencies: [],
  snippets: [
    {
      symbol_id: 'symbol-1',
      path: 'src/users.py',
      qualified_name: 'app.users.UserService',
      start_line: 1,
      end_line: 2,
      text: 'class UserService:\n    pass',
      stale: false,
      redacted: false,
      truncated: false,
    },
  ],
  impact: {
    assumptions: [],
    direct: [],
    relations: [],
    roots: [],
    transitive: [],
    truncated: false,
    truncated_depth: false,
    truncated_edges: false,
    truncated_nodes: false,
  },
  unresolved_refs: [],
  evidence: [],
};

export const truncatedCodeExploreFixture: CodeExplore = {
  ...codeExploreFixture,
  context_limits: {
    ...codeExploreFixture.context_limits,
    truncated: true,
    truncated_response_budget: true,
    dropped_blocks: ['evidence'],
  },
};
