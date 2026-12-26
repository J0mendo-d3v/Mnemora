-- P1, S2, S9, S10, S13, S19: process auditor ledger, lifecycle events and
-- pending register. Additive: it owns only the `process_audit_` prefixed
-- tables and never touches the memory event audit tables or earlier
-- migrations.
--
-- Every row is scoped by tenant_id and project_id. No table stores content
-- text: findings carry bounded evidence references (kind plus a bounded
-- reference identifier) as JSON, and the pending register carries only a
-- bounded title. Timestamps use the canonical fixed-width UTC ISO text of
-- migrations 0023 and 0025, enforced with CHECK constraints.

CREATE TABLE process_audit_findings (
    tenant_id TEXT NOT NULL DEFAULT 'default' CHECK (length(tenant_id) BETWEEN 1 AND 128),
    project_id TEXT NOT NULL CHECK (length(project_id) BETWEEN 1 AND 128),
    id TEXT NOT NULL CHECK (length(id) BETWEEN 1 AND 128),
    rule_id TEXT NOT NULL CHECK (
        length(rule_id) BETWEEN 1 AND 48
        AND rule_id GLOB '[a-z0-9]*'
        AND rule_id NOT GLOB '*[^a-z0-9._:-]*'
    ),
    location TEXT NOT NULL CHECK (
        length(location) BETWEEN 1 AND 240
        AND location NOT GLOB '*[^A-Za-z0-9._:/#@-]*'
    ),
    stable_key TEXT NOT NULL CHECK (
        length(stable_key) BETWEEN 1 AND 210
        AND stable_key NOT GLOB '*[^A-Za-z0-9._:/#@-]*'
    ),
    severity TEXT NOT NULL CHECK (severity IN ('blocker', 'major', 'minor')),
    confidence TEXT NOT NULL CHECK (confidence IN ('high', 'medium', 'low')),
    finding_class TEXT NOT NULL CHECK (finding_class IN (
        'security',
        'unverified_claim',
        'pending_item',
        'process',
        'coverage',
        'traceability',
        'other'
    )),
    specification_ids TEXT NOT NULL DEFAULT '[]' CHECK (
        json_valid(specification_ids)
        AND json_type(specification_ids) = 'array'
        AND json_array_length(specification_ids) <= 16
    ),
    evidence_refs TEXT NOT NULL CHECK (
        json_valid(evidence_refs)
        AND json_type(evidence_refs) = 'array'
        AND json_array_length(evidence_refs) BETWEEN 1 AND 8
    ),
    status TEXT NOT NULL CHECK (status IN (
        'open',
        'acknowledged',
        'corrected',
        'waived',
        'disproven',
        'expired'
    )),
    shown_count INTEGER NOT NULL DEFAULT 0 CHECK (shown_count >= 0),
    repeat_count INTEGER NOT NULL DEFAULT 0 CHECK (repeat_count >= 0),
    reverted INTEGER NOT NULL DEFAULT 0 CHECK (reverted IN (0, 1)),
    last_shown_at TEXT CHECK (
        last_shown_at IS NULL OR (
            length(last_shown_at) = 32
            AND last_shown_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9][0-9][0-9][0-9]+00:00'
        )
    ),
    created_at TEXT NOT NULL CHECK (
        length(created_at) = 32
        AND created_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9][0-9][0-9][0-9]+00:00'
    ),
    updated_at TEXT NOT NULL CHECK (
        length(updated_at) = 32
        AND updated_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9][0-9][0-9][0-9]+00:00'
    ),
    expires_at TEXT CHECK (
        expires_at IS NULL OR (
            length(expires_at) = 32
            AND expires_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9][0-9][0-9][0-9]+00:00'
        )
    ),
    PRIMARY KEY (tenant_id, project_id, id),
    UNIQUE (tenant_id, project_id, stable_key)
);

CREATE INDEX idx_process_audit_findings_scope_status
    ON process_audit_findings (tenant_id, project_id, status, severity);

CREATE INDEX idx_process_audit_findings_rule
    ON process_audit_findings (tenant_id, project_id, rule_id);

-- Append-only lifecycle history. Finding ids are plain TEXT snapshots without
-- a foreign key so the event log survives the eviction of an expired finding
-- from the bounded working set.
CREATE TABLE process_audit_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL DEFAULT 'default' CHECK (length(tenant_id) BETWEEN 1 AND 128),
    project_id TEXT NOT NULL CHECK (length(project_id) BETWEEN 1 AND 128),
    finding_id TEXT NOT NULL CHECK (length(finding_id) BETWEEN 1 AND 128),
    from_status TEXT NOT NULL CHECK (from_status IN (
        'open',
        'acknowledged',
        'corrected',
        'waived',
        'disproven',
        'expired'
    )),
    to_status TEXT NOT NULL CHECK (to_status IN (
        'open',
        'acknowledged',
        'corrected',
        'waived',
        'disproven',
        'expired'
    )),
    actor_kind TEXT NOT NULL CHECK (actor_kind IN ('orchestrator', 'check', 'person')),
    reason TEXT NOT NULL DEFAULT '' CHECK (length(reason) <= 500),
    evidence_ref TEXT CHECK (
        evidence_ref IS NULL OR (
            length(evidence_ref) BETWEEN 1 AND 256
            AND evidence_ref NOT GLOB '*[^A-Za-z0-9._:/#@-]*'
        )
    ),
    created_at TEXT NOT NULL CHECK (
        length(created_at) = 32
        AND created_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9][0-9][0-9][0-9]+00:00'
    )
);

