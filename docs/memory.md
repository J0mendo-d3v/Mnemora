# Memory, Curator and lineage

Mnemora stores project, personal and user memories as stateful items with
immutable versions, sources, evidence and an append-only event trail
(`memory_items`, `memory_versions`, `memory_sources`, `memory_evidence`,
`memory_events`, `memory_idempotency`, `memory_operation_idempotency`,
`memory_approvals`). `memory_fts` indexes current content for lexical retrieval.

Every mutation request (`POST`, `PUT`, `PATCH`, `DELETE`) is bounded by the ASGI
body-limit middleware before routing or authentication: capture events use their
256 KiB batch limit and all other mutation routes use a 1 MiB default limit. An
oversized body returns `413` with `{"detail": "request body too large"}` and
writes nothing.

## Stored content and dedup normalization (C1)

Ingestion stores `observation.content.strip()` verbatim as `memory_versions.content`:
only surrounding whitespace is trimmed. Internal whitespace, indentation, newlines,
case, paths and Unicode are preserved. `memory_fts` and embedding indexing use that
stored text.

The normalized form (NFKC, casefold, collapsed internal whitespace) is used only to
compute `content_hash` for exact deduplication, which stays scoped by `(tenant_id,
project_id, memory_type, content_hash)`. Keeping the normalized hash is a deliberate
choice: `MAX` and `max` (and other case, whitespace or NFKC variants) remain
duplicates, and the partial unique dedup index is unchanged.

Memories stored before this change hold normalized text (`texto normalizado,
original no disponible`). Their original content was never persisted and cannot be
restored.

## Idempotency conflicts (A9)

Repeating an ingest `idempotency_key` with the same content hash replays the stored
result (`200` with `duplicate: true`) and writes nothing. Reusing the same key with a
different content hash returns `409` with
`{"detail": "idempotency key already used for a different request"}` and writes
nothing.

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
  tombstone row is retained.
- Repeating the original ingest `idempotency_key` with the same content hash still
  replays the stored original response and writes nothing new. Reusing that key for
  a different content hash returns `409` and writes nothing.
- Non-deleted duplicates still reuse the existing item and only append new
  sources/evidence when needed.

## Textual evidence excerpts (S6)

Ingestion and supersede accept an optional `excerpt` field of at most 500
characters. The excerpt passes the shared secret filter before any write; credential-like or
over-length text returns `422` and stores nothing. Non-blank excerpts are
trimmed and stored on every created `memory_evidence` row (the column existed
in the lineage schema but was previously unused). Duplicate ingestion adds
evidence per distinct session: the same session repeating the same reference
writes no new evidence row, while another session backing the same memory adds
its own source and evidence rows, even when the reference string matches.

The excerpt is review material, not context: it is exposed in proposal
operations (`create`, `supersede` and `reinforce` carry an optional `excerpt`)
so a person can review the supporting text, and it is stored with the applied
evidence. Review surfaces show the excerpt in Pi `/mnemora:review` and the
`/mnemora:apply` confirmation, and in the CLI `mnemora proposals list` and
`mnemora proposals show` output. Displayed proposal text, including excerpts,
passes the surface sanitization (CRLF normalization, lone-CR neutralization,
terminal escape removal and credential redaction). It is never included in
`GET /v1/memory/search`,
`GET /v1/memory/{id}` or context packages, and never written to audit or
lineage event payloads. Evidence counts used by the Advisor (for example the
two-origin requirement for HIGH confidence) count distinct session origins,
not repeated references or source rows from the same session.

## Curator-only writes

Curator is the only writer of memory content and state (spec 7.3). In code:

- `mnemora.memory.authorization.MemoryWriteCapability` is an opaque capability.
  Only `CuratorService` imports `issue_memory_write_capability`; constructing the
  capability directly fails with `MemoryWriteNotAuthorized`.
- `SqliteMemoryUnitOfWork.transaction(capability)` and every SQLite memory write
  repository (items, versions, sources, evidence, events, idempotency, operation
  idempotency, approvals, search index and embedding cleanup) check the
  capability before writing. Missing or forged capabilities raise
  `MemoryWriteNotAuthorized` with a generic message and persist nothing.
- Read paths (retrieval, advisor, capture and context engine) do not require a
  write capability; they continue to use read-only ports and repositories.
- An architecture test (`backend/tests/test_memory_write_architecture.py`)
  forbids other bounded contexts from importing the memory write ports and
  repositories directly.

## Human credential for memory decisions

Deciding about memories is reserved to a person through a second local credential
that the Pi adapter does not hold. `mnemora setup pi` creates
`<data dir>/human-token` next to `api-token` with permission `0600` in the `0700`
data directory, never prints it and keeps an existing file unchanged. Settings
load it the same way as the API token: `MNEMORA_HUMAN_TOKEN` overrides the file,
a set but blank value is a configuration error with the same rule and wording as
`MNEMORA_API_TOKEN`, whitespace or control characters and tokens shorter than 16
characters are rejected, and comparison uses constant-time `hmac.compare_digest`.

When a human credential is configured, requests to these routes must carry the
credential in the `X-Mnemora-Human` header in addition to the normal bearer
token:

- `POST /v1/memory/proposals/{id}/apply`, `POST /v1/memory/proposals/{id}/reject` and
  `POST /v1/memory/proposals/{id}/undo`
- `PUT /v1/memory/proposals/config`
- `POST /v1/memory/{memory_id}/promote`
- `POST /v1/memory/{memory_id}/mark-uncertain`
- `POST /v1/memory/{memory_id}/deprecate`
- `POST /v1/memory/{memory_id}/approvals`
- `DELETE /v1/memory/{memory_id}`
- `DELETE /v1/memory/origin/{session_id}`

All other routes keep the normal API authorization. A missing header or a wrong
value returns `403` with `{"detail": "human action requires the human credential"}`
and changes nothing; the API bearer token alone never suffices on those routes
once a human credential is configured. Installations without a human credential
keep the previous behavior (the API bearer token suffices) and `GET /ready`
reports `human_credential: "not configured"` so the gap is visible. The web
console server client reads the same `human-token` file (or
`MNEMORA_HUMAN_TOKEN`) and sends `X-Mnemora-Human`; the Pi adapter neither reads
that file nor sends that header.

## Controlled maintenance API

Non-destructive Curator maintenance operations are exposed under `/v1/memory`:

| Route                                        | Effect                                           | Audit action            |
| -------------------------------------------- | ------------------------------------------------ | ----------------------- |
| `POST /v1/memory/{memory_id}/promote`        | `CANDIDATE`/`UNCERTAIN` -> `ACTIVE`              | `memory.promote`        |
| `POST /v1/memory/{memory_id}/mark-uncertain` | `CANDIDATE`/`ACTIVE` -> `UNCERTAIN`              | `memory.mark_uncertain` |
| `POST /v1/memory/{memory_id}/deprecate`      | `CANDIDATE`/`ACTIVE`/`UNCERTAIN` -> `DEPRECATED` | `memory.deprecate`      |

Rules:

- Bearer authentication and server-authoritative tenant matching are identical
  to `POST /v1/memory/ingest`; `project_id` is a required query parameter, and
  the optional `tenant_id` query must match the server tenant. When a human
  credential is configured, these routes also require `X-Mnemora-Human` as
  described under Human credential.
