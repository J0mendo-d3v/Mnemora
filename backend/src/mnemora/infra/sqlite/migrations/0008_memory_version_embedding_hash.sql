-- Persist the NFKC+trim embedding content hash on memory versions so Curator
-- deletion checks whether content is still reachable with an indexed lookup
-- instead of scanning and normalizing every corpus version (spec 7.6, D6).
-- Existing rows are backfilled by the migration runner in SQL-free Python
-- using the exact embedding normalization/cache-key normalization.

ALTER TABLE memory_versions
    ADD COLUMN embedding_content_hash TEXT NOT NULL DEFAULT '';

CREATE INDEX idx_memory_versions_embedding_hash
    ON memory_versions (embedding_content_hash);
