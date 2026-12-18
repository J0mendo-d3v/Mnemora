-- Phase 2 embedding vector table (spec 9; decisions D5, D7).
-- One float32 384-d vector BLOB per (memory version, embedding profile).
-- tenant_id/project_id are reserved scope columns copied from the memory
-- version; the vector index (SQLite-Vector metadata) is rebuilt from this
-- table without calling an embedding provider.

CREATE TABLE embedding_vectors (
    memory_version_id TEXT NOT NULL REFERENCES memory_versions(id),
    profile_id TEXT NOT NULL REFERENCES embedding_profiles(profile_id),
    tenant_id TEXT NOT NULL DEFAULT 'default',
    project_id TEXT NOT NULL DEFAULT 'default',
    dimensions INTEGER NOT NULL CHECK (dimensions = 384),
    vector BLOB NOT NULL CHECK (length(vector) = dimensions * 4),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (memory_version_id, profile_id)
);

CREATE INDEX idx_embedding_vectors_profile ON embedding_vectors (profile_id);
