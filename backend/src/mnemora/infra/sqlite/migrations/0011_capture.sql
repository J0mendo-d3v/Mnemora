-- Phase 5 capture journal schema (S6, S7; D3, D4).
-- Pre-release note: migration 0011 is unreleased and may be edited in place;
-- its checksum must only be pinned once the migration ships.
-- Owned tables use the reserved `capture_` prefix and carry tenant_id and
-- project_id on every table. Events and watermarks reference their session
-- through composite scoped foreign keys. capture_events is append-only at the
-- database level; capture_sessions and capture_watermarks are updated by the
-- capture repository. No foreign key crosses into memory_*, code_* or advisor_*
-- tables: the journal is read-only with respect to them.

CREATE TABLE capture_sessions (
    tenant_id TEXT NOT NULL DEFAULT 'default' CHECK (length(tenant_id) > 0),
    project_id TEXT NOT NULL CHECK (length(project_id) > 0),
    session_id TEXT NOT NULL CHECK (
        length(session_id) BETWEEN 1 AND 128
        AND session_id NOT GLOB '*[^A-Za-z0-9._:-]*'
    ),
    harness TEXT NOT NULL CHECK (
        length(harness) BETWEEN 1 AND 64
        AND harness NOT GLOB '*[^A-Za-z0-9._:@-]*'
    ),
    first_seen_at TEXT NOT NULL CHECK (
        length(first_seen_at) = 32
        AND first_seen_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9][0-9][0-9][0-9]+00:00'
    ),
    last_seen_at TEXT NOT NULL CHECK (
        length(last_seen_at) = 32
        AND last_seen_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9][0-9][0-9][0-9]+00:00'
    ),
    ended_at TEXT CHECK (
        ended_at IS NULL OR (
            length(ended_at) = 32
            AND ended_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9][0-9][0-9][0-9]+00:00'
        )
    ),
    event_count INTEGER NOT NULL DEFAULT 0 CHECK (event_count >= 0),
    PRIMARY KEY (tenant_id, project_id, session_id)
);

CREATE INDEX idx_capture_sessions_project
    ON capture_sessions (tenant_id, project_id, last_seen_at);

CREATE TABLE capture_events (
    tenant_id TEXT NOT NULL DEFAULT 'default' CHECK (length(tenant_id) > 0),
    project_id TEXT NOT NULL CHECK (length(project_id) > 0),
    session_id TEXT NOT NULL CHECK (
        length(session_id) BETWEEN 1 AND 128
        AND session_id NOT GLOB '*[^A-Za-z0-9._:-]*'
    ),
    source TEXT NOT NULL CHECK (
        length(source) BETWEEN 1 AND 32
        AND source NOT GLOB '*[^A-Za-z0-9._:-]*'
    ),
    seq INTEGER NOT NULL CHECK (seq >= 0),
    event_type TEXT NOT NULL CHECK (event_type IN (
        'SESSION_STARTED',
        'TOOL_EXECUTED',
        'TOOL_FAILED',
        'FILE_CHANGED',
        'SESSION_COMPACTED',
        'SESSION_ENDED'
    )),
    occurred_at TEXT NOT NULL CHECK (
        length(occurred_at) = 32
        AND occurred_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9][0-9][0-9][0-9]+00:00'
    ),
    received_at TEXT NOT NULL CHECK (
        length(received_at) = 32
        AND received_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9][0-9][0-9][0-9]+00:00'
    ),
    harness TEXT NOT NULL CHECK (
        length(harness) BETWEEN 1 AND 64
        AND harness NOT GLOB '*[^A-Za-z0-9._:@-]*'
    ),
    actor TEXT NOT NULL CHECK (
        length(actor) BETWEEN 1 AND 64
        AND actor NOT GLOB '*[^A-Za-z0-9._:@-]*'
    ),
    tool_name TEXT CHECK (tool_name IS NULL OR length(tool_name) BETWEEN 1 AND 64),
    outcome TEXT CHECK (outcome IS NULL OR outcome IN ('OK', 'ERROR', 'CANCELLED')),
    duration_ms INTEGER CHECK (
        duration_ms IS NULL OR (duration_ms >= 0 AND duration_ms <= 86400000)
    ),
    path_refs TEXT NOT NULL CHECK (json_valid(path_refs)),
    counts TEXT NOT NULL CHECK (json_valid(counts)),
    evidence_ref TEXT CHECK (evidence_ref IS NULL OR length(evidence_ref) BETWEEN 1 AND 256),
    redactions INTEGER NOT NULL DEFAULT 0 CHECK (redactions >= 0),
    PRIMARY KEY (tenant_id, project_id, session_id, source, seq),
    FOREIGN KEY (tenant_id, project_id, session_id)
        REFERENCES capture_sessions(tenant_id, project_id, session_id) ON DELETE CASCADE
);

CREATE INDEX idx_capture_events_session
    ON capture_events (tenant_id, project_id, session_id, occurred_at);

CREATE INDEX idx_capture_events_type
    ON capture_events (tenant_id, project_id, session_id, event_type);

CREATE INDEX idx_capture_events_tool
    ON capture_events (tenant_id, project_id, session_id, event_type, tool_name);

CREATE TRIGGER capture_events_append_only_update
BEFORE UPDATE ON capture_events
BEGIN
    SELECT RAISE(ABORT, 'capture_events is append-only: UPDATE is not allowed');
END;

CREATE TRIGGER capture_events_append_only_delete
BEFORE DELETE ON capture_events
BEGIN
    SELECT RAISE(ABORT, 'capture_events is append-only: DELETE is not allowed');
END;

CREATE TABLE capture_watermarks (
    tenant_id TEXT NOT NULL DEFAULT 'default' CHECK (length(tenant_id) > 0),
    project_id TEXT NOT NULL CHECK (length(project_id) > 0),
    session_id TEXT NOT NULL CHECK (
        length(session_id) BETWEEN 1 AND 128
        AND session_id NOT GLOB '*[^A-Za-z0-9._:-]*'
    ),
    source TEXT NOT NULL CHECK (
        length(source) BETWEEN 1 AND 32
        AND source NOT GLOB '*[^A-Za-z0-9._:-]*'
    ),
    last_seq INTEGER NOT NULL CHECK (last_seq >= 0),
    last_contiguous_seq INTEGER NOT NULL DEFAULT -1 CHECK (last_contiguous_seq >= -1),
    updated_at TEXT NOT NULL CHECK (
        length(updated_at) = 32
        AND updated_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9][0-9][0-9][0-9]+00:00'
    ),
    PRIMARY KEY (tenant_id, project_id, session_id, source),
    FOREIGN KEY (tenant_id, project_id, session_id)
        REFERENCES capture_sessions(tenant_id, project_id, session_id) ON DELETE CASCADE
);
