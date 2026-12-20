-- Phase 1 FTS5 search index over the current memory version content
-- (spec 6, 7.5; decision D6). The Curator keeps it in sync in the same
-- transaction as each write; DELETED memories are never indexed.

CREATE VIRTUAL TABLE memory_fts USING fts5(
    memory_id UNINDEXED,
    tenant_id UNINDEXED,
    project_id UNINDEXED,
    state UNINDEXED,
    content,
    tokenize = 'unicode61 remove_diacritics 2'
);

INSERT INTO memory_fts (memory_id, tenant_id, project_id, state, content)
SELECT i.id, i.tenant_id, i.project_id, i.state, v.content
FROM memory_items AS i
JOIN memory_versions AS v ON v.id = i.current_version_id
WHERE i.state <> 'DELETED';
