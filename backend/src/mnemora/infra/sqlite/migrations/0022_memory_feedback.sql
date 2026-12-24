-- S10, S12: outcome feedback signals and their server-assigned trust.
-- One outcome is recorded once per memory, session and outcome. source_trust is
-- set by the server from the ingestion channel; it defaults to UNTRUSTED so a
-- row can never be treated as human feedback by omission. Deleting the memory
-- cascades its feedback rows, and the Curator also purges them explicitly on
-- physical delete and delete-by-origin.

CREATE TABLE memory_feedback (
    id TEXT PRIMARY KEY,
    memory_id TEXT NOT NULL REFERENCES memory_items(id) ON DELETE CASCADE,
    tenant_id TEXT NOT NULL DEFAULT 'default' CHECK (length(tenant_id) > 0),
    project_id TEXT NOT NULL CHECK (length(project_id) > 0),
    session_id TEXT NOT NULL CHECK (length(session_id) > 0),
    outcome TEXT NOT NULL CHECK (outcome IN ('useful', 'dead_end', 'corrected')),
    source_trust TEXT NOT NULL DEFAULT 'UNTRUSTED' CHECK (
        source_trust IN ('USER', 'AGENT', 'UNTRUSTED')
    ),
    created_at TEXT NOT NULL,
    UNIQUE (memory_id, session_id, outcome)
);

CREATE INDEX idx_memory_feedback_scope_memory
    ON memory_feedback (tenant_id, project_id, memory_id);
