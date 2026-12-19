-- 0009 was amended before its first release (code_index_runs status and
-- count/duration parity with the index run result; code_files
-- resolution_pending marker for atomic per-file resolution; separate
-- code_index_runs.unsupported_constructs counter; normalized
-- code_unresolved_candidates table keyed by a surrogate code_unresolved_refs.id
-- with candidate indexes and a name index on code_unresolved_refs instead of
-- JSON LIKE scans; scoped foreign-key child indexes on code_symbols.parent,
-- code_edges.source/target and code_unresolved_refs.source so per-file upserts
-- no longer scan a whole project per row; code_symbols file index extended with
-- id so `WHERE ... file_path = ? ORDER BY id` stays a file lookup rather than
-- scanning the project's symbol id index; an index over the FTS5 content
-- shadow table's symbol_id column so per-file stale-row cleanup no longer scans
-- the whole FTS table); from the first release on, schema changes require a new
-- numbered migration. A local development database created from an earlier
-- unreleased draft of 0009 keeps the old checksum recorded in
-- schema_migrations; startup then fails loudly with checksum drift instead of
-- hitting missing tables or columns, and the local dev database must be deleted
-- and recreated (or the matching build restored).
-- Phase 3 code intelligence graph schema (S8, S9, S12; decisions D4, D5, D6).
-- Stores only metadata, spans, hashes and derived relations: never file
-- content. Soft-coded tenant_id/project_id scope on every table; deleting a
-- file cascades to its symbols, which cascade to edges and unresolved refs.

CREATE TABLE code_projects (
    tenant_id TEXT NOT NULL DEFAULT 'default',
    project_id TEXT NOT NULL,
    canonical_root TEXT NOT NULL,
    languages TEXT NOT NULL DEFAULT '[]',
    extra_ignores TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (tenant_id, project_id)
);

CREATE TABLE code_files (
    tenant_id TEXT NOT NULL DEFAULT 'default',
    project_id TEXT NOT NULL,
    relative_path TEXT NOT NULL,
    language TEXT NOT NULL CHECK (language IN (
        'python',
        'typescript',
        'tsx',
        'javascript',
        'jsx'
    )),
    size INTEGER NOT NULL CHECK (size >= 0),
    sha256 TEXT NOT NULL CHECK (length(sha256) = 64),
    status TEXT NOT NULL CHECK (
        status IN ('INDEXED', 'PARSE_ERROR', 'PARTIAL')
        OR (length(status) > 8 AND substr(status, 1, 8) = 'SKIPPED_')
    ),
    error TEXT,
    mtime_ns INTEGER,
    indexed_at TEXT NOT NULL,
    resolution_pending INTEGER NOT NULL DEFAULT 0 CHECK (resolution_pending IN (0, 1)),
    PRIMARY KEY (tenant_id, project_id, relative_path),
    FOREIGN KEY (tenant_id, project_id)
        REFERENCES code_projects(tenant_id, project_id) ON DELETE CASCADE
);

CREATE INDEX idx_code_files_project
    ON code_files (tenant_id, project_id);

CREATE INDEX idx_code_files_language
    ON code_files (tenant_id, project_id, language);

CREATE TABLE code_symbols (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL DEFAULT 'default',
    project_id TEXT NOT NULL,
    file_path TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN (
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
        'enum'
    )),
    name TEXT NOT NULL,
    qualified_name TEXT NOT NULL,
    signature TEXT,
    docstring TEXT,
    start_line INTEGER NOT NULL CHECK (start_line >= 1),
    start_column INTEGER NOT NULL CHECK (start_column >= 1),
    end_line INTEGER NOT NULL CHECK (end_line >= start_line),
    end_column INTEGER NOT NULL CHECK (end_column >= 1),
    exported INTEGER NOT NULL DEFAULT 0 CHECK (exported IN (0, 1)),
    parent_symbol_id TEXT,
    FOREIGN KEY (tenant_id, project_id, file_path)
        REFERENCES code_files(tenant_id, project_id, relative_path) ON DELETE CASCADE,
    -- Composite parent key so a tenant/project can never link another scope's
    -- symbol. The table stays a rowid table (`id` is TEXT PRIMARY KEY), and
    -- `code_symbol_fts.rowid` mirrors this implicit integer rowid.
    FOREIGN KEY (tenant_id, project_id, parent_symbol_id)
        REFERENCES code_symbols(tenant_id, project_id, id) ON DELETE CASCADE,
    UNIQUE (tenant_id, project_id, file_path, kind, qualified_name),
    UNIQUE (tenant_id, project_id, id)
);

