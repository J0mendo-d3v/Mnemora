-- S16: per-project Tier 2 auto-apply configuration. A missing row means
-- auto-apply is disabled with the default 24 hour veto window. The window is
-- bounded between one minute and thirty days, matching the service bounds.

CREATE TABLE memory_tier2_project_config (
    tenant_id TEXT NOT NULL DEFAULT 'default' CHECK (length(tenant_id) > 0),
    project_id TEXT NOT NULL CHECK (length(project_id) > 0),
    enabled INTEGER NOT NULL DEFAULT 0 CHECK (enabled IN (0, 1)),
    veto_window_seconds INTEGER NOT NULL DEFAULT 86400 CHECK (
        veto_window_seconds BETWEEN 60 AND 2592000
    ),
    updated_at TEXT NOT NULL,
    updated_by TEXT NOT NULL CHECK (length(updated_by) > 0),
    PRIMARY KEY (tenant_id, project_id)
);