- Request body: `actor` (1-128 chars), `reason` (1-1000 chars), required
  `idempotency_key` (non-blank, trimmed), and optional `evidence_ref` (1-256
  chars). Surrounding whitespace is trimmed before length validation and
  storage; empty or whitespace-only values are rejected with `422`, including
  `evidence_ref` and `idempotency_key`. Blank `evidence_ref` is rejected rather
  than treated as absent. Unknown fields are rejected.
- Unknown ids and ids outside the requested tenant/project return `404` with
  `{"detail": "memory not found"}`. Foreign tenant queries return `403`.
- Transitions not allowed by `memory/transitions.py` return `409` and write
  nothing.
- A successful transition is stored with its result under
  `(tenant_id, project_id, idempotency_key)` in `memory_operation_idempotency`
  in the same transaction as the state change, lineage event and audit row.
  Retrying the same route, memory and key (for example after a lost `200`)
  returns the original `200` response and writes no new rows instead of
  returning `409`. Reusing the same key for a different operation, memory or
  delete approval returns `409` with
  `{"detail": "idempotency key already used for a different request"}` and
  writes nothing.
- Every successful maintenance transition with a reason (all three routes
  require one) writes an append-only row in `audit_events` in the same
  transaction as the state change and `memory_events` entry. Audit rows store
  identifiers and metadata only: actor, action,
  subject type/id, `memory_id`, `from_state`, `to_state`, `reason` and
  `evidence_ref`. Memory content is never written to audit rows. If the audit
  write fails, the state transition and lineage event roll back together.

## Consent-gated destructive deletion

Destructive deletion is a two-step Curator flow and is exposed under `/v1/memory`:

| Route                                   | Effect                                          | Audit action             |
| --------------------------------------- | ----------------------------------------------- | ------------------------ |
| `POST /v1/memory/{memory_id}/approvals` | Records consent approval (`201`)                | `memory.delete_approved` |
| `DELETE /v1/memory/{memory_id}`         | `DELETED` tombstone plus physical purge (`200`) | `memory.delete`          |

Approval rules:

- Request body: `actor` (1-128 chars) and `reason` (1-1000 chars), with the same
  trimming, blank rejection, unknown-field rejection, bearer auth,
  human-credential requirement and server-authoritative tenant rule as
  maintenance. `project_id` is required.
- Returns `201` with `{"approval_id", "audit_event_id", "memory_id",
"tenant_id", "project_id", "operation": "DELETE", "actor", "reason",
"approved_at"}`.
- The approval row is written to append-only `memory_approvals` and linked to
  its immutable `audit_events` row (`audit_event_id`). It records who (`actor`),
  what (`memory_id` + `operation`), when (`approved_at`) and `reason`.
- Missing, out-of-scope or already-`DELETED` memories return `404` or `409` as
  applicable and write nothing.

Delete rules:

- Request body: `approval_id` and `idempotency_key` (both non-blank, trimmed,
  unknown fields rejected). `project_id` is required query scope.
- The approval must exist and belong to the same tenant, project, memory id and
  `DELETE` operation. A missing, unknown or mismatched approval returns `403`
  `{"detail": "delete consent required"}` and changes nothing. Blank or missing
  fields return `422` and change nothing.
- On success the state becomes terminal `DELETED` and, in the **same SQLite
  transaction**, the memory's content, versions, sources, evidence rows
  (including excerpts), embedding vectors, unshared embedding cache entries and
  FTS row are physically deleted. proposals that reference the memory are
  invalidated with empty operations and a neutral summary, other proposals and
  stored Advisor verdicts that quote the deleted content or excerpts are
  redacted, Advisor evidence rows that point at the memory are removed, and
  supersede idempotency rows that reference it are deleted.
  The response is `200` with `{"memory_id", "tenant_id", "project_id",
"state": "DELETED", "approval_id"}`.
- Retrying the same delete with the same `approval_id` and `idempotency_key`
  returns the original `200` response and writes nothing (it does not return
  `409`). A new key against an already-`DELETED` memory returns `409`.
- The deletion writes one `memory_events` row (`MEMORY_DELETED`) and one
  `audit_events` row with the actor, memory id, approval id, previous state,
  `to_state: "DELETED"`, approval reason and purge counts per store. Neither
  row contains the purged content.
- The `memory.delete` audit row and the `MEMORY_DELETED` lineage event record
  the approval's `actor` as the actor. The shared credentials identify the API
  client and the human action gate, not individual users, so the approver is
  also the recorded executor; there is no separate executor identifier today.
- A later ingest of the same content creates a new memory id, version 1 and
  fresh lineage; the old `DELETED` tombstone stays terminal.

See [`retention.md`](retention.md) for the exact list of purged stores,
retained metadata, audit evidence, backups and retention windows.

## Delete by origin (S6)

`DELETE /v1/memory/origin/{session_id}?project_id=` removes everything a session
contributed to one project. It is a human action: the route requires
`X-Mnemora-Human` when a human credential is configured, like the other
destructive memory routes. The request body is `actor` (1-128 chars), `reason`
(1-1000 chars) and `idempotency_key`; all are trimmed, reject blank or
credential-like text with `422`, and reject unknown fields.

The CLI exposes it as
`mnemora memory delete-origin SESSION --project P --reason TEXT [--yes]`
(sends `X-Mnemora-Human` when configured and asks for the session id to be
typed unless `--yes` is passed). The Pi adapter exposes it as the human command
`/mnemora:delete-origin <session-id> <reason...>`, which requires an interactive
confirmation and never registers an agent tool; like the other Pi decision
commands it neither reads nor sends the human credential. The Pi
`/mnemora:delete-origin` reason is limited to 200 characters, must not contain
credential-like text, and is confirmed verbatim.

Behavior, scoped to the effective tenant and required `project_id`:

- A memory with evidence or a source from another session is kept; only the
  targeted session's evidence rows and source rows are deleted.
- A memory whose only origin is the targeted session is physically deleted with
  the same tombstones and purge as `DELETE /v1/memory/{memory_id}` (versions,
  sources, evidence excerpts, FTS, vectors, unreferenced embedding cache).
  A later ingest can recreate the content as a new memory.
- Text removed for the origin (excerpts of dropped evidence and the content of
  physically deleted memories) is removed from proposals (`operations` JSON and
  `summary`); proposals referencing a deleted memory or drafted with the
  session's `session_id` are invalidated, and proposals that merely quote the
  removed text have it replaced with `[REDACTED]`. Stored Advisor verdicts that
  quote the removed text are redacted and their `output_hash` recomputed;
  Advisor evidence rows pointing at deleted memories are removed. Supersede
  idempotency rows that reference deleted memories are deleted.
- `memory_events` records `MEMORY_DELETED` for each physically deleted memory
  and `MEMORY_ORIGIN_EVIDENCE_REMOVED` for kept memories whose origin evidence
  was dropped. One append-only `audit_events` row with action
  `memory.delete_by_origin` records the session, reason, deleted and kept memory
  ids and purge counts; no removed text is stored in audit payloads.
