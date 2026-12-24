-- S9, S12: code-linked memory anchors.
-- Anchors link a memory to a repository-relative file and symbol by qualified
-- name plus the file hash seen when the link was created. There is no foreign
-- key to code_symbols because symbols are recreated on every reindex. Deleting
-- the memory cascades its anchors; the curator also purges them explicitly on
-- physical delete and delete-by-origin.

CREATE TABLE memory_anchors (
    memory_id TEXT NOT NULL REFERENCES memory_items(id) ON DELETE CASCADE,
    tenant_id TEXT NOT NULL DEFAULT 'default' CHECK (length(tenant_id) > 0),
    project_id TEXT NOT NULL CHECK (length(project_id) > 0),
    relative_path TEXT NOT NULL CHECK (length(relative_path) > 0),
    qualified_name TEXT NOT NULL DEFAULT '',
    file_sha256 TEXT NOT NULL CHECK (length(file_sha256) = 64),
    created_at TEXT NOT NULL,
    PRIMARY KEY (memory_id, relative_path, qualified_name)
);

CREATE INDEX idx_memory_anchors_scope_path
    ON memory_anchors (tenant_id, project_id, relative_path);
