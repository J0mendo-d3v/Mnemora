-- Spec 7.6: DELETED is terminal; a later reappearance creates a new memory.
-- Replace the full dedup UNIQUE constraint with a PARTIAL UNIQUE index over
-- non-deleted items so the old DELETED row is preserved untouched and a new
-- memory item can be created for the same content hash.
-- SQLite cannot drop a table constraint in place, so memory_items is rebuilt
-- with identical columns, CHECK constraints and foreign keys. The migration
-- runner disables foreign_keys around this migration and verifies the rebuilt
-- table with PRAGMA foreign_key_check before committing; child tables keep
-- referencing memory_items(id) and all data is copied verbatim.

CREATE TABLE memory_items_new (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL DEFAULT 'default',
    project_id TEXT NOT NULL,
    memory_type TEXT NOT NULL CHECK (memory_type IN (
        'PROJECT_MEMORY',
        'PERSONAL_GLOBAL_KNOWLEDGE',
        'USER_MEMORY'
    )),
    state TEXT NOT NULL DEFAULT 'CANDIDATE' CHECK (state IN (
        'CANDIDATE',
        'ACTIVE',
        'UNCERTAIN',
        'DEPRECATED',
        'DELETED'
    )),
    confidence TEXT NOT NULL DEFAULT 'MEDIUM' CHECK (confidence IN (
        'LOW',
        'MEDIUM',
        'HIGH',
        'VERIFIED'
    )),
    content_hash TEXT NOT NULL,
    current_version_id TEXT REFERENCES memory_versions(id),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

INSERT INTO memory_items_new (
    id, tenant_id, project_id, memory_type, state, confidence, content_hash,
    current_version_id, created_at, updated_at
)
SELECT
    id, tenant_id, project_id, memory_type, state, confidence, content_hash,
    current_version_id, created_at, updated_at
FROM memory_items;

DROP TABLE memory_items;

ALTER TABLE memory_items_new RENAME TO memory_items;

CREATE INDEX idx_memory_items_scope
    ON memory_items (tenant_id, project_id, memory_type, state);

CREATE INDEX idx_memory_items_state
    ON memory_items (tenant_id, project_id, state);

CREATE UNIQUE INDEX idx_memory_items_unique_non_deleted
    ON memory_items (tenant_id, project_id, memory_type, content_hash)
    WHERE state <> 'DELETED';