- The response `200` reports `session_id`, `tenant_id`, `project_id`,
  `deleted_memory_ids`, `kept_memory_ids`, `removed_evidence`,
  `removed_sources`, `updated_proposals`, `updated_verdicts`,
  `removed_verdict_evidence`, `removed_supersede_rows` and `audit_event_id`.
- Results are idempotent per `(tenant_id, project_id, idempotency_key)` in
  `memory_origin_delete_idempotency` (migration
  `0018_memory_origin_delete.sql` also indexes session and evidence-source
  lookup). Replaying the same request returns the stored response and writes
  nothing new; reusing the key for another session, actor or reason returns
  `409` and changes nothing. Unknown sessions return `200` with empty id lists
  and zero counts, still audited once.

## Maintenance transitions and `DELETED`

No maintenance route can reach `DELETED`; deletion is only reachable through the
consent-gated `DELETE` route above (or the internal Curator callers, which also
record an approval row before purging). Maintenance routes on a `DELETED`
tombstone return `409` and never revive it.

## Kinds, validity and supersession (S3, S4, S12)

Migration `0014_memory_lifecycle.sql` extends `memory_items` with:

- `kind`, one of `fact`, `decision`, `constraint`, `convention`, `gotcha`,
  `dead_end` or `preference`, defaulting to `fact` (existing rows become `fact`).
- `topic_key`, an optional topic shared by the memories of one fact or decision.
- `valid_from` and `valid_to`, optional UTC validity bounds stored as fixed-width
  text (`YYYY-MM-DDTHH:MM:SS.ffffff+00:00`) and compared as text. A CHECK
  constraint rejects `valid_to <= valid_from` when both are present.
- `superseded_by`, a nullable foreign key to the replacement `memory_items` row.

The partial unique deduplication index `idx_memory_items_unique_current` covers
`(tenant_id, project_id, memory_type, content_hash)` where `state <> 'DELETED'
AND valid_to IS NULL`, so returning to an earlier fact after it was closed creates
a new memory row. The partial unique index `idx_memory_items_current_decision`
covers `(tenant_id, project_id, topic_key)` where `kind = 'decision' AND state =
'ACTIVE' AND valid_to IS NULL AND topic_key IS NOT NULL`, so at most one current
active decision exists per topic. `find_by_content_hash` ignores memories with
`valid_to` set.

Ingestion accepts optional `kind`, `topic_key`, `valid_from` and `applies_to`.
`topic_key` and every `applies_to` term pass through the secret filter before
storage. Migration `0016_memory_applies_to.sql` adds the nullable `applies_to`
column with a CHECK that requires valid JSON array text. A constraint may carry
at most 8 terms of at most 64 characters each; terms are trimmed, de-duplicated in
order and stored as a JSON string array. Keywords such as `must`, `never`,
`always`, `debe` and `nunca` never change the stored kind: they only produce an
optional `suggested_kind` field on ingest responses and history entries.

### Supersede operation

`POST /v1/memory/{memory_id}/supersede` and `CuratorService.supersede(previous,
new, since, reason, actor, idempotency_key)` replace one current memory in a single
transaction:

1. Close the previous memory: `valid_to = since`; its state stays `ACTIVE`.
2. Create the new memory as `ACTIVE` with `valid_from = since` and its version,
   source, evidence, lineage event and lexical index row.
3. Link the previous row with `superseded_by = new_memory_id`.

The same transaction writes a `MEMORY_SUPERSEDED` lineage event on the previous
memory, a `MEMORY_CREATED` event on the new memory, an append-only audit row with
action `memory.supersede` and the allowed supersede idempotency record. Replaying
the same `(tenant_id, project_id, idempotency_key)` returns the stored result and
writes nothing; reusing the key with a different previous memory, content hash,
`since`, kind, topic key, `applies_to` or reason returns `409` and writes nothing.
The supersede request also accepts `applies_to`, which is stored on the new
memory.

The operation rejects a previous memory that is not `ACTIVE` and current (for
example `CANDIDATE`, `DEPRECATED`, `DELETED` or already closed) with `409`, and
rejects a `since` that is not strictly after the previous `valid_from` with `422`.
`since` is the only validity boundary: a request `valid_from` that differs from `since` after UTC normalization is rejected with `422`, while an equal value is accepted and ignored.
A rejected call rolls back so nothing changes. Replacing a fact (`valid_to` set,
still `ACTIVE`), deprecating a memory (`DEPRECATED`, never correct) and deleting a
memory (`DELETED`, requires consent) remain distinct outcomes. Physical deletion
in the delete flow clears any `superseded_by` link that points at the deleted
memory and removes `memory_supersede_idempotency` rows that reference the deleted
memory as either side of the supersede, without breaking foreign keys.

### Retrieval, history and `as_of`

Without `as_of`, `GET /v1/memory/search` and context builds use the current UTC
time as the reference: a memory is visible only when
`(valid_from IS NULL OR valid_from <= now) AND (valid_to IS NULL OR valid_to >
now)`, with validity bounds stored and compared as fixed-width UTC text. A
memory whose `valid_from` is in the future is therefore excluded from default
search and from the lexical and semantic context channels until that instant.
Default search keeps its state filter (default `ACTIVE`).
`GET /v1/memory/search?as_of=...` returns memories that were true at that UTC
date with the condition `state = 'ACTIVE' AND (valid_from IS NULL OR valid_from
<= :t) AND (valid_to IS NULL OR valid_to > :t)`, compared as fixed-width UTC
text. `GET /v1/memory/history?topic_key=` returns the topic chain ordered by
validity start with each memory's content, kind, state, `valid_from`, `valid_to`,
`superseded_by`, `applies_to` and the keyword-only `suggested_kind`, including
memories whose validity starts in the future.

### Global scope

`PERSONAL_GLOBAL_KNOWLEDGE` and `USER_MEMORY` memories are stored with
`project_id = "*"`. Search, context builds and Advisor evidence for a project
include rows with `project_id IN (<project>, '*')` only when they are `ACTIVE`
and currently valid; other projects are never included. Every search result
carries `scope` (`project` or `global`), and context items carry the same field
and show it in their text.

## Lexical search (S11)

`GET /v1/memory/search` and the context engine lexical channel turn arbitrary
user text into a safe FTS5 query over `memory_fts`:

- Only alphanumeric tokens survive and each token is wrapped in double quotes,
  so punctuation, quotes, operators and NUL bytes never raise FTS5 syntax
  errors.
- Memory search joins the quoted tokens with `OR` and ranks rows by BM25 over
  any matching token. Symbol and code search keep the AND form.
- Spanish and English stop words are removed before building the memory query
  (`backend/src/mnemora/retrieval/stopwords.py`). When every token of the query
  is a stop word, the original tokens are kept so the expression is not empty.
- A long question is tokenized in full before the 256-character query bound is
  applied; stop words are removed and the most informative tokens (longer first,
  then rarer within the question) are kept in priority order.
- Ranking orders by BM25 first, then by coverage (number of query terms present
  plus one point when the exact query phrase appears), then by the stable memory
  id. Ties never use a random choice.
- When a memory query with non-stop-word tokens matches no row, the context
  engine lexical channel falls back to the currently valid memories in the
  requested filter scope ordered by creation time and memory id so context is
  not empty; `GET /v1/memory/search` still returns an empty result list when no
  term matches.

