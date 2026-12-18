-- Phase 0 baseline (spec 4.4, 6.2, 6.3).
-- Table ownership by bounded context is expressed through reserved prefixes:
--   memory_*, kg_*, code_*, doc_*, embedding_*, audit_*
-- Context-owned tables reserve tenant_id and project_id columns so the future
-- PostgreSQL mapping can promote these domains to real schemas (spec 4.4, 6.2).
-- Phase 1 adds the memory_* schema; this baseline only owns the minimal
-- audit_* placeholder exercised by the repository base tests.
CREATE TABLE audit_events (
    id TEXT PRIMARY KEY,
    tenant_id TEXT,
    project_id TEXT,
    event_type TEXT NOT NULL,
    payload TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE INDEX idx_audit_events_project ON audit_events (project_id, created_at);
