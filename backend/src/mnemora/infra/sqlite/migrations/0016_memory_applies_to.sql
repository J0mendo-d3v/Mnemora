-- T11 part B (S4): constraint scope terms on memory_items.
-- A constraint may name the terms it applies to as a JSON array of short
-- strings. The column stays nullable so older rows keep their meaning, and the
-- CHECK rejects any value that is not a valid JSON array.

ALTER TABLE memory_items ADD COLUMN applies_to TEXT CHECK (
    applies_to IS NULL OR (json_valid(applies_to) AND json_type(applies_to) = 'array')
);
