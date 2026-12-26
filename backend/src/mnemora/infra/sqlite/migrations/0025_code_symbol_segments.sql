-- C2, S3, S10: identifier-segment FTS companion index for symbol search.
-- Additive: keeps `code_symbol_fts` unchanged and mirrors its rowid/id/scope
-- mapping in a companion FTS5 table holding only bounded, lower-cased segment
-- tokens derived from `name` and `qualified_name`. Rows are maintained in the
-- same per-file savepoint as the symbols and rebuilt from `code_symbols`; the
-- Python backfill step in the migration runner populates existing symbols
-- without touching stored data.

CREATE VIRTUAL TABLE code_symbol_segment_fts USING fts5(
    symbol_id UNINDEXED,
    tenant_id UNINDEXED,
    project_id UNINDEXED,
    segments,
    tokenize = 'unicode61 remove_diacritics 2'
);

CREATE INDEX idx_code_symbol_segment_fts_content_symbol_id
    ON code_symbol_segment_fts_content (c0);