CREATE INDEX idx_code_symbols_file
    ON code_symbols (tenant_id, project_id, file_path, id);

CREATE INDEX idx_code_symbols_kind
    ON code_symbols (tenant_id, project_id, kind);

CREATE INDEX idx_code_symbols_name
    ON code_symbols (tenant_id, project_id, name);

CREATE INDEX idx_code_symbols_qualified_name
    ON code_symbols (tenant_id, project_id, qualified_name);

CREATE INDEX idx_code_symbols_parent
    ON code_symbols (tenant_id, project_id, parent_symbol_id);

CREATE TABLE code_edges (
    tenant_id TEXT NOT NULL DEFAULT 'default',
    project_id TEXT NOT NULL,
    source_symbol_id TEXT NOT NULL,
    target_symbol_id TEXT NOT NULL,
    edge_kind TEXT NOT NULL CHECK (edge_kind IN (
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
        'OVERRIDES'
    )),
    confidence TEXT NOT NULL CHECK (confidence IN (
        'RESOLVED_EXACT',
        'RESOLVED_STATIC'
    )),
    evidence_source TEXT NOT NULL,
    ref_start_line INTEGER NOT NULL CHECK (ref_start_line >= 1),
    ref_start_column INTEGER NOT NULL CHECK (ref_start_column >= 1),
    ref_end_line INTEGER NOT NULL CHECK (ref_end_line >= 1),
    ref_end_column INTEGER NOT NULL CHECK (ref_end_column >= 1),
    strategy TEXT NOT NULL CHECK (strategy IN (
        'declaration',
        'local_definition',
        'import_resolution',
        'member_lookup',
        'name_only'
    )),
    CHECK (NOT (edge_kind = 'CALLS' AND strategy = 'name_only')),
    PRIMARY KEY (
        source_symbol_id,
        target_symbol_id,
        edge_kind,
        ref_start_line,
        ref_start_column,
        ref_end_line,
        ref_end_column
    ),
    FOREIGN KEY (tenant_id, project_id, source_symbol_id)
        REFERENCES code_symbols(tenant_id, project_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, project_id, target_symbol_id)
        REFERENCES code_symbols(tenant_id, project_id, id) ON DELETE CASCADE
);

CREATE INDEX idx_code_edges_source
    ON code_edges (tenant_id, project_id, source_symbol_id, edge_kind);

CREATE INDEX idx_code_edges_target
    ON code_edges (tenant_id, project_id, target_symbol_id, edge_kind);

CREATE INDEX idx_code_edges_kind
    ON code_edges (tenant_id, project_id, edge_kind);

CREATE TABLE code_unresolved_refs (
    id INTEGER PRIMARY KEY,
    tenant_id TEXT NOT NULL DEFAULT 'default',
    project_id TEXT NOT NULL,
    source_symbol_id TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN (
        'CALLS',
        'IMPORTS',
        'EXTENDS',
        'IMPLEMENTS',
        'REFERENCES',
        'EXPORTS'
    )),
    name TEXT NOT NULL,
    confidence TEXT NOT NULL CHECK (confidence IN (
        'AMBIGUOUS',
        'UNRESOLVED',
        'UNSUPPORTED_DYNAMIC'
    )),
    reason TEXT NOT NULL CHECK (reason IN (
        'module_not_found',
        'no_definition',
        'multiple_candidates',
        'external_dependency',
        'tsconfig_path',
        'dynamic_dispatch',
        'unsupported_syntax',
        'target_removed'
    )),
    candidates TEXT NOT NULL DEFAULT '[]',
    evidence_source TEXT NOT NULL,
    strategy TEXT NOT NULL CHECK (strategy IN (
        'declaration',
        'local_definition',
        'import_resolution',
        'member_lookup',
        'name_only'
    )),
    ref_start_line INTEGER NOT NULL CHECK (ref_start_line >= 1),
    ref_start_column INTEGER NOT NULL CHECK (ref_start_column >= 1),
    ref_end_line INTEGER NOT NULL CHECK (ref_end_line >= 1),
    ref_end_column INTEGER NOT NULL CHECK (ref_end_column >= 1),
    retry_state TEXT NOT NULL DEFAULT 'PENDING' CHECK (retry_state IN (
        'PENDING',
        'RETRIED',
        'RESOLVED',
        'ABANDONED'
    )),
    retry_count INTEGER NOT NULL DEFAULT 0 CHECK (retry_count >= 0),
    last_attempt_at TEXT,
    UNIQUE (source_symbol_id, kind, name, confidence, reason),
    UNIQUE (tenant_id, project_id, id),
    FOREIGN KEY (tenant_id, project_id, source_symbol_id)
        REFERENCES code_symbols(tenant_id, project_id, id) ON DELETE CASCADE
);

