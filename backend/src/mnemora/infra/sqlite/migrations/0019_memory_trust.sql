-- S16: server-assigned source trust, proposal tiers/statuses and the inverse ledger.
-- Legacy memories and evidence stay UNTRUSTED so nothing stored before this
-- migration can ever be auto-approved. memory_proposals is rebuilt to widen the
-- status CHECK and add the default Tier 3 approval tier. The inverse ledger
-- stores one before-snapshot per proposal operation, scoped by tenant/project,
-- immutable except for cleanup of an invalidated proposal.

ALTER TABLE memory_items ADD COLUMN source_trust TEXT NOT NULL DEFAULT 'UNTRUSTED'
    CHECK (source_trust IN ('USER', 'AGENT', 'UNTRUSTED'));

ALTER TABLE memory_evidence ADD COLUMN source_trust TEXT NOT NULL DEFAULT 'UNTRUSTED'
    CHECK (source_trust IN ('USER', 'AGENT', 'UNTRUSTED'));

CREATE TABLE memory_proposals_new (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL DEFAULT 'default' CHECK (length(tenant_id) > 0),
    project_id TEXT NOT NULL CHECK (length(project_id) > 0),
    origin TEXT NOT NULL CHECK (origin IN ('agent', 'reflect', 'rationale', 'human')),
    status TEXT NOT NULL DEFAULT 'PENDING' CHECK (
        status IN (
            'PENDING',
            'APPLIED',
            'REJECTED',
            'STALE',
            'AUTO_APPLIED',
            'VETOED',
            'REVERTED'
        )
    ),
    tier INTEGER NOT NULL DEFAULT 3 CHECK (tier IN (2, 3)),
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

INSERT INTO memory_proposals_new (
    id, tenant_id, project_id, origin, status, tier, summary, operations,
    base_versions, base_states, created_at, decided_at, decided_by
)
SELECT
    id, tenant_id, project_id, origin, status, 3, summary, operations,
    base_versions, base_states, created_at, decided_at, decided_by
FROM memory_proposals;

DROP TABLE memory_proposals;

ALTER TABLE memory_proposals_new RENAME TO memory_proposals;

CREATE INDEX idx_memory_proposals_scope_status
    ON memory_proposals (tenant_id, project_id, status, created_at);

CREATE TABLE memory_proposal_inverses (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL DEFAULT 'default' CHECK (length(tenant_id) > 0),
    project_id TEXT NOT NULL CHECK (length(project_id) > 0),
    proposal_id TEXT NOT NULL REFERENCES memory_proposals(id),
    operation_index INTEGER NOT NULL CHECK (operation_index >= 0),
    operation_name TEXT NOT NULL CHECK (operation_name IN (
        'create',
        'supersede',
        'promote',
        'deprecate',
        'reinforce',
        'merge'
    )),
    memory_id TEXT REFERENCES memory_items(id),
    before_snapshot TEXT NOT NULL CHECK (
        json_valid(before_snapshot) AND json_type(before_snapshot) = 'object'
    ),
    created_at TEXT NOT NULL,
    UNIQUE (proposal_id, operation_index)
);

CREATE INDEX idx_memory_proposal_inverses_scope
    ON memory_proposal_inverses (tenant_id, project_id, proposal_id);

CREATE INDEX idx_memory_proposal_inverses_memory
    ON memory_proposal_inverses (memory_id);

CREATE TRIGGER memory_proposal_inverses_scope
BEFORE INSERT ON memory_proposal_inverses
WHEN (
    EXISTS (
        SELECT 1 FROM memory_proposals
        WHERE id = NEW.proposal_id
          AND (tenant_id <> NEW.tenant_id OR project_id <> NEW.project_id)
    )
    OR (
        NEW.memory_id IS NOT NULL
        AND EXISTS (
            SELECT 1 FROM memory_items
            WHERE id = NEW.memory_id
              AND (tenant_id <> NEW.tenant_id OR project_id <> NEW.project_id)
        )
    )
)
BEGIN
    SELECT RAISE(ABORT, 'memory_proposal_inverses scope mismatch');
END;

CREATE TRIGGER memory_proposal_inverses_append_only_update
BEFORE UPDATE ON memory_proposal_inverses
BEGIN
    SELECT RAISE(ABORT, 'memory_proposal_inverses is append-only: UPDATE is not allowed');
END;

CREATE TRIGGER memory_proposal_inverses_append_only_delete
BEFORE DELETE ON memory_proposal_inverses
WHEN NOT EXISTS (
    SELECT 1 FROM memory_proposals
    WHERE id = OLD.proposal_id AND status = 'REJECTED'
)
BEGIN
    SELECT RAISE(ABORT, 'memory_proposal_inverses is append-only: DELETE is not allowed');
END;
