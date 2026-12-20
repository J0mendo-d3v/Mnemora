-- Phase 2 embedding profiles and exact cache (spec 8.4, 8.5; decisions D4, D5).
-- Profile rows pin the model, runtime and preprocessing configuration that
-- produced a vector. Cache rows are keyed by the D4 hash and stay independent
-- of any vector table so the vector index can be rebuilt without losing a
-- valid embedding (S7).

CREATE TABLE embedding_profiles (
    profile_id TEXT PRIMARY KEY NOT NULL,
    tenant_id TEXT NOT NULL DEFAULT 'default',
    project_id TEXT NOT NULL DEFAULT 'default',
    provider_id TEXT NOT NULL,
    model_id TEXT NOT NULL,
    model_revision TEXT NOT NULL,
    tokenizer_revision TEXT NOT NULL,
    runtime TEXT NOT NULL,
    precision TEXT NOT NULL,
    dimensions INTEGER NOT NULL CHECK (dimensions = 384),
    normalization TEXT NOT NULL,
    task_type TEXT NOT NULL,
    preprocessing_version TEXT NOT NULL,
    chunking_version TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE embedding_cache (
    cache_key TEXT PRIMARY KEY NOT NULL,
    tenant_id TEXT NOT NULL DEFAULT 'default',
    project_id TEXT NOT NULL DEFAULT 'default',
    profile_id TEXT NOT NULL,
    dimensions INTEGER NOT NULL CHECK (dimensions = 384),
    vector BLOB NOT NULL CHECK (length(vector) = dimensions * 4),
    created_at TEXT NOT NULL
);

CREATE INDEX idx_embedding_cache_profile ON embedding_cache (profile_id);