## CLI commands (S5)

The `mnemora` CLI exposes the memory lifecycle, proposal review and code project
management over HTTP using only the standard library. The backend URL defaults to
`http://127.0.0.1:8000` and can be set with `--url` or `MNEMORA_URL`; `--url` is
accepted only by `memory`, `proposals`, `reflect` and `code`. Non-loopback URLs are refused
unless `MNEMORA_ALLOW_REMOTE=1` is set with an HTTPS URL and an API token. The CLI
ignores proxy environment variables and refuses redirects, so credentials never
leave the validated backend URL.

| Command                                                                                     | HTTP request                                                                             |
| ------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------- |
| `mnemora memory list [--project P] [--state S] [--limit N]`                                 | `GET /v1/console/memories?project_id=&state=&limit=`                                     |
| `mnemora memory show ID --project P`                                                        | `GET /v1/memory/{id}?project_id=`                                                        |
| `mnemora memory search QUERY --project P [--as-of DATE] [--state S]`                        | `GET /v1/memory/search?q=&project_id=&as_of=&states=`                                    |
| `mnemora memory history TOPIC --project P`                                                  | `GET /v1/memory/history?topic_key=&project_id=`                                          |
| `mnemora memory promote\|deprecate\|mark-uncertain ID --project P --reason TEXT`            | `POST /v1/memory/{id}/{action}?project_id=`                                              |
| `mnemora memory delete ID --project P --reason TEXT [--yes]`                                | `POST /v1/memory/{id}/approvals?project_id=` then `DELETE /v1/memory/{id}?project_id=`   |
| `mnemora memory delete-origin SESSION --project P --reason TEXT [--yes]`                    | `DELETE /v1/memory/origin/{session_id}?project_id=`                                      |
| `mnemora proposals list [--project P] [--status S]`                                         | `GET /v1/memory/proposals?project_id=&status=`                                           |
| `mnemora proposals show ID`                                                                 | `GET /v1/memory/proposals/{id}`                                                          |
| `mnemora proposals apply ID`                                                                | `GET /v1/memory/proposals/{id}` then `POST /v1/memory/proposals/{id}/apply?project_id=`  |
| `mnemora proposals reject ID [--reason TEXT]`                                               | `GET /v1/memory/proposals/{id}` then `POST /v1/memory/proposals/{id}/reject?project_id=` |
| `mnemora proposals digest [--project P] [--limit N]`                                        | `GET /v1/memory/proposals/digest?project_id=&limit=`                                     |
| `mnemora proposals undo ID --reason TEXT [--yes]`                                           | `GET /v1/memory/proposals/{id}` then `POST /v1/memory/proposals/{id}/undo?project_id=`   |
| `mnemora proposals tier2-config show [--project P]`                                         | `GET /v1/memory/proposals/config?project_id=`                                            |
| `mnemora proposals tier2-config set --enabled\|--disabled [--window-seconds N] [--yes]`     | `PUT /v1/memory/proposals/config?project_id=`                                            |
| `mnemora reflect --project P`                                                               | `POST /v1/memory/proposals/reflect`                                                      |
| `mnemora code register ROOT --project P [--language LANG ...] [--extra-ignore PATTERN ...]` | `PUT /v1/projects/{project}/code`                                                        |
| `mnemora code index --project P`                                                            | `POST /v1/projects/{project}/code/index`                                                 |
| `mnemora code sync --project P`                                                             | `POST /v1/projects/{project}/code/sync`                                                  |
| `mnemora code status --project P`                                                           | `GET /v1/projects/{project}/code/status`                                                 |

