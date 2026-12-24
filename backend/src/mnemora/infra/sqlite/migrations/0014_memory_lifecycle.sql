-- S12, S3, S4: memory lifecycle schema.
-- Extend memory_items with memory kinds, validity dates and supersession links
-- without rebuilding the table, so lineage children stay attached. The partial
-- dedup index now only guards currently open rows, which allows returning to an
-- earlier fact after it was closed. A second partial unique index guarantees at
-- most one current ACTIVE decision per topic.

ALTER TABLE memory_items ADD COLUMN kind TEXT NOT NULL DEFAULT 'fact' CHECK (kind IN (
    'fact',
    'decision',
    'constraint',
    'convention',
    'gotcha',
    'dead_end',
    'preference'
));

ALTER TABLE memory_items ADD COLUMN topic_key TEXT;

ALTER TABLE memory_items ADD COLUMN valid_from TEXT;

ALTER TABLE memory_items ADD COLUMN valid_to TEXT CHECK (
    valid_to IS NULL OR valid_from IS NULL OR valid_to > valid_from
);

ALTER TABLE memory_items ADD COLUMN superseded_by TEXT REFERENCES memory_items(id);

DROP INDEX IF EXISTS idx_memory_items_unique_non_deleted;

CREATE UNIQUE INDEX idx_memory_items_unique_current
    ON memory_items (tenant_id, project_id, memory_type, content_hash)
    WHERE state <> 'DELETED' AND valid_to IS NULL;

CREATE UNIQUE INDEX idx_memory_items_current_decision
    ON memory_items (tenant_id, project_id, topic_key)
    WHERE kind = 'decision' AND state = 'ACTIVE' AND valid_to IS NULL AND topic_key IS NOT NULL;

CREATE TABLE memory_supersede_idempotency (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL DEFAULT 'default' CHECK (length(tenant_id) > 0),
    project_id TEXT NOT NULL CHECK (length(project_id) > 0),
    idempotency_key TEXT NOT NULL CHECK (length(idempotency_key) > 0),
    previous_id TEXT NOT NULL REFERENCES memory_items(id),
    new_memory_id TEXT NOT NULL REFERENCES memory_items(id),
    new_version_id TEXT,
    new_content_hash TEXT NOT NULL,
    since TEXT NOT NULL,
    reason TEXT NOT NULL CHECK (length(reason) > 0),
    actor TEXT NOT NULL CHECK (length(actor) > 0),
    state TEXT NOT NULL CHECK (state IN (
        'CANDIDATE',
        'ACTIVE',
        'UNCERTAIN',
        'DEPRECATED',
        'DELETED'
    )),
    created_at TEXT NOT NULL,
    UNIQUE (tenant_id, project_id, idempotency_key)
);

CREATE INDEX idx_memory_supersede_previous
    ON memory_supersede_idempotency (previous_id);

CREATE INDEX idx_memory_supersede_new
    ON memory_supersede_idempotency (new_memory_id);
