# Deletion, retention and backups

This policy describes exactly what a consent-gated destructive delete removes
from the live SQLite database and what remains under retention (spec 7.3, 7.5,
7.6, 16.2, 16.3). It applies to `DELETE /v1/memory/{memory_id}` in
[`memory.md`](memory.md).

## Deletion is logical plus physical

A successful delete requires a recorded approval (`memory_approvals`, linked to
its `audit_events` row) and runs in one SQLite transaction:

1. The `memory_items` row becomes a terminal `DELETED` tombstone and its
   `current_version_id` is cleared.
2. The following data for that memory is **physically deleted** (`DELETE`, not
   soft-deleted) in the same transaction:
   - `memory_versions`: every version row, including all content text and
     content hashes;
   - `memory_sources`: every source row (type, actor, session/harness and
     artifact references);
   - `memory_evidence`: every evidence row (type, reference and excerpt,
     including textual evidence excerpts);
   - `embedding_vectors`: every vector for every version and embedding profile
     of the memory;
   - `embedding_cache`: every exact-cache vector reachable only from this
     memory's versions and profiles. A cache entry shared with another
     non-deleted memory version stays;
   - `memory_fts`: the memory's FTS5 index row (indexed content).
   - `memory_anchors`: anchor links of the memory, which carry no content.
   - `memory_feedback`: outcome signals recorded for the memory and session.
3. The same transaction also cleans text that quoted the memory: proposals
   referencing it are invalidated (operations and base maps cleared, neutral
   summary), proposals that only quoted the text are redacted, stored Advisor
   verdicts quoting the text are redacted with their `output_hash` recomputed,
   Advisor evidence rows pointing at the memory are deleted, and supersede
   idempotency rows that reference it are removed.
4. The state change, lineage event, deletion audit event and delete idempotency
   result commit atomically. If any write fails, all of the deletion and purge
   rolls back and the memory remains in its previous state.

### Delete by origin

`DELETE /v1/memory/origin/{session_id}?project_id=` applies the same physical
purge to memories whose only source is that session. A memory that also has
evidence or a source from another session is kept; only the targeted session's
evidence rows (with their excerpts) and source rows are deleted. Removed excerpt
text and content of deleted memories are also scrubbed from proposals and
stored Advisor verdicts as above, and supersede idempotency rows for deleted
memories are removed. One `memory.delete_by_origin` audit row records counts and
memory ids without storing removed text; idempotent replays are stored in
`memory_origin_delete_idempotency` and write nothing new.

The CLI `mnemora memory delete-origin` and the Pi human command
`/mnemora:delete-origin` invoke this route. Both require explicit human
confirmation (a typed session id in the CLI, `ctx.ui.confirm` in Pi) and are
not agent tools. The CLI sends `X-Mnemora-Human` when a human credential is
configured; the Pi adapter never reads or sends that credential.

There is no recovered data or history in the live database after this
transaction except the retained metadata listed below.

## What remains in the live database (retention)

The deleted memory's content is not recoverable from the live database, but
these non-content rows deliberately remain:

- `memory_items` tombstone row: `id`, `tenant_id`, `project_id`, `memory_type`,
  `state = DELETED`, `confidence`, `content_hash`, `current_version_id = NULL`,
  `created_at`, `updated_at`. No content text, version rows or excerpts remain.
  The tombstone keeps `DELETED` terminal and lets later re-ingestion create a
  new memory instead of reviving this one.
- `memory_approvals`: append-only consent records (`approval_id`, scope,
  `memory_id`, `operation = DELETE`, `actor`, `reason`, `approved_at`,
  `audit_event_id`).
- `audit_events`: append-only `memory.delete_approved` and `memory.delete` rows
  with actor, action, subject, `memory_id`, `approval_id`, `from_state`,
  `to_state`, `reason`, purge counts per store and timestamps. Audit rows never
  contain memory content, evidence excerpts, sources or embedding vectors.
- `memory_events`: append-only lineage events for the memory (event types,
  actor, session/harness identifiers, confidence, evidence references and
  payloads such as state transitions, reasons and approval ids). They contain
  references and metadata, not memory content text or evidence excerpts.
- `memory_idempotency`: original ingest idempotency records (`memory_id`,
  `version_id`, state, created flag, key, timestamps; no content), retained so
  replaying the original ingest key remains stable.
- `memory_operation_idempotency`: maintenance/delete replay results
  (`operation`, `memory_id`, resulting state, `approval_id`, key, timestamp; no
  content), retained so lost-response retries are idempotent.
- `embedding_profiles`: profile definitions (model/runtime/preprocessing
  metadata; no vectors or content).
- All rows of other memories, including shared `embedding_cache` entries and
  their `memory_fts` rows, remain untouched.

## Backups, WAL and retention window

Mnemora does not create, rotate or expire backups automatically. Operators are
responsible for any SQLite file copy, `sqlite3.Connection.backup` snapshot,
filesystem snapshot, WAL archive or external dump.

- **Backups retain deleted data until they expire.** A backup taken before a
  delete still contains the memory's content, versions, sources, evidence,
  embeddings, FTS rows and cache. Deleting from the live database cannot remove
  copies from existing backups. No total purge should be promised while
  unexpired backups exist (spec 7.6).
- **Retention window.** The deployment's backup retention window must be
  explicit and enforced by the operator. The default policy for a Mnemora
  installation is a maximum backup retention of **30 days**; each backup must
  be destroyed or overwritten when its window expires, and any restored backup
  that reintroduces deleted data must be treated as a new exposure until it is
  re-deleted and re-expired. Offline or external copies follow the same
  window.
- **SQLite files and WAL.** Live database files are owner-only: the connection
  factory creates a new data directory as `0700` and forces the database file and
  its `-wal`/`-shm` sidecars to `0600` on every open. Deleting rows in a
  transaction removes them from
  the logical database, but SQLite may keep old bytes in the write-ahead log
  (`-wal`) or free pages of the database file until a checkpoint, `VACUUM` or
  filesystem overwrite. For stronger media sanitization after deletion,
  operators should run `PRAGMA wal_checkpoint(TRUNCATE)` and `VACUUM` (or
  destroy the file per the backup policy) and include those derivatives in the
  same retention window.
- **Derived data in the MVP.** The MVP stores no knowledge/document graphs.
  Code-intelligence tables index source code, not memory content. Embedding
  vectors and cache entries for the deleted memory are purged from the live
  database as listed above. Transient in-memory copies disappear when the
  process exits; structured logs record identifiers and errors, not memory
  content.

## Consent evidence

Each destructive delete keeps sufficient audit evidence to show who approved
and performed the deletion, for which tenant/project/memory, when, why, which
state it moved from and how many rows were purged in each store, without
retaining the purged content itself. The `memory.delete` audit row and the
`MEMORY_DELETED` lineage event record the approval's `actor` as the actor; with
the single shared bearer-token auth model there is no separate executor
identity or role today. Approval and audit tables are append-only
at the database level (UPDATE and DELETE triggers abort), and the delete route
rejects a missing or mismatched approval with `403` without changing data.