`memory list` reuses the existing read-only, project-scoped, paginated
`GET /v1/console/memories` route. `proposals apply`, `reject` and `undo` first read
the proposal to obtain its `project_id` before calling the decision route; `apply`
also prints the short operations digest and a one-line summary (see
[Approval digest](memory-lifecycle.md#approval-digest-s6)) and sends that digest in
the `operations_digest` field so a proposal that changed in between is refused with
`409`. The `code` commands reuse the existing `/v1/projects/{project_id}/code` routes:
`register` sends the authorized root plus optional `languages` and `extra_ignores`
when those flags are given, `index` and `sync` start the synchronous runs, and
`status` shows freshness and the last run. Code commands send only the API
credential, never the human credential.

`proposals list` and `proposals show` display the server-assigned `tier` and the
proposal status, including the Tier 2 automation statuses `AUTO_APPLIED`,
`VETOED` and `REVERTED`, and show evidence trust when the response carries it.
`proposals digest` renders the bounded Tier 2 digest with each proposal's
`tier=2` marker, `evidence_trust`, applied-at and window-end times,
`undo_available` and sanitized operation details. `proposals undo` asks for the
proposal id to be typed unless `--yes` is passed and sends the human credential,
like `apply` and `reject`. `proposals tier2-config show` is read-only and sends
only the API credential. `proposals tier2-config set` requires exactly one of
`--enabled` or `--disabled`, asks for the project id to be typed unless `--yes`
is passed, preserves the saved veto window when `--window-seconds` is omitted by
reading `GET /v1/memory/proposals/config` first (using the server-reported
default of 86400 when no config exists), shows the effective window in the
confirmation prompt, and sends the human credential; its PUT body carries
`enabled`, `veto_window_seconds` and the CLI actor. `reflect` sends only the
project id and the API credential, never the human credential: reflection drafts
proposals and never applies them.

`--project` falls back to `MNEMORA_PROJECT_ID`; when both are unset the command
exits with an error asking for `--project` and does not derive an id from the
working directory. Output is compact human text by default; `--json` prints the
backend JSON response. Terminal escape sequences from server data are stripped
from all CLI output and control characters other than line breaks and tabs are
neutralized. Exit codes are `0` on success, `1` for usage or HTTP errors (the
server's `detail` is shown without credentials) and `2` for connection failures
with a message pointing to `mnemora doctor`.

Credentials follow the backend settings: the API credential comes from
`MNEMORA_API_TOKEN` or `<data dir>/api-token` and is sent as
`Authorization: Bearer`; the human credential comes from `MNEMORA_HUMAN_TOKEN` or
`<data dir>/human-token` and is sent as `X-Mnemora-Human` only for the reserved
human actions (`apply`, `reject`, `undo`, `tier2-config set`, `promote`,
`deprecate`, `mark-uncertain`, `delete`, including its approval step, and
`delete-origin`). Credential values
are never printed. `mnemora memory delete` asks for the memory id to be typed
unless `--yes` is passed, then records the approval and performs the delete in
sequence. `mnemora memory delete-origin` asks for the session id to be typed
unless `--yes` is passed, then sends the delete-by-origin request.

## Source trust and proposal inverses (S16)

Migration `0019_memory_trust.sql` adds a server-assigned `source_trust`
(`USER`, `AGENT` or `UNTRUSTED`) to `memory_items` and `memory_evidence`. The
column is constrained by a CHECK and defaults to `UNTRUSTED` so memories and
evidence stored before the migration can never be treated as trusted. The value
is readable on the memory item and evidence read models and is never accepted
from a request payload: client-supplied trust fields are ignored or rejected,
and the server derives trust from the ingestion channel. Human, CLI and console
writes map to `USER`; agent tool and agent adapter writes map to `AGENT`; tool
output, web and unknown or invalid channels map to `UNTRUSTED`. The HTTP ingest
and supersede routes are server-side agent-adapter channels, so a caller cannot
raise its trust by spoofing a request field.

`memory_proposals` gains a `tier` column (`2` or `3`, default `3` so existing
and unclassified drafts stay human-only) and the `AUTO_APPLIED`, `VETOED` and
`REVERTED` statuses. `memory_proposal_inverses` stores one append-only
before-snapshot per proposal operation, scoped by tenant and project with
foreign keys to the proposal and optional memory. Inserts verify the tenant and
project scope, updates are rejected, and deletes are allowed only as cleanup
for a proposal invalidated by memory deletion; deleting a memory or an origin
invalidates its proposals and clears their inverse rows, and any inverse
snapshot quoting removed text is invalidated rather than retained. The schema
alone enables no behavior; tiering, automatic apply and undo through the stored
inverse are described next.

## Proposal tiering and Tier 2 auto-apply (S16)

The server classifies every proposal with a pure, deterministic function
(`mnemora.proposals.tiering.classify_proposal_tier`) that never calls a language
model. It reads the proposal operations plus the server-assigned source trust
and session origin of all evidence attached to the referenced memories. A
proposal is Tier 2 only when every operation is `reinforce` (a
confidence-neutral, state-preserving change), every referenced memory item and
every evidence row is `USER` or `AGENT`, and each reinforced memory has evidence.
The pure classifier also models a hypothetical multi-origin rule for a
`decision` or `preference`, but the service fails closed in this unit: a
proposal that references a `decision` or `preference` memory is always Tier 3
because independent origin attestation is future work. Everything else is Tier
3, including any `UNTRUSTED` or legacy row (the migration backfills
`UNTRUSTED`), supersede, deprecate, delete, merge, promote or create, missing
evidence, unknown operation kinds and classifier errors. The tier is computed
by the server when the proposal is created and persisted; clients cannot declare
it. A classifier exception falls back to Tier 3 and logs a warning event
(`proposal.tier_classification_failed`) carrying only the error type, never
memory content or excerpts.

Automatic apply sits behind a per-project configuration persisted in
`memory_tier2_project_config` (migration 0020), keyed by `(tenant_id,
project_id)` and tenant/project scoped. Each row stores the `enabled` switch
(0 or 1), the veto-window length in seconds (CHECK between 60 and 2592000, i.e.
1 minute to 30 days), `updated_at` and `updated_by`. A missing row means
auto-apply is disabled with the documented default veto window of 24 hours.
`CuratorService` reads the persisted config for the proposal's tenant and
project on every auto-apply, digest and undo decision, falling back to disabled
with the default window; an injected `Tier2AutoApplyConfig` remains available as
an explicit override for tests. The process-wide `Tier2AutoApplyConfig` object is
no longer the only switch. Before applying, the service re-runs the classifier on the current
evidence; if the proposal no longer classifies as Tier 2 it stays `PENDING` and
nothing is applied. When a project is enabled and a newly created proposal
classifies as Tier 2, the service applies it in one Curator transaction through
the existing apply path with the system actor `system:tier2`, a deterministic
idempotency key derived from the tenant, project and proposal id, proposal
status `AUTO_APPLIED`, an audit event `memory.proposal_auto_applied` attributed
to that actor, and one before-snapshot row per operation in
`memory_proposal_inverses` written before any memory change. A failed auto-apply
rolls the transaction back and leaves the proposal `PENDING` for a human, with
no inverse rows, decision row or partial memory change. Replaying the same tier
decision returns the stored result and writes nothing new. Tier 3 behavior is
unchanged and stays human-only through the credential-gated apply and reject
routes; the auto-apply path is an internal service call with server-authoritative
tenant and project scope, not an HTTP route or agent tool.

### Tier 2 project configuration (S16)

`GET /v1/memory/proposals/config?project_id=<id>` returns the tenant/project
config with the server tenant and normal bearer authentication; when no row
exists it returns the effective default (`enabled: false`, the default
`veto_window_seconds` of 86400 and null `updated_at`/`updated_by`).
`PUT /v1/memory/proposals/config?project_id=<id>` accepts `enabled`,
`veto_window_seconds` and a human `actor`, validates the window bounds with
`422` on out-of-range or invalid input, and requires `X-Mnemora-Human` when a
human credential is configured exactly like apply and reject; an agent token
alone cannot enable auto-apply and returns `403` without changing anything. A
change upserts the row and appends a `memory.tier2_config_updated` audit event
attributed to the human actor with the new and previous values. Repeating a PUT
with identical values is idempotent: it returns the stored config and writes no
new audit event or timestamp.

Evidence created by a proposal operation inherits server-assigned trust; it is
never taken from the proposal payload. A `reinforce` operation sets the new
evidence row's trust to the minimum trust of the evidence rows already attached
to the reinforced memory (`USER` > `AGENT` > `UNTRUSTED`; a mixed set yields the
least trusted value), and a `supersede` proposal operation applies the same
minimum from the previous memory to the replacement memory and its evidence. A
`create` operation has no cited source evidence and stays `UNTRUSTED`, and any
operation on a memory with no cited evidence creates `UNTRUSTED` evidence. This
keeps later proposals over an already-trusted memory eligible for Tier 2 while
never raising trust above the cited evidence.

### Undo inside the veto window (S16)

`CuratorService.undo_tier2_proposal` reverts an `AUTO_APPLIED` proposal as a
human actor while the veto window is open. The window starts at the auto-apply
time stored on the proposal (`decided_at`) and is measured on the server with an
injectable clock. Undo is all-or-nothing in one Curator transaction, restores the
memory item and evidence to the stored `memory_proposal_inverses` before-snapshot,
sets the proposal status to `REVERTED`, records a `memory.proposal_reverted` audit
event naming the human actor, and replays idempotently per the supplied
idempotency key (when none is supplied directly to the service it uses the
deterministic key `tier2-undo:<tenant>:<project>:<proposal>`). The inverse
before-snapshot also records the source trust of every evidence row present at
auto-apply time; undo refuses as stale when the target memory changed after
auto-apply (reusing the apply staleness check), when an evidence row's trust
changed after auto-apply, or when the evidence added by the proposal no longer
matches its expected inherited trust. It also refuses with a domain error and
writes nothing when the window has expired, the proposal is not `AUTO_APPLIED`,
the inverse rows are missing or invalid, or the actor is blank or the
`system:tier2` system actor. The inverse ledger itself remains append-only and
is never deleted by undo.

Undo does not overwrite the auto-apply `decided_at` or `decided_by` on the
proposal row: those keep the original system actor and time (the veto-window
anchor and auto-apply audit identity). The human undo actor and time are stored
on the idempotent decision row (action `reject`) and on the
`memory.proposal_reverted` audit event, whose payload also carries the original
`applied_at` and `applied_by`. There is no separate reverted-at/reverted-by
column on `memory_proposals` (no migration is added for this); the decision and
audit rows are the authoritative record of the undo.

### Tier 2 review digest (S16)

`CuratorService.list_tier2_digest(tenant_id=..., project_id=..., limit=...)` is a
read-only, tenant/project-scoped query over `AUTO_APPLIED` proposals whose
veto-window end is either still in the future or within a bounded recent-past
lookback of seven days (`TIER2_DIGEST_RECENT_PAST`). It writes nothing and audits
nothing. Each entry carries the proposal id, summary, operations, the distinct
server-assigned evidence trust values of the referenced memories' evidence,
applied-at, window-end and `undo_available` (`now < window_end`). Entries are
ordered newest applied first with the proposal id ascending as tie-break. Page
size defaults to 20 entries (`DEFAULT_TIER2_DIGEST_LIMIT`) and is capped at 100
(`MAX_TIER2_DIGEST_LIMIT`); out-of-range limits raise a proposal validation
error and write nothing. All free text (summary and operation free-text fields)
passes the shared credential redaction before being returned; structural fields
such as ids, operation names and timestamps are preserved. Redaction does not
re-validate the redacted operations, so a value that grows past a field limit
when a secret span is replaced cannot fail the digest.

HTTP surface: `GET /v1/memory/proposals/digest?project_id=<id>&limit=<n>` returns
the same tenant/project-scoped read-only digest with the server tenant. `limit`
defaults to 20 and is bounded to 1..100; out-of-range values return `422`
without writes. The response exposes each entry's `evidence_trust` read-only and
never accepts a client-supplied trust or tier. Auto-apply itself remains
unreachable from every HTTP route.

### Tier 2 review surfaces in Pi and the CLI (S16)

The Pi adapter exposes three human-only commands and registers none of them as an
agent tool: `/mnemora:digest` lists the auto-applied Tier 2 digest with sanitized
summary, operations, evidence trust and `undo available` or `window closed`;
`/mnemora:undo <proposal-id> <reason...>` requires interactive confirmation and
sends the undo with the `human` actor; `/mnemora:tier2 show|enable|disable
[window-seconds]` shows the project configuration or changes it after interactive
confirmation, preserving the saved veto window when the window argument is
omitted by reading `GET /v1/memory/proposals/config` first (using the
server-reported default of 86400 when no config exists) and showing the
effective window in the confirmation prompt. The undo
reason is limited to 200 characters, refuses credential-like text and is
confirmed verbatim, matching `/mnemora:delete-origin`. Like the other Pi decision
commands these commands never read the human-token file or send
`X-Mnemora-Human`; the API bearer token alone authenticates them, and a backend
with a configured human credential therefore answers `403` without changing
anything. `/mnemora:review` displays each proposal's status (including
`AUTO_APPLIED`, `VETOED` and `REVERTED`) and tier. The pending proposal counter
continues to count only `PENDING` proposals.

## Reviewable proposals (S5)

`memory_proposals` stores grouped memory changes awaiting a decision. A proposal
keeps `origin` (`agent`, `reflect`, `rationale` or `human`), `status`
(`PENDING`, `APPLIED`, `REJECTED`, `STALE`, plus the Tier 2 automation statuses
`AUTO_APPLIED`, `VETOED` and `REVERTED`), `tier` (`2` or `3`), a short
`summary`, a JSON array of `operations` (1 to 20) and the `base_versions` map
`memory_id -> version_id` that it read when drafted. It also keeps the internal
`base_states` snapshot used to detect state or validity changes before applying.
Offsets and metadata only are audited; operation text is never copied to audit
rows. Proposal responses expose the server-assigned `tier` read-only; clients
cannot declare a tier or a source trust.

Operations: `create` (a new `CANDIDATE` memory), `supersede` (close a current
memory at `since` and create its `ACTIVE` replacement with a `valid_from`,
`superseded_by` link and audit), `reinforce` (add an evidence reference, optional excerpt and a
lineage event without changing state), `merge` (copy source evidence to the
target and deprecate the sources), `deprecate` (move a memory to `DEPRECATED`)
and `promote` (move a `CANDIDATE`/`UNCERTAIN` memory to `ACTIVE`). Every
free-text field (`summary`, `content`, `topic_key`, `reason`, references,
`excerpt` and actor fields) passes the shared secret filter and rejects credential-like text
with `422` before storage; nothing is written on rejection.

Routes:

| Route                                   | Effect                                                                                             |
| --------------------------------------- | -------------------------------------------------------------------------------------------------- |
| `POST /v1/memory/proposals`             | Draft a proposal (`201`)                                                                           |
| `GET /v1/memory/proposals`              | List proposals with optional `project_id` and `status` filters                                     |
| `GET /v1/memory/proposals/digest`       | Read the bounded Tier 2 auto-apply digest for one `project_id`                                     |
| `GET /v1/memory/proposals/config`       | Read one project's Tier 2 auto-apply config (defaults to disabled)                                 |
| `PUT /v1/memory/proposals/config`       | Set the project switch and veto window (human credential required when configured)                 |
| `GET /v1/memory/proposals/{id}`         | Read one proposal                                                                                  |
| `POST /v1/memory/proposals/{id}/apply`  | Apply every operation in one transaction (human credential required when configured)               |
| `POST /v1/memory/proposals/{id}/reject` | Reject with an optional reason (human credential required when configured)                         |
| `POST /v1/memory/proposals/{id}/undo`   | Undo an `AUTO_APPLIED` proposal inside its veto window (human credential required when configured) |

All routes use the same bearer-token authentication and server-side tenant
authority as the other memory routes. Applying, rejecting, undoing and updating
the Tier 2 config additionally require `X-Mnemora-Human` when a human credential is configured;
without it or with a wrong value they return `403` `{"detail": "human action
requires the human credential"}` and change nothing. When no human token is
configured those routes accept the API token alone, matching the existing apply
and reject behavior. The undo body carries a human `actor`, a required `reason`
and an `idempotency_key`; the reason and actor are recorded on the decision row
and the `memory.proposal_reverted` audit event, and the undo maps an unknown
proposal or memory to `404`, an expired window, wrong status, stale target,
invalid transition, constraint failure, idempotency conflict or invalid
inverse snapshot to `409`, a memory validation error to `422` and a
missing/wrong credential to `403`, never a `500`. Drafting verifies that every referenced
memory exists in the tenant/project scope and that the supplied version is the
current one; missing references return `404` and no proposal is stored.

Applying re-reads every referenced memory first. If its current version,
state, validity closing (`valid_to`) or `superseded_by` link differs from the
drafted snapshot, nothing is applied: the proposal becomes `STALE`, an audit
row with action `memory.proposal_stale` is written, and the response returns
`409` naming the memory whose base changed. When two proposals touch the same
memory, the first apply wins and the second turns `STALE`. Otherwise all
operations run inside one Curator transaction: a failing operation rolls back
every memory change, decision row and audit row, and the proposal stays
`PENDING`. New versions created by apply are indexed for embeddings on a
best-effort basis like ingest.

Apply and reject are idempotent per `(tenant_id, project_id, idempotency_key)`.
Replaying the same key returns the original `200` response and writes nothing
new. A decided proposal cannot be decided again with another outcome or a new
key (`409`). Reject never changes memory state and records `decided_by`,
`decided_at`, the optional reason and an audit row with action
`memory.proposal_rejected`.

Audit actions for the proposal itself are `memory.proposal_created`,
`memory.proposal_applied`, `memory.proposal_rejected` and
`memory.proposal_stale`; each row uses `subject_type = 'memory_proposal'` and a
payload with the proposal id, operation names and (for reject) the reason.

Physical delete of a memory also invalidates every proposal that references it:
the proposal becomes `REJECTED`, its operations and base maps are cleared, its
summary is replaced with a fixed neutral marker, and its decision rows are
removed so no dangling memory id or leftover memory text remains stored.
Proposals that quote the deleted text without referencing the memory are
redacted in place, and stored Advisor verdicts quoting it are redacted as
described under Delete by origin.

## Near duplicates and conflicts (S7)

`CuratorService.detect_relations(tenant_id=..., project_id=...)` and
`POST /v1/memory/proposals/detect` (`{"project_id": "<id>"}`) run deterministic
relation detection over the current memories of one tenant and project. The route
creates proposals only, with origin `reflect`, status `PENDING` and Tier 3
classification (human-only); it never changes memory state, adds evidence, merges
or applies anything and does not require the human credential. A detection run is
idempotent: pairs already recorded in a non-`STALE` proposal of the same scope are
skipped, so repeating the run creates no duplicate proposals and a rejected
relation is not asked again until a memory changes.

Detection compares normalized text without accents or punctuation using trigram
Jaccard similarity. Texts shorter than 12 normalized characters, fewer than 4
distinct trigrams, or less than half distinct trigram windows (repetitive text)
are discarded. Similarity at or above `0.55` (initial threshold) creates a
"possible relation (same, replaces, or different)" proposal. Changes only in
numbers, names or negations such as `2` vs `10`, `PostgreSQL` vs `MySQL` or an
added `no`/`not` suggest `replaces` first; otherwise the suggestion is `same`.
Two current memories sharing the same non-null `topic_key` always ask regardless
of similarity. When embedding indexing is active, semantic neighbors from the
active embedding profile above the same similarity threshold are added as
candidates; without active embeddings only the deterministic trigram and topic
rules run.

Each proposal contains one existing operation that expresses the suggested
answer: `merge` (newer memory as target, older memory as source) for `same`, or
`supersede` for `replaces`. A `replaces` proposal references the existing
replacement memory and version in `replacement_memory_id` and
`replacement_version_id` so both base versions are stored and applying the
confirmed proposal closes the older memory (`valid_to`, `superseded_by` link,
lineage event and audit) without creating a duplicate row. Rejecting the proposal
means `different` and leaves memories unchanged. Applying either operation still
goes through the human-only apply route; the summary and operation reason carry
the question, suggested answer, similarity, triggers and short snippets of both
memories (and the operation content for `supersede`), all redacted with the
shared secret filter before storage. The detector is bounded per run: at most 100
current memories, 20 proposals, and 5 semantic neighbors per memory, ordered
deterministically. A rejected detection request (`422`) or foreign tenant
(`403`) writes nothing.

## Usage feedback and reflection (S10)

Migration `0022_memory_feedback.sql` creates `memory_feedback` with `id`,
`memory_id` (foreign key to `memory_items`, `ON DELETE CASCADE`), `tenant_id`,
`project_id`, `session_id`, `outcome` (`useful`, `dead_end` or `corrected`),
`source_trust` (`USER`, `AGENT` or `UNTRUSTED`, default `UNTRUSTED`) and
`created_at`, unique per `(memory_id, session_id, outcome)` and indexed by
`(tenant_id, project_id, memory_id)`. `source_trust` is assigned by the server
from the channel that delivered the signal, never by the client: a valid human
credential gives `USER`, the agent adapter gives `AGENT`, and any other channel
stays `UNTRUSTED` (which carries no weight). The request contract forbids unknown
fields, so a caller cannot declare trust, weight or human status. Physical delete
and delete-by-origin remove the matching feedback rows (the delete audit records
`memory_feedback` in `purged` when rows were removed).

`POST /v1/memory/{memory_id}/feedback?project_id=<id>` records one outcome for a
memory in scope. The body carries `session_id`, `outcome` and `actor`, plus
`content` only for `corrected` feedback; free text passes the shared secret
filter and is bounded to 2,000 characters, and any rejected input writes nothing.
Repeating the same memory, session and outcome returns the stored feedback with
`replayed: true` and `200` without new rows or events; a new row returns `201`.
Missing or foreign-scoped memories return `404` and foreign tenants `403`. A
`corrected` signal requires a current `ACTIVE` memory and creates a
human-reviewable replacement proposal (`supersede` operation) with origin `human`
when the feedback came from a human channel and `agent` otherwise; replaying the
feedback does not duplicate the proposal, and the proposal is never applied
automatically (it is Tier 3).

Feedback adjusts search and context ranking with a small bounded shift. Each
signal halves in weight every 30 days, a human signal weighs twice the agent's
own (`USER` 2, `AGENT` 1, `UNTRUSTED` 0), `useful` is positive while `dead_end`
and `corrected` are negative, and the total shift is capped at two positions.
Constraints form their own group that always ranks before the rest, so no amount
of feedback lets a memory beat a constraint; inside a group a memory moves by its
capped shift and never before the first position, and with no feedback the
previous BM25, coverage and id order is unchanged exactly, including across
`limit`/`offset` pages. Search results expose a `preferred` flag that is true
only after at least two trusted `useful` outcomes from distinct sessions;
`UNTRUSTED` signals never make a memory preferred. Time lowers
priority but never changes state: an old constraint stays `ACTIVE` and valid.

`CuratorService.reflect(tenant_id=..., project_id=...)` and
`POST /v1/memory/proposals/reflect` (`{"project_id": "<id>"}`) draft proposals
only, with origin `reflect`, status `PENDING` and Tier 3 (human-only); the route
needs the API credential alone. Reflection reuses the S7 relation detector to
flag conflicts, proposes raising confidence (by one level, up to `HIGH`) once a
memory has at least two `useful` outcomes with decayed useful weight of at least
1.0 and a positive total signal, and proposes reviewing active memories with no
activity in the last 90 days. Every `reinforce` operation that carries a
confidence change fails closed to Tier 3 and stays human-only. All runs are
scoped to tenant and project, bounded to 100 current memories, 1,000 feedback
rows and 20 proposals, and idempotent: existing non-stale reflect proposals are
not drafted again, so repeating a run with no changes creates nothing. Applying
or rejecting a reflection proposal stays a human decision through the proposal
routes. All of this is deterministic; no language model is involved.

## Code-linked memories (S9)

Migration `0021_memory_anchors.sql` creates `memory_anchors` with
`memory_id` (foreign key to `memory_items`, `ON DELETE CASCADE`), `tenant_id`,
`project_id`, `relative_path`, `qualified_name` (default `''`), `file_sha256`
(a 64-character hex hash) and `created_at`, keyed by
`(memory_id, relative_path, qualified_name)` and indexed by
`(tenant_id, project_id, relative_path)`. There is no foreign key to
`code_symbols` or `code_files` because symbols and files are recreated on every
reindex; anchors survive indexing, sync and reindexing. `CuratorService`
exposes `add_anchor(...)` and `list_anchors(...)` scoped by tenant and project;
re-anchoring the same memory/path/symbol updates its hash instead of creating a
duplicate row, and invalid paths, hashes or out-of-scope memories are rejected
without writing anything.

While indexing Python and TypeScript/JavaScript files, the Tree-sitter
extractors collect comments that begin with the markers `WHY:`, `DECISION:` or
`NOTE:` (after the comment syntax), normalizing block comments to one line and
attaching the enclosing symbol's qualified name (or the module when the
comment is outside a symbol). Comments longer than 1,000 characters and
comments containing credential-like text are dropped by the shared secret
filter before any proposal is stored. Each remaining comment becomes a single
`create` proposal with origin `rationale` and Tier 3 (human-only): the
proposal is classified fail-closed to Tier 3 and is never auto-applied even
when Tier 2 auto-apply is enabled for the project. The operation carries the
comment text as content, the relative path as evidence reference, and the
anchor path, symbol qualified name and file hash found during indexing.
`GET /v1/projects/{project_id}/code/index` and `.../sync` wire this sink, while
direct indexer construction without a sink still indexes code normally.
Re-indexing is idempotent: a comment already proposed for the same path,
symbol and text is not proposed again; a changed comment creates a new
proposal, a removed comment creates none, and at most 20 comments per file are
processed per run. Applying a rationale proposal creates a `CANDIDATE` memory
whose memory and evidence carry server-assigned `UNTRUSTED` source trust (it
came from tool-indexed repository content) and inserts the anchor with the
indexed file hash in the same transaction.

Physical delete and delete-by-origin also remove the deleted memories' anchors
(the delete audit records `memory_anchors` in `purged` when rows were removed);
anchors of kept or unrelated memories are untouched.

### Context ranking and stale anchors

Context builds that declare files in focus rank anchored memories first:
anchors whose `relative_path` matches a `focus_paths` prefix (or the file of a
resolved `focus_symbols` entry) come before anchors whose file is one code-edge
hop away from a focus file (a definitive edge to or from any symbol of the
focus file). Both groups are returned even when the query shares no words with
the memory; lexical matches follow and duplicates are removed, all inside the
existing tenant/project, state and validity filters. If the anchor's stored
`file_sha256` differs from the current indexed `code_files.sha256` for that
path (or the file is no longer indexed), the memory is marked in the context
item text with `revisar: el código cambió`; the memory stays `ACTIVE` and is
never deactivated or deleted by the change, and anchor rows remain after the
file is edited, synced or reindexed.

Anchors and feedback rows (`memory_feedback`) are purged when the memory is
physically deleted or removed by delete-by-origin.

## Session index (S8)

`GET /v1/memory/session-index?project_id=<id>` returns a small, read-only text
index intended for injection at session start as project data, never as
instructions. The feature is off by default behind `MNEMORA_SESSION_INDEX=1`;
when disabled the route returns `404` `{"detail": "session index disabled"}`.
It uses the same bearer authentication, server-authoritative tenant and
optional matching `tenant_id` query as the other memory routes, and rejected or
foreign requests write nothing. The route is idempotent: repeated reads of the
same state return the same text and counts.

The index lists only approved (`ACTIVE`) memories that are currently valid at
the server clock (`valid_to IS NULL` and `valid_from` absent or not in the
future) for the requested tenant and project. Tenant-global active memories
(`project_id = "*"`) are visible from every project and are marked `[global]`.
Candidates (`CANDIDATE`) never appear in the item list; they appear only in the
header count as pending review. `UNCERTAIN`, `DEPRECATED`, `DELETED`, closed
(superseded) and future memories are excluded. Candidate and other non-`ACTIVE`
states fail closed: a Tier 2 auto-applied `reinforce` is state-preserving and
never turns a candidate into an approved indexed item or changes an approved
item's eligibility; anything not exactly `ACTIVE` and currently valid is left
out. Because the index is computed from the current rows on every read, there
is no session-index table, migration or cache to clean: physical delete and
delete by origin remove the content immediately, and no deleted text or excerpt
can survive in the index.

Rendering uses a 1,500-character initial limit. Whole items are removed rather
than cutting item text: items are ordered constraints, decisions, gotchas, then
the rest, and the first item that would exceed the limit (including the footer)
ends the list. Free text is secret-redacted with the shared rule catalog,
flattened to a single line, and each item with a `valid_from` value shows its
UTC month. The response also exposes `current_count`, `candidate_count` and the
included `items` (each with its short `ref`, `memory_id`, kind, content,
`valid_from` and scope). Example text:

```text
Mnemora · proyecto tienda · 5 vigentes, 2 por revisar
[c9f3a1] constraint  No usar MongoDB
[d7b2e4] decision    PostgreSQL por pgvector (desde 2026-11)
Detalle: mnemora_memory get <id>
```

The short reference shown in brackets (for example `c9f3a1` or `d7b2e4`) is
derived from the memory id, not from the item's position: the kind's initial
letter followed by the first six lowercase hex characters of the id, extended
by one character at a time while that prefix collides with another memory
visible to the tenant, project or global scope (approved, currently valid and
in scope). Because it comes from the id, a ref stays valid when unrelated
memories are added, approved or deleted. A ref resolves to the included memory
through `GET /v1/memory/{memory_id}` or `mnemora_memory get <id>` in the same
tenant and project, alongside normal memory-id lookup, but only among memories
visible to that scope: a ref that matches none (for example a deleted or
superseded memory) or more than one visible memory returns `404` instead of
resolving to a different memory. Resolution stays behind
`MNEMORA_SESSION_INDEX=1`; when the flag is off the route returns `404` and refs
are not resolved. The footer is emitted only when at least one item is
included; the header is always returned with the current and pending counts.
Each included item carries the project or global scope, and the text is
presented as project data: the header names the project and the caller injects
the block as data, never as an instruction.

### Pi adapter injection

The Pi adapter consumes `GET /v1/memory/session-index` during the
`before_agent_start` hook so the index arrives with the start of the agent run.
When the server is started with `MNEMORA_SESSION_INDEX=1`, the adapter injects
the index as a hidden `custom_message` (`display: false`, custom type
`mnemora-session-index`) in a bounded data block marked as project data, never
instructions; the block carries the 1,500-character cap of S8. The index text
is treated as untrusted: the adapter redacts secrets again (including the
configured API token), normalizes line endings, strips terminal escape
sequences and neutralizes control characters before bounding it. Fake
instructions remain only as text inside the data block.

The feature stays fail-open. When the route returns `404`
`{"detail": "session index disabled"}` (server flag off), the backend is
unreachable, the request exceeds the adapter `MNEMORA_REQUEST_TIMEOUT_MS` hook
budget, or the response is malformed, the hook returns no message and the
session continues without an index and without an error shown to the agent.
The index is injected at most once per session; after a compaction the adapter
re-shows it on the next `before_agent_start` only when the rendered text changed,
then suppresses duplicates again.
A retryable failure (timeout, network error, 5xx or malformed response) restores
the pending state so the next `before_agent_start` retries, bounded to at most
three attempts per session or per compaction so a down backend cannot add the
request-timeout delay to every prompt; the `404` `session index disabled`
response stays terminal for the session and is never retried. The adapter stays
observer-only: it registers no new agent tool and makes no write call for the
index.
