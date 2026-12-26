-- W9, S11, B4: extractor-version key per indexed file.
-- `code_files.extractor_version` records the extractor version that produced
-- the stored symbols of that file. A row from an earlier run (including every
-- row written before this migration) carries the empty string, so the next
-- incremental sync re-extracts exactly the files whose stored version differs
-- from the current extractor version and a fixed extractor reaches files that
-- are already indexed. The column stores only a short bounded identifier,
-- never file content.

ALTER TABLE code_files
    ADD COLUMN extractor_version TEXT NOT NULL DEFAULT ''
    CHECK (length(extractor_version) <= 64);
