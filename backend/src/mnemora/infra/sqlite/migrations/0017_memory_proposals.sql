-- S5, S12: reviewable memory proposals and idempotent apply/reject decisions.
-- A proposal groups operations over one project, stores the memory versions it
-- read, and is decided once; memory_proposal_decisions stores one replayed
-- result per (tenant, project, idempotency_key).

CREATE TABLE memory_proposals (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL DEFAULT 'default' CHECK (length(tenant_id) > 0),
    project_id TEXT NOT NULL CHECK (length(project_id) > 0),
    origin TEXT NOT NULL CHECK (origin IN ('agent', 'reflect', 'rationale', 'human')),
    status TEXT NOT NULL DEFAULT 'PENDING' CHECK (
        status IN ('PENDING', 'APPLIED', 'REJECTED', 'STALE')
    ),
    summary TEXT NOT NULL CHECK (length(summary) > 0),
    operations TEXT NOT NULL CHECK (
        json_valid(operations) AND json_type(operations) = 'array'
    ),
    base_versions TEXT NOT NULL CHECK (
        json_valid(base_versions) AND json_type(base_versions) = 'object'
    ),
    base_states TEXT NOT NULL DEFAULT '{}' CHECK (
        json_valid(base_states) AND json_type(base_states) = 'object'
    ),
    created_at TEXT NOT NULL,
    decided_at TEXT,
    decided_by TEXT
);

CREATE INDEX idx_memory_proposals_scope_status
    ON memory_proposals (tenant_id, project_id, status, created_at);

CREATE TABLE memory_proposal_decisions (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL DEFAULT 'default' CHECK (length(tenant_id) > 0),
    project_id TEXT NOT NULL CHECK (length(project_id) > 0),
    proposal_id TEXT NOT NULL REFERENCES memory_proposals(id),
    action TEXT NOT NULL CHECK (action IN ('apply', 'reject')),
    idempotency_key TEXT NOT NULL CHECK (length(idempotency_key) > 0),
    status TEXT NOT NULL CHECK (status IN ('APPLIED', 'REJECTED', 'STALE')),
    actor TEXT NOT NULL CHECK (length(actor) > 0),
    reason TEXT,
    stale_memory_id TEXT,
    result_json TEXT NOT NULL CHECK (json_valid(result_json)),
    created_at TEXT NOT NULL,
    UNIQUE (tenant_id, project_id, idempotency_key)
);

CREATE INDEX idx_memory_proposal_decisions_proposal
    ON memory_proposal_decisions (proposal_id);
