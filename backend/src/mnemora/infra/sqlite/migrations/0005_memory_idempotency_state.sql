-- Phase 1 idempotency replay result state (spec 24.7; decision D4).
-- Replays must return the original ingest result state even after Curator
-- state transitions, so the original state is stored with the result.

ALTER TABLE memory_idempotency
ADD COLUMN state TEXT NOT NULL DEFAULT 'CANDIDATE' CHECK (state IN (
    'CANDIDATE',
    'ACTIVE',
    'UNCERTAIN',
    'DEPRECATED',
    'DELETED'
));
