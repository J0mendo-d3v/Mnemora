# Memory, Curator and lineage

Mnemora stores project, personal and user memories as stateful items with
immutable versions, sources, evidence and an append-only event trail
(`memory_items`, `memory_versions`, `memory_sources`, `memory_evidence`,
`memory_events`, `memory_idempotency`). `memory_fts` indexes current content for
lexical retrieval.

## States and terminal `DELETED`

States follow spec 7.2: `CANDIDATE`, `ACTIVE`, `UNCERTAIN`, `DEPRECATED` and
`DELETED`. Allowed transitions live in `backend/src/mnemora/memory/transitions.py`.
`DELETED` is terminal: no transition leaves it.

Deduplication is deterministic over `(tenant_id, project_id, memory_type,
content_hash)`, but only for non-deleted items. Migration
`0012_memory_reappearance.sql` replaces the original full unique constraint with
a partial unique index over rows whose state is not `DELETED`.

Consequences:

- Re-ingesting content whose only existing item is `DELETED` creates a **new**
  memory with a new id, version 1 and fresh lineage/events. The old `DELETED`
  row and its lineage are left untouched.
- Repeating the original ingest `idempotency_key` still replays the stored
  original response and writes nothing new.
- Non-deleted duplicates still reuse the existing item and only append new
  sources/evidence when needed.

`DELETED` currently removes FTS and embedding vectors/cache entries in the same
Curator transaction; the `memory_*` content, versions, sources and evidence rows
are retained. Consent-gated physical purge and retention policy are handled
separately and are not exposed by the maintenance routes below.

## Curator-only writes

Curator is the only writer of memory content and state (spec 7.3). In code:

- `mnemora.memory.authorization.MemoryWriteCapability` is an opaque capability.
  Only `CuratorService` imports `issue_memory_write_capability`; constructing the
  capability directly fails with `MemoryWriteNotAuthorized`.
- `SqliteMemoryUnitOfWork.transaction(capability)` and every SQLite memory write
  repository (items, versions, sources, evidence, events, idempotency, search
  index and embedding cleanup) check the capability before writing. Missing or
  forged capabilities raise `MemoryWriteNotAuthorized` with a generic message
  and persist nothing.
- Read paths (retrieval, advisor, capture and context engine) do not require a
  write capability; they continue to use read-only ports and repositories.
- An architecture test (`backend/tests/test_memory_write_architecture.py`)
  forbids other bounded contexts from importing the memory write ports and
  repositories directly.

## Controlled maintenance API

Non-destructive Curator maintenance operations are exposed under `/v1/memory`:

| Route | Effect | Audit action |
| --- | --- | --- |
| `POST /v1/memory/{memory_id}/promote` | `CANDIDATE`/`UNCERTAIN` -> `ACTIVE` | `memory.promote` |
| `POST /v1/memory/{memory_id}/mark-uncertain` | `CANDIDATE`/`ACTIVE` -> `UNCERTAIN` | `memory.mark_uncertain` |
| `POST /v1/memory/{memory_id}/deprecate` | `CANDIDATE`/`ACTIVE`/`UNCERTAIN` -> `DEPRECATED` | `memory.deprecate` |

Rules:

- Bearer authentication and server-authoritative tenant matching are identical
  to `POST /v1/memory/ingest`; `project_id` is a required query parameter, and
  the optional `tenant_id` query must match the server tenant.
- Request body: `actor` (1-128 chars), `reason` (1-1000 chars) and optional
  `evidence_ref` (1-256 chars). Surrounding whitespace is trimmed before length
  validation and storage; empty or whitespace-only values are rejected with
  `422`, including `evidence_ref` when present. Blank `evidence_ref` is rejected
  rather than treated as absent. Unknown fields are rejected.
- Unknown ids and ids outside the requested tenant/project return `404` with
  `{"detail": "memory not found"}`. Foreign tenant queries return `403`.
- Transitions not allowed by `memory/transitions.py` return `409` and write
  nothing. No HTTP route performs `DELETED`; destructive deletion requires the
  separate consent and purge flow, so `DELETED` cannot be reached through these
  routes.
- Every successful maintenance transition with a reason (all three routes
  require one) writes an append-only row in `audit_events` in the same
  transaction as the state change and `memory_events` entry. Audit rows store
  identifiers and metadata only: actor, action,
  subject type/id, `memory_id`, `from_state`, `to_state`, `reason` and
  `evidence_ref`. Memory content is never written to audit rows. If the audit
  write fails, the state transition and lineage event roll back together.
