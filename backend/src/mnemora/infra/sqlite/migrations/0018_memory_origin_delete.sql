-- S6, S12: delete-by-origin idempotency and origin lookup indexes.
-- memory_evidence already stores excerpt text; delete by origin finds the
-- memories and evidence rows tied to one session and records its replay-safe
-- result per (tenant, project, idempotency_key).

CREATE INDEX idx_memory_sources_session
    ON memory_sources (tenant_id, project_id, session_id);

CREATE INDEX idx_memory_evidence_source
    ON memory_evidence (source_id);

CREATE TABLE memory_origin_delete_idempotency (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL DEFAULT 'default' CHECK (length(tenant_id) > 0),
    project_id TEXT NOT NULL CHECK (length(project_id) > 0),
    session_id TEXT NOT NULL CHECK (length(session_id) > 0),
    idempotency_key TEXT NOT NULL CHECK (length(idempotency_key) > 0),
    actor TEXT NOT NULL CHECK (length(actor) > 0),
    reason TEXT NOT NULL CHECK (length(reason) > 0),
    result_json TEXT NOT NULL CHECK (
        json_valid(result_json) AND json_type(result_json) = 'object'
    ),
    created_at TEXT NOT NULL,
    UNIQUE (tenant_id, project_id, idempotency_key)
);

CREATE INDEX idx_memory_origin_delete_session
    ON memory_origin_delete_idempotency (tenant_id, project_id, session_id);
