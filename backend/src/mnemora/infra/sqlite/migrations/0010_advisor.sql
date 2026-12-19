-- Phase 4 advisor and audit traceability schema (S7, S9, S11; D6).
-- Owned tables use the reserved `advisor_` prefix and carry tenant_id and
-- project_id on every table. Memory ids are plain TEXT snapshots: the Advisor
-- never writes memory tables, so no foreign key crosses into memory_* or
-- code_* tables. The 0001 audit_events placeholder gains the columns needed by
-- the append-only writer through supported ALTER TABLE ADD COLUMN statements.

CREATE TABLE advisor_project_profiles (
    tenant_id TEXT NOT NULL DEFAULT 'default',
    project_id TEXT NOT NULL,
    profile_version INTEGER NOT NULL CHECK (profile_version >= 1),
    config TEXT NOT NULL,
    updated_at TEXT NOT NULL CHECK (
        length(updated_at) = 32
        AND updated_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9][0-9][0-9][0-9]+00:00'
    ),
    PRIMARY KEY (tenant_id, project_id)
);

CREATE TABLE advisor_verdicts (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL DEFAULT 'default',
    project_id TEXT NOT NULL,
    created_at TEXT NOT NULL CHECK (
        length(created_at) = 32
        AND created_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9][0-9][0-9][0-9]+00:00'
    ),
    question TEXT NOT NULL CHECK (length(question) > 0),
    impact TEXT NOT NULL CHECK (impact IN (
        'LOW',
        'MEDIUM',
        'HIGH',
        'IRREVERSIBLE',
        'LEGAL',
        'PRIVACY',
        'SECURITY'
    )),
    status TEXT NOT NULL CHECK (status IN (
        'PROPOSED',
        'ACCEPTED',
        'REJECTED',
        'SUPERSEDED'
    )),
    confidence TEXT NOT NULL CHECK (confidence IN ('LOW', 'MEDIUM', 'HIGH')),
    intervention_level TEXT NOT NULL CHECK (intervention_level IN (
        'OBSERVATION',
        'OBJECTION',
        'BLOCK',
        'ESCALATION'
    )),
    dictamen TEXT NOT NULL,
    context_hash TEXT NOT NULL CHECK (length(context_hash) = 64),
    pip_version INTEGER NOT NULL CHECK (pip_version >= 1),
    effective_config TEXT NOT NULL,
    generator_id TEXT NOT NULL CHECK (length(generator_id) > 0),
    generator_version TEXT NOT NULL CHECK (length(generator_version) > 0),
    output_hash TEXT NOT NULL CHECK (length(output_hash) = 64),
    UNIQUE (tenant_id, project_id, id)
);

CREATE INDEX idx_advisor_verdicts_project
    ON advisor_verdicts (tenant_id, project_id, created_at);

CREATE INDEX idx_advisor_verdicts_status
    ON advisor_verdicts (tenant_id, project_id, status);

CREATE TRIGGER advisor_verdicts_insert_proposed_only
BEFORE INSERT ON advisor_verdicts
WHEN NEW.status != 'PROPOSED'
BEGIN
    SELECT RAISE(ABORT, 'advisor_verdicts must be inserted with status PROPOSED');
END;

CREATE TABLE advisor_verdict_evidence (
    tenant_id TEXT NOT NULL DEFAULT 'default',
    project_id TEXT NOT NULL,
    verdict_id TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN (
        'MEMORY',
        'MEMORY_VERSION',
        'CODE_SYMBOL',
        'EVENT'
    )),
    ref_id TEXT NOT NULL CHECK (length(ref_id) > 0),
    memory_id TEXT CHECK (memory_id IS NULL OR length(memory_id) > 0),
    position INTEGER NOT NULL DEFAULT 0 CHECK (position >= 0),
    stance TEXT NOT NULL CHECK (stance IN ('SUPPORTS', 'OPPOSES', 'CONTEXT')),
    PRIMARY KEY (tenant_id, project_id, verdict_id, position),
    FOREIGN KEY (tenant_id, project_id, verdict_id)
        REFERENCES advisor_verdicts(tenant_id, project_id, id) ON DELETE CASCADE
);

CREATE INDEX idx_advisor_verdict_evidence_memory
    ON advisor_verdict_evidence (tenant_id, project_id, memory_id);

CREATE TABLE advisor_decisions (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL DEFAULT 'default',
    project_id TEXT NOT NULL,
    verdict_id TEXT NOT NULL,
    decided_by TEXT NOT NULL CHECK (length(decided_by) > 0),
    outcome TEXT NOT NULL CHECK (outcome IN ('ACCEPT', 'REJECT')),
    reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL CHECK (
        length(created_at) = 32
        AND created_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9][0-9][0-9][0-9]+00:00'
    ),
    FOREIGN KEY (tenant_id, project_id, verdict_id)
        REFERENCES advisor_verdicts(tenant_id, project_id, id) ON DELETE RESTRICT
);

CREATE INDEX idx_advisor_decisions_project
    ON advisor_decisions (tenant_id, project_id, created_at);

CREATE INDEX idx_advisor_decisions_outcome
    ON advisor_decisions (tenant_id, project_id, outcome);

CREATE TRIGGER advisor_decisions_append_only_update
BEFORE UPDATE ON advisor_decisions
BEGIN
    SELECT RAISE(ABORT, 'advisor_decisions is append-only: UPDATE is not allowed');
END;

CREATE TRIGGER advisor_decisions_append_only_delete
BEFORE DELETE ON advisor_decisions
BEGIN
    SELECT RAISE(ABORT, 'advisor_decisions is append-only: DELETE is not allowed');
END;

-- audit_events placeholder extension (0001 owns the table; never amended).
ALTER TABLE audit_events ADD COLUMN actor TEXT NOT NULL DEFAULT 'unspecified';
ALTER TABLE audit_events ADD COLUMN action TEXT NOT NULL DEFAULT '';
ALTER TABLE audit_events ADD COLUMN subject_type TEXT NOT NULL DEFAULT 'unspecified';
ALTER TABLE audit_events ADD COLUMN subject_id TEXT NOT NULL DEFAULT 'unspecified';

CREATE INDEX idx_audit_events_scope
    ON audit_events (tenant_id, project_id, created_at);

CREATE TRIGGER audit_events_append_only_update
BEFORE UPDATE ON audit_events
BEGIN
    SELECT RAISE(ABORT, 'audit_events is append-only: UPDATE is not allowed');
END;

CREATE TRIGGER audit_events_append_only_delete
BEFORE DELETE ON audit_events
BEGIN
    SELECT RAISE(ABORT, 'audit_events is append-only: DELETE is not allowed');
END;