CREATE INDEX idx_code_unresolved_source
    ON code_unresolved_refs (tenant_id, project_id, source_symbol_id);

CREATE INDEX idx_code_unresolved_retry
    ON code_unresolved_refs (tenant_id, project_id, retry_state);

CREATE INDEX idx_code_unresolved_name
    ON code_unresolved_refs (tenant_id, project_id, name);

CREATE TABLE code_unresolved_candidates (
    tenant_id TEXT NOT NULL DEFAULT 'default',
    project_id TEXT NOT NULL,
    unresolved_ref_id INTEGER NOT NULL,
    candidate_symbol_id TEXT,
    candidate_qualified_name TEXT NOT NULL,
    FOREIGN KEY (tenant_id, project_id, unresolved_ref_id)
        REFERENCES code_unresolved_refs(tenant_id, project_id, id) ON DELETE CASCADE
);

CREATE INDEX idx_code_unresolved_candidates_symbol
    ON code_unresolved_candidates (tenant_id, project_id, candidate_symbol_id);

CREATE INDEX idx_code_unresolved_candidates_qualified
    ON code_unresolved_candidates (tenant_id, project_id, candidate_qualified_name);

CREATE INDEX idx_code_unresolved_candidates_ref
    ON code_unresolved_candidates (unresolved_ref_id);

CREATE TABLE code_index_runs (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL DEFAULT 'default',
    project_id TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('index', 'sync')),
    status TEXT NOT NULL CHECK (status IN (
        'RUNNING',
        'SUCCEEDED',
        'PARTIAL',
        'FAILED'
    )),
    started_at TEXT NOT NULL,
    finished_at TEXT,
    files_seen INTEGER NOT NULL DEFAULT 0 CHECK (files_seen >= 0),
    files_created INTEGER NOT NULL DEFAULT 0 CHECK (files_created >= 0),
    files_modified INTEGER NOT NULL DEFAULT 0 CHECK (files_modified >= 0),
    files_unchanged INTEGER NOT NULL DEFAULT 0 CHECK (files_unchanged >= 0),
    files_deleted INTEGER NOT NULL DEFAULT 0 CHECK (files_deleted >= 0),
    files_moved INTEGER NOT NULL DEFAULT 0 CHECK (files_moved >= 0),
    files_skipped INTEGER NOT NULL DEFAULT 0 CHECK (files_skipped >= 0),
    files_errored INTEGER NOT NULL DEFAULT 0 CHECK (files_errored >= 0),
    symbols_indexed INTEGER NOT NULL DEFAULT 0 CHECK (symbols_indexed >= 0),
    edges_indexed INTEGER NOT NULL DEFAULT 0 CHECK (edges_indexed >= 0),
    unresolved_indexed INTEGER NOT NULL DEFAULT 0 CHECK (unresolved_indexed >= 0),
    duplicates_dropped INTEGER NOT NULL DEFAULT 0 CHECK (duplicates_dropped >= 0),
    unsupported_constructs INTEGER NOT NULL DEFAULT 0 CHECK (unsupported_constructs >= 0),
    duration_ms INTEGER NOT NULL DEFAULT 0 CHECK (duration_ms >= 0),
    error_summary TEXT,
    FOREIGN KEY (tenant_id, project_id)
        REFERENCES code_projects(tenant_id, project_id) ON DELETE CASCADE
);

CREATE INDEX idx_code_index_runs_project
    ON code_index_runs (tenant_id, project_id, started_at);

CREATE VIRTUAL TABLE code_symbol_fts USING fts5(
    symbol_id UNINDEXED,
    tenant_id UNINDEXED,
    project_id UNINDEXED,
    name,
    qualified_name,
    signature,
    docstring,
    path,
    tokenize = 'unicode61 remove_diacritics 2'
);

-- FTS5 stores column values for UNINDEXED columns in its content shadow table
-- (`id` is the FTS rowid, `c0` is the first declared column: symbol_id). The
-- per-file stale-row cleanup looks up live symbol ids; indexing c0 keeps that
-- lookup a point query instead of a full virtual-table scan.
CREATE INDEX idx_code_symbol_fts_content_symbol_id
    ON code_symbol_fts_content (c0);
