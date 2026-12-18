-- Phase 1 memory lineage schema (spec 7.1, 7.2, 7.5; decisions D1, D2).
-- Five-table minimal lineage: items, versions, sources, evidence and
-- append-only events. Context-owned tables reserve tenant_id/project_id.

CREATE TABLE memory_items (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL DEFAULT 'default',
    project_id TEXT NOT NULL,
    memory_type TEXT NOT NULL CHECK (memory_type IN (
        'PROJECT_MEMORY',
        'PERSONAL_GLOBAL_KNOWLEDGE',
        'USER_MEMORY'
    )),
    state TEXT NOT NULL DEFAULT 'CANDIDATE' CHECK (state IN (
        'CANDIDATE',
        'ACTIVE',
        'UNCERTAIN',
        'DEPRECATED',
        'DELETED'
    )),
    confidence TEXT NOT NULL DEFAULT 'MEDIUM' CHECK (confidence IN (
        'LOW',
        'MEDIUM',
        'HIGH',
        'VERIFIED'
    )),
    content_hash TEXT NOT NULL,
    current_version_id TEXT REFERENCES memory_versions(id),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (tenant_id, project_id, memory_type, content_hash)
);

CREATE INDEX idx_memory_items_scope
    ON memory_items (tenant_id, project_id, memory_type, state);

CREATE INDEX idx_memory_items_state
    ON memory_items (tenant_id, project_id, state);

CREATE TABLE memory_versions (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL DEFAULT 'default',
    project_id TEXT NOT NULL,
    memory_id TEXT NOT NULL REFERENCES memory_items(id),
    version_number INTEGER NOT NULL CHECK (version_number >= 1),
    content TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    actor TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (memory_id, version_number)
);

CREATE INDEX idx_memory_versions_memory
    ON memory_versions (memory_id, version_number);

CREATE TABLE memory_sources (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL DEFAULT 'default',
    project_id TEXT NOT NULL,
    memory_id TEXT NOT NULL REFERENCES memory_items(id),
    source_type TEXT NOT NULL,
    actor TEXT NOT NULL,
    session_id TEXT,
    harness TEXT,
    artifact_ref TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX idx_memory_sources_memory ON memory_sources (memory_id);

CREATE TABLE memory_evidence (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL DEFAULT 'default',
    project_id TEXT NOT NULL,
    memory_id TEXT NOT NULL REFERENCES memory_items(id),
    source_id TEXT REFERENCES memory_sources(id),
    evidence_type TEXT NOT NULL,
    reference TEXT NOT NULL,
    excerpt TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX idx_memory_evidence_memory ON memory_evidence (memory_id);

CREATE TABLE memory_events (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL DEFAULT 'default',
    project_id TEXT NOT NULL,
    memory_id TEXT NOT NULL REFERENCES memory_items(id),
    event_type TEXT NOT NULL,
    actor TEXT NOT NULL,
    session_id TEXT,
    harness TEXT,
    confidence TEXT NOT NULL CHECK (confidence IN (
        'LOW',
        'MEDIUM',
        'HIGH',
        'VERIFIED'
    )),
    evidence_refs TEXT NOT NULL DEFAULT '[]',
    payload TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE INDEX idx_memory_events_memory ON memory_events (memory_id, created_at);

CREATE INDEX idx_memory_events_project
    ON memory_events (tenant_id, project_id, created_at);

CREATE TRIGGER memory_events_append_only_update
BEFORE UPDATE ON memory_events
BEGIN
    SELECT RAISE(ABORT, 'memory_events is append-only: UPDATE is not allowed');
END;

CREATE TRIGGER memory_events_append_only_delete
BEFORE DELETE ON memory_events
BEGIN
    SELECT RAISE(ABORT, 'memory_events is append-only: DELETE is not allowed');
END;
