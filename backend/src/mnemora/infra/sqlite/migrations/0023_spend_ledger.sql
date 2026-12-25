-- W1, S2, S11, S13: local spending ledger and refusal counter.
-- Operational telemetry with no content text: every row records who spent
-- tokens (tenant, project, session), the source of the spend, the feature that
-- requested it, a reason code from the closed registry, the estimated tokens
-- (characters divided by the documented ratio) and the real tokens when the
-- harness reports them, whether the content was used when known, and the
-- timestamp in canonical fixed-width UTC text. The table is NOT append-only:
-- delete by origin and a future project purge remove the rows of the purged
-- session or project.

CREATE TABLE spend_ledger (
    tenant_id TEXT NOT NULL DEFAULT 'default' CHECK (length(tenant_id) > 0),
    project_id TEXT NOT NULL CHECK (length(project_id) > 0),
    entry_id TEXT NOT NULL CHECK (length(entry_id) BETWEEN 1 AND 128),
    session_id TEXT NOT NULL CHECK (
        length(session_id) BETWEEN 1 AND 128
        AND session_id NOT GLOB '*[^A-Za-z0-9._:-]*'
    ),
    source TEXT NOT NULL CHECK (source IN (
        'injection',
        'tool_result',
        'curator_model',
        'consultant'
    )),
    feature TEXT NOT NULL CHECK (
        length(feature) BETWEEN 1 AND 64
        AND feature NOT GLOB '*[^A-Za-z0-9._:-]*'
    ),
    reason_code TEXT NOT NULL CHECK (
        length(reason_code) BETWEEN 1 AND 64
        AND reason_code NOT GLOB '*[^A-Za-z0-9._:-]*'
    ),
    estimated_tokens INTEGER NOT NULL CHECK (estimated_tokens >= 0),
    actual_tokens INTEGER CHECK (actual_tokens IS NULL OR actual_tokens >= 0),
    used INTEGER CHECK (used IS NULL OR used IN (0, 1)),
    created_at TEXT NOT NULL CHECK (
        length(created_at) = 32
        AND created_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9][0-9][0-9][0-9]+00:00'
    ),
    PRIMARY KEY (tenant_id, project_id, entry_id)
);

CREATE INDEX idx_spend_ledger_scope_created
    ON spend_ledger (tenant_id, project_id, created_at);

CREATE INDEX idx_spend_ledger_session
    ON spend_ledger (tenant_id, project_id, session_id);

-- One row per refused request carrying an unknown reason code. Codes are
-- sanitized identifier text; the rejected payload is never stored.
CREATE TABLE spend_refusals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL DEFAULT 'default' CHECK (length(tenant_id) > 0),
    project_id TEXT NOT NULL CHECK (length(project_id) > 0),
    refusal_code TEXT NOT NULL CHECK (
        length(refusal_code) BETWEEN 1 AND 64
        AND refusal_code NOT GLOB '*[^A-Za-z0-9._:-]*'
    ),
    created_at TEXT NOT NULL CHECK (
        length(created_at) = 32
        AND created_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9][0-9][0-9][0-9]+00:00'
    )
);

CREATE INDEX idx_spend_refusals_scope_created
    ON spend_refusals (tenant_id, project_id, created_at);