CREATE INDEX idx_process_audit_events_finding
    ON process_audit_events (tenant_id, project_id, finding_id, created_at);

CREATE INDEX idx_process_audit_events_status
    ON process_audit_events (tenant_id, project_id, to_status);

CREATE TRIGGER process_audit_events_append_only_update
BEFORE UPDATE ON process_audit_events
BEGIN
    SELECT RAISE(ABORT, 'process_audit_events is append-only: UPDATE is not allowed');
END;

CREATE TRIGGER process_audit_events_append_only_delete
BEFORE DELETE ON process_audit_events
BEGIN
    SELECT RAISE(ABORT, 'process_audit_events is append-only: DELETE is not allowed');
END;

CREATE TABLE process_audit_pending (
    tenant_id TEXT NOT NULL DEFAULT 'default' CHECK (length(tenant_id) BETWEEN 1 AND 128),
    project_id TEXT NOT NULL CHECK (length(project_id) BETWEEN 1 AND 128),
    id TEXT NOT NULL CHECK (length(id) BETWEEN 1 AND 128),
    item_key TEXT NOT NULL CHECK (
        length(item_key) BETWEEN 1 AND 256
        AND item_key NOT GLOB '*[^A-Za-z0-9._:/#@-]*'
    ),
    title TEXT NOT NULL CHECK (length(title) BETWEEN 1 AND 200),
    source TEXT NOT NULL CHECK (source IN (
        'advisory',
        'deferred_hardening',
        'unapplied_migration',
        'needed_restart',
        'open_question'
    )),
    opened_at TEXT NOT NULL CHECK (
        length(opened_at) = 32
        AND opened_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9][0-9][0-9][0-9]+00:00'
    ),
    last_shown_at TEXT CHECK (
        last_shown_at IS NULL OR (
            length(last_shown_at) = 32
            AND last_shown_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9][0-9][0-9][0-9]+00:00'
        )
    ),
    backoff_stage INTEGER NOT NULL DEFAULT 0 CHECK (backoff_stage BETWEEN 0 AND 6),
    closed_at TEXT CHECK (
        closed_at IS NULL OR (
            length(closed_at) = 32
            AND closed_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9][0-9][0-9][0-9]+00:00'
        )
    ),
    closure_ref TEXT CHECK (
        closure_ref IS NULL OR (
            length(closure_ref) BETWEEN 1 AND 256
            AND closure_ref NOT GLOB '*[^A-Za-z0-9._:/#@-]*'
        )
    ),
    waived_by TEXT CHECK (
        waived_by IS NULL OR length(waived_by) BETWEEN 1 AND 128
    ),
    waiver_reason TEXT CHECK (
        waiver_reason IS NULL OR length(waiver_reason) BETWEEN 1 AND 500
    ),
    PRIMARY KEY (tenant_id, project_id, id),
    UNIQUE (tenant_id, project_id, item_key),
    CHECK ((waived_by IS NULL) = (waiver_reason IS NULL)),
    CHECK (closure_ref IS NULL OR waived_by IS NULL)
);

CREATE INDEX idx_process_audit_pending_open
    ON process_audit_pending (tenant_id, project_id, closed_at, opened_at);

CREATE INDEX idx_process_audit_pending_scope
    ON process_audit_pending (tenant_id, project_id, opened_at);

-- Per-session display history backing the per-session warning budget. Rows
-- cascade with the finding they reference.
CREATE TABLE process_audit_session_shown (
    tenant_id TEXT NOT NULL DEFAULT 'default' CHECK (length(tenant_id) BETWEEN 1 AND 128),
    project_id TEXT NOT NULL CHECK (length(project_id) BETWEEN 1 AND 128),
    session_id TEXT NOT NULL CHECK (
        length(session_id) BETWEEN 1 AND 128
        AND session_id NOT GLOB '*[^A-Za-z0-9._:-]*'
    ),
    finding_id TEXT NOT NULL CHECK (length(finding_id) BETWEEN 1 AND 128),
    shown_at TEXT NOT NULL CHECK (
        length(shown_at) = 32
        AND shown_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9][0-9][0-9][0-9]+00:00'
    ),
    PRIMARY KEY (tenant_id, project_id, session_id, finding_id),
    FOREIGN KEY (tenant_id, project_id, finding_id)
        REFERENCES process_audit_findings(tenant_id, project_id, id) ON DELETE CASCADE
);

CREATE INDEX idx_process_audit_session_shown_scope
    ON process_audit_session_shown (tenant_id, project_id, session_id, shown_at);
