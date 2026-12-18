-- Phase 1 ingest idempotency (spec 24.7; decision D4).
-- Stores the original ingest result per (tenant, project, idempotency key) so
-- a replay returns the same result without new memories, versions or events.

CREATE TABLE memory_idempotency (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL DEFAULT 'default',
    project_id TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    memory_id TEXT NOT NULL REFERENCES memory_items(id),
    version_id TEXT,
    created INTEGER NOT NULL CHECK (created IN (0, 1)),
    created_at TEXT NOT NULL,
    UNIQUE (tenant_id, project_id, idempotency_key)
);

CREATE INDEX idx_memory_idempotency_memory ON memory_idempotency (memory_id);
