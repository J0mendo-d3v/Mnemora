-- S12 follow-up: partial index for supersession links on memory_items.
-- Queries that resolve the replacement of a closed memory or check which
-- memories point at a given memory filter on superseded_by being present.

CREATE INDEX idx_memory_items_superseded_by
    ON memory_items (superseded_by)
    WHERE superseded_by IS NOT NULL;
