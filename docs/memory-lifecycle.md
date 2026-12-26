# Memory lifecycle guide

This guide is the task-oriented reference for the memory lifecycle: how Mnemora
stores a fact, decides whether it is still true, groups changes for review, links
memories to code, starts sessions with a short index and learns from outcomes. It
covers the CLI, the Pi adapter, the HTTP API and the configuration variables that
switch each part on or off.

Companion references: [`memory.md`](memory.md) for the storage, lineage, consent
and audit rules; [`curator-model.md`](curator-model.md) for the optional proposal
drafting model; [`pi-adapter.md`](pi-adapter.md) for the adapter configuration and
threat model; [`retention.md`](retention.md) for what deletion purges and what it
keeps; [`context-engine.md`](context-engine.md) and [`advisor.md`](advisor.md) for
the retrieval and decision surfaces that consume these memories;
[`code-intelligence.md`](code-intelligence.md) for the code index, graph queries
and the compact guide; [`code-golden-evaluation.md`](code-golden-evaluation.md)
for the committed golden-query benchmark that measures code retrieval changes.

## What it is

Mnemora keeps memories as stateful items with an immutable version, evidence and an
append-only event trail. On top of that foundation the lifecycle adds:

- **Kinds and constraints** — every memory carries a kind (`fact`, `decision`,
  `constraint`, `convention`, `gotcha`, `dead_end`, `preference`); a constraint can
  declare what it affects and veto a matching alternative in the Advisor.
- **Validity** — a memory can have a start and an end date (`valid_from`,
  `valid_to`); search and context return only what is currently valid, and `as_of`
  returns what was true at a date. Replacing a fact closes the old memory and opens
  the new one in one transaction.
- **Global preferences** — memories stored with the global project id `*` are
  visible from every project with the same tenant.
- **Reviewable proposals** — a change is drafted as a proposal with one or more
  operations and the versions it read; a person applies or rejects it, and two
  proposals over the same memory never overwrite each other.
- **Human-only decisions and risk tiers** — applying, rejecting, undoing and
  changing the Tier 2 configuration need the human credential; low-risk `reinforce`
  proposals from trusted evidence can be applied by the system, listed in a digest
  and undone inside a veto window.
- **Evidence excerpts and delete by origin** — a short excerpt (at most 500
  characters) can support a memory for review, never as context, and everything a
  session contributed can be removed in one operation.
- **Near-duplicate and conflict proposals** — deterministic similarity asks whether
  two memories are the same, one replaces the other, or they are different; nothing
  is ever merged without confirmation.
- **Code-linked memories (anchors)** — a memory can be anchored to a relative path,
  a symbol and the file hash; context with files in focus ranks anchored memories
  first and marks them when the code changed.
- **Reuse rules** — a reuse rule ("reuse this loader for X") is a `convention`
  anchored to an entry file and symbol, created only as a proposal and reviewed by a
  person; it is marked stale when the anchored code changes and the index can report
  when its anchored symbol disappeared.
- **Session index** — an opt-in, bounded, approved-only index of currently valid
  memories injected at session start as project data.
- **First-turn signal** — an opt-in, bounded one-line notice with the counts of
  pending proposals and approved memories whose anchored code changed, injected
  at session start and after a compaction; it carries counts only.
- **Outcome feedback and reflection** — `useful`, `dead_end` and `corrected`
  signals adjust ranking inside a small cap, and `mnemora reflect` drafts confidence,
  conflict and unused-memory review proposals.
- **Curator model** — an optional language model that drafts proposals and never
  applies anything; see [`curator-model.md`](curator-model.md).

Every automatic rule in this guide is deterministic. No language model runs unless
you configure one for the curator model.

## Quick start

Install the CLI and the Pi adapter as described in the root
[`README.md`](../README.md). The commands below assume a loopback backend at
`http://127.0.0.1:8000` and a project id `demo`.

```bash
# 1. Store a fact and a constraint (ingest; creates a CANDIDATE or reuses a duplicate)
mnemora memory list --project demo
mnemora memory show <memory-id> --project demo

# 2. Search what is currently valid, and what was valid on a date
mnemora memory search "deploy database" --project demo
mnemora memory search "deploy database" --project demo --as-of 2026-01-01

# 3. Follow one topic over time
mnemora memory history database --project demo

# 4. Review pending proposals (evidence excerpts are shown, redacted)
mnemora proposals list --project demo --status PENDING
mnemora proposals show <proposal-id>

# 5. Decide: apply or reject (needs the human credential)
mnemora proposals apply <proposal-id>
mnemora proposals reject <proposal-id> --reason "not enough evidence"

# 6. Draft reflection proposals and read the Tier 2 digest
mnemora reflect --project demo
mnemora proposals digest --project demo
```

Inside Pi the same path is:

```text
/mnemora:review
/mnemora:apply <proposal-id>
/mnemora:history database
```

The agent side uses the `mnemora_memory` tool: `search` and `get` read, and
`submit_observation` creates a candidate. It has no apply, reject, delete or undo
action.

To turn on the session index, start the backend with `MNEMORA_SESSION_INDEX=1`
(off by default). The Pi adapter then injects the index at session start; see
[Session index](#session-index). The first-turn signal is off by default in the
Pi adapter: set `MNEMORA_FIRST_TURN=1` in its environment to enable it; see
[First-turn signal](#first-turn-signal).

## Memory kinds and constraints

Every memory has a `kind`:

| Kind         | Use it for                                              |
| ------------ | ------------------------------------------------------- |
| `fact`       | A statement about the world or the project (default)    |
| `decision`   | A choice that was made, with one current choice/topic   |
| `constraint` | A rule the project must respect; may carry `applies_to` |
| `convention` | A style or process convention                           |
| `gotcha`     | A non-obvious trap that costs time to rediscover        |
| `dead_end`   | An approach that was tried and does not work            |
| `preference` | A personal preference, normally global scope            |

`kind` defaults to `fact`, and memories stored before the kind column existed are
`fact`. Keywords such as `must`, `never`, `always`, `debe` and `nunca` never change
the stored kind: they only produce an optional `suggested_kind` on ingest responses
and on history entries. The agent sets the kind when it proposes a memory and a
person can correct it.

A `constraint` can carry `applies_to`: the terms naming what the constraint affects.
The request accepts at most 8 terms of at most 64 characters each; terms are trimmed,
de-duplicated in order and stored as a JSON string array. `applies_to` and
`topic_key` pass through the secret filter before storage.

The Advisor uses the constraint kind, not keywords: a constraint always opposes, and
a constraint with `applies_to` vetoes any alternative whose id, title or description
matches a term (case- and accent-insensitively, on whole words). A vetoed alternative
can never be the recommendation, and any veto raises the intervention level to
`OBJECTION`. A constraint without `applies_to` still counts as opposing evidence and
falls back to term overlap. See [`advisor.md`](advisor.md).

## Validity, `as_of` and supersede

`valid_from` and `valid_to` are optional UTC bounds stored as fixed-width text
(`YYYY-MM-DDTHH:MM:SS.ffffff+00:00`) and compared as text. A CHECK constraint
rejects `valid_to <= valid_from` when both are present. `superseded_by` points at
the replacement memory.

Default search and context builds use the current UTC time: a memory is visible only
when `(valid_from IS NULL OR valid_from <= now) AND (valid_to IS NULL OR valid_to >
now)`. A memory whose `valid_from` is in the future is excluded until that instant.

`as_of` returns what was true at a date:

```bash
mnemora memory search "database engine" --project demo --as-of 2026-11-15
```

The condition is `state = 'ACTIVE' AND (valid_from IS NULL OR valid_from <= :t) AND
(valid_to IS NULL OR valid_to > :t)`, compared as fixed-width UTC text.

`mnemora memory history <topic>` (Pi `/mnemora:history <topic>`) returns the topic
chain ordered by validity start, including memories whose validity starts in the
future: content, kind, state, `valid_from`, `valid_to`, `superseded_by`, `applies_to`
and the keyword-only `suggested_kind`.

Replacing a fact is a single operation,
`POST /v1/memory/{memory_id}/supersede`, which in one transaction:

1. closes the previous memory (`valid_to = since`; its state stays `ACTIVE`);
2. creates the new memory as `ACTIVE` with `valid_from = since`, its version,
   source, evidence, lineage event and search-index row;
3. links the previous row with `superseded_by = <new memory id>`.

The same transaction writes a `MEMORY_SUPERSEDED` event on the previous memory, a
`MEMORY_CREATED` event on the new memory and a `memory.supersede` audit row. A
previous memory that is not `ACTIVE` and current is rejected with `409`, and a `since`
that is not strictly after the previous `valid_from` is rejected with `422`. `since`
is the only validity boundary: a request `valid_from` that differs from `since`
after UTC normalization is rejected with `422`, while an equal value is accepted and
ignored.

Three outcomes stay distinct:

- **Replace** — the fact was true and stopped being true: `valid_to` is set and the
  memory stays `ACTIVE`.
- **Deprecate** — the memory was never correct: state `DEPRECATED`.
- **Delete** — the memory must disappear: state `DELETED`, with consent.

Returning to an earlier fact (A → B → A) works: the deduplication index covers only
current rows (`state <> 'DELETED' AND valid_to IS NULL`), so reopening a closed fact
creates a new row. At most one current `ACTIVE` decision exists per
`(tenant, project, topic_key)`; a second one is rejected with `409`.

## Global preferences

`PERSONAL_GLOBAL_KNOWLEDGE` and `USER_MEMORY` memories are stored with
`project_id = "*"`. Search, context builds and Advisor evidence for a project include
those rows only when they are `ACTIVE` and currently valid, and never include another
project. Every search result carries `scope` (`project` or `global`); context items
carry the same field and show it in their text.

A preference is therefore written once and seen from every project of the same
tenant. In the Pi adapter `mnemora_memory submit_observation` maps those two memory
types to the global project id automatically.

## Search ranking

Memory search turns arbitrary text into a safe full-text query: only alphanumeric
tokens survive and each is quoted, so punctuation, quotes, operators and NUL bytes
never raise a syntax error.

- Memory search joins the quoted tokens with `OR` and ranks by BM25 over any
  matching token. Symbol and code search keep the `AND` form.
- Spanish and English stop words are removed before building the query. When every
  token of the query is a stop word, the original tokens are kept.
- A long question is tokenized in full before the 256-character query bound is
  applied; stop words are removed and the most informative tokens (longer first,
  then rarer within the question) are kept in priority order.
- Ranking orders by BM25 first, then by coverage (number of query terms present plus
  one point when the exact query phrase appears), then by the stable memory id. Ties
  never use a random choice.
- When a context build's lexical channel finds no match for a query with
  non-stop-word tokens, it falls back to the currently valid memories in the filter
  scope ordered by creation time and memory id so context is not empty.
  `GET /v1/memory/search` still returns an empty result list when no term matches.

Outcome feedback adds a small bounded shift (see
[Outcome feedback and reflection](#outcome-feedback-and-reflection)): constraints
form their own group that always ranks before the rest, so no amount of feedback lets
a memory beat a constraint.

## Proposals and human-only decisions

A proposal groups one or more memory operations, stores the versions it read and
waits for a decision. Fields:

- `origin`: `agent`, `reflect`, `rationale` or `human`.
- `status`: `PENDING`, `APPLIED`, `REJECTED`, `STALE`, plus the Tier 2 automation
  statuses `AUTO_APPLIED`, `VETOED` and `REVERTED`.
- `tier`: `2` or `3`, computed by the server (see
  [Risk-tiered approval](#risk-tiered-approval)).
- `summary`, 1 to 20 `operations`, and `base_versions` (`memory_id -> version_id`).

Operations:

| Operation   | Effect                                                                               |
| ----------- | ------------------------------------------------------------------------------------ |
| `create`    | Create a new `CANDIDATE` memory                                                      |
| `supersede` | Close a current memory at `since` and create or reference its replacement            |
| `reinforce` | Add an evidence reference, optional excerpt and lineage event without changing state |
| `merge`     | Copy source evidence to the target and deprecate the sources                         |
| `deprecate` | Move a memory to `DEPRECATED`                                                        |
| `promote`   | Move a `CANDIDATE` or `UNCERTAIN` memory to `ACTIVE`                                 |

Every free-text field (`summary`, `content`, `topic_key`, `reason`, references,
`excerpt` and actor fields) passes the shared secret filter and rejects
credential-like text with `422` before storage; nothing is written on rejection.

**Agents can only create proposals, record outcomes and read.** Applying and
rejecting are human-only. When a human credential is configured
(`MNEMORA_HUMAN_TOKEN` or `<data dir>/human-token`), these routes require the
credential in the `X-Mnemora-Human` header in addition to the normal bearer token:

- `POST /v1/memory/proposals/{id}/apply`, `.../reject` and `.../undo`
- `PUT /v1/memory/proposals/config`
- `POST /v1/memory/{id}/promote`, `.../mark-uncertain` and `.../deprecate`
- `POST /v1/memory/{id}/approvals`, `DELETE /v1/memory/{id}` and
  `DELETE /v1/memory/origin/{session_id}`

A missing header or a wrong value returns `403` with
`{"detail": "human action requires the human credential"}` and changes nothing. The
API bearer token alone never suffices on those routes once a human credential is
configured. Installations without a human credential keep accepting the API token
alone and `GET /ready` reports `human_credential: "not configured"`.

Applying re-reads every referenced memory first. If its current version, state,
`valid_to` or `superseded_by` differs from the drafted snapshot, nothing is applied:
the proposal becomes `STALE`, an audit row `memory.proposal_stale` is written and the
response is `409` naming the memory whose base changed. When two proposals touch the
same memory, the first apply wins and the second turns `STALE`.

Otherwise all operations run in one transaction: a failing operation rolls back every
memory change, decision row and audit row, and the proposal stays `PENDING`. Apply
and reject are idempotent per `(tenant, project, idempotency_key)`: replaying the same
key returns the original response and writes nothing new, while a decided proposal
cannot be decided again with another outcome or a new key (`409`). Reject never
changes memory state and records `decided_by`, `decided_at`, the optional reason and
a `memory.proposal_rejected` audit row.

### Approval digest (S6)

Every proposal carries `operations_digest`: the sha256 hex digest of its canonical
operations JSON (`operations` serialized with sorted keys and no spaces). It is
deterministic, so two proposals with the same operations in the same order always
share the digest and any change to an operation changes it. The field is returned by
`GET /v1/memory/proposals`, `GET /v1/memory/proposals/{id}` and every route that
returns a proposal, including its `409` atomic-decision responses.

Before approving, the Pi `/mnemora:apply` confirmation and `mnemora proposals apply`
show the short digest (the first 12 characters) and a one-line summary of the
operations. Both are display-only: the declared budget of the quick view is
`SHORT_OPERATIONS_DIGEST_CHARS` = 12 characters for the digest prefix and
`MAX_APPLY_SUMMARY_CHARS` = 120 characters for the clipped summary, and tests fail
when either is exceeded. Neither ever enters the model context.

`mnemora proposals apply` first reads the proposal, prints `digest: <prefix>` and the
one-line summary, and only then sends the apply request with the full digest, so the
human sees what is being applied even when the apply is refused. On a `409` the
command prints the conflict detail plus the digest that was shown and exits
non-zero without a side effect. With `--json` the decision JSON keeps its existing
fields and adds the top-level `digest` (the short digest shown, or `unavailable`)
and `summary` (the one-line summary) fields. When the backend omits
`operations_digest` (an older backend), the command prints `digest: unavailable` and
sends the apply without a digest, as before.

The confirmation sends the digest back as the optional `operations_digest` field of
`POST /v1/memory/proposals/{id}/apply`. When the field is present and the proposal's
operations no longer hash to it — because the operations were scrubbed or replaced
since the digest was shown, for example by a physical delete of a memory they quoted
— the backend refuses the apply with `409` `{"detail": "proposal changed since the
digest was shown"}` and changes nothing (no memory, no decision row, no audit row;
the proposal row is unchanged and stays `PENDING`, so it can be applied again with
the new digest). The field is optional: a client that omits it keeps the previous
behavior and who may approve does not change (the same `X-Mnemora-Human` rule
applies).

Audit actions for proposals are `memory.proposal_created`, `memory.proposal_applied`,
`memory.proposal_rejected`, `memory.proposal_stale`, `memory.proposal_auto_applied`,
`memory.proposal_reverted` and `memory.tier2_config_updated`. Audit rows store
identifiers and metadata, never memory content or excerpts.

Approving a single memory is just a proposal with one operation.

## Risk-tiered approval

A deterministic, server-side classifier assigns every proposal a tier from its
operations and the server-assigned source trust. Neither the tier nor the trust can
be declared by a client.

Source trust is fixed by the server from the ingestion channel at write time:
`USER`, `AGENT` or `UNTRUSTED`. Human, CLI and console writes are `USER`; agent tool
and agent adapter writes are `AGENT`; tool output, web and unknown channels are
`UNTRUSTED`. Rows stored before the trust column existed are `UNTRUSTED`.

**Tier 2** is low-risk only. A proposal is Tier 2 when every operation is `reinforce`
(a confidence-neutral, state-preserving change), every referenced memory and evidence
row is `USER` or `AGENT`, and each reinforced memory has evidence. A proposal that
references a `decision` or `preference` memory is always Tier 3. Everything else is
Tier 3: any `UNTRUSTED` or legacy row, supersede, deprecate, delete, merge, promote,
create, missing evidence, unknown operations, a `reinforce` that changes confidence,
and classifier errors. A classifier failure falls back to Tier 3 and logs the error
type only.

**Tier 2 never supersedes, deprecates, deletes or merges, and never changes a
decision or a preference.**

Automatic approval is disabled by default and enabled per project. The persisted
configuration is a switch and a veto window:

```bash
mnemora proposals tier2-config show --project demo
mnemora proposals tier2-config set --enabled --window-seconds 3600 --project demo
mnemora proposals tier2-config set --disabled --project demo
```

The window is between 60 and 2592000 seconds (one minute to thirty days) and defaults
to 86400 seconds (24 hours) when no configuration exists. `set` sends the human
credential, asks for the project id to be typed unless `--yes` is passed and preserves
the saved window when `--window-seconds` is omitted. `show` is read-only. Repeating a
PUT with identical values is idempotent and writes no new audit event.

When a project is enabled and a new proposal classifies as Tier 2, the service
applies it in one transaction through the normal apply path with the system actor
`system:tier2`, a deterministic idempotency key derived from tenant, project and
proposal id, status `AUTO_APPLIED`, an audit event `memory.proposal_auto_applied` and
one before-snapshot row per operation in the inverse ledger, written before any
memory change. Before applying, the classifier runs again on the current evidence; if
the proposal no longer classifies as Tier 2 it stays `PENDING`. A failed auto-apply
rolls back and leaves the proposal `PENDING` for a person. Auto-apply is never
reachable from an HTTP route or an agent tool.

### Tier 2 digest and undo

`mnemora proposals digest --project demo` (Pi `/mnemora:digest`) lists auto-applied
Tier 2 proposals whose veto window is still open or ended within the last seven days.
Each entry carries the proposal id, summary, operations, the distinct server-assigned
`evidence_trust` values, applied-at, window end and `undo_available`. Entries are
newest applied first with the proposal id as tie-break; the page defaults to 20 and
is capped at 100. The digest is read-only, audits nothing, and redacts free text
before returning it.

Undo reverts an `AUTO_APPLIED` proposal as a human actor while the window is open:

```bash
mnemora proposals undo <proposal-id> --reason "applied by mistake"
```

The window starts at the auto-apply time (`decided_at`) and is measured on the server.
Undo is all-or-nothing in one transaction: it restores the memory item and evidence
from the stored before-snapshot, sets the status to `REVERTED`, records a
`memory.proposal_reverted` audit event naming the human actor, and replays
idempotently per idempotency key. It refuses (`409`) and writes nothing when the
window has expired, the proposal is not `AUTO_APPLIED`, the target memory changed
after auto-apply, an evidence row's trust changed, the evidence added by the proposal
no longer matches its inherited trust, the inverse rows are missing or invalid, or the
actor is blank or the system actor. Undo does not overwrite `decided_at` or
`decided_by`; the decision row and the audit event are the record of the undo.

In Pi the commands are `/mnemora:digest`, `/mnemora:undo <proposal-id> <reason...>`
and `/mnemora:tier2 show|enable|disable [window-seconds]`. They are human-only
commands, registered as no agent tool, and require an interactive confirmation. Like
the other Pi decision commands they neither read nor send the human credential, so a
backend with a configured human credential answers `403` and nothing changes; use
the CLI or the web console when the human credential is configured.

## Evidence excerpts and delete by origin

Ingestion and supersede accept an optional `excerpt` of at most 500 characters. It
passes the shared secret filter before any write; credential-like or over-length text
returns `422` and stores nothing. Non-blank excerpts are trimmed and stored on the
evidence rows.

An excerpt is review material, not context:

- it is exposed in proposal operations (`create`, `supersede` and `reinforce` carry
  an optional `excerpt`) and shown in Pi `/mnemora:review` and the `/mnemora:apply`
  confirmation, and in the CLI `mnemora proposals list` and `mnemora proposals show`
  output, redacted and sanitized;
- it is never included in `GET /v1/memory/search`, `GET /v1/memory/{id}` or context
  packages, and never written to audit or lineage payloads;
- evidence counts by distinct session, not by reference: the same session repeating
  the same reference writes no new evidence row, while another session adds its own;
- whole conversations are never stored.

Delete by origin removes everything one session contributed to one project:

```bash
mnemora memory delete-origin <session-id> --project demo --reason "remove this session"
```

In Pi: `/mnemora:delete-origin <session-id> <reason...>`. The route is
`DELETE /v1/memory/origin/{session_id}?project_id=` with body `actor`, `reason` and
`idempotency_key`; it requires the human credential when configured.

- A memory with evidence or a source from another session is kept; only the targeted
  session's evidence and source rows are deleted.
- A memory whose only origin is the targeted session is physically deleted with the
  same tombstones and purge as `DELETE /v1/memory/{id}` (versions, sources, excerpts,
  search index, vectors, unshared embedding cache, anchors and feedback rows).
- Removed text is scrubbed from proposals (operations JSON and summary); proposals
  referencing a deleted memory or drafted with the session id are invalidated, and
  proposals that merely quote the removed text have it replaced with `[REDACTED]`.
  Stored Advisor verdicts quoting the removed text are redacted with their
  `output_hash` recomputed; Advisor evidence rows pointing at deleted memories are
  removed, as are supersede idempotency rows for deleted memories.
- Lineage records `MEMORY_DELETED` for each deleted memory and
  `MEMORY_ORIGIN_EVIDENCE_REMOVED` for kept memories; one `memory.delete_by_origin`
  audit row records the session, reason, memory ids and purge counts without any
  removed text.
- The response reports `deleted_memory_ids`, `kept_memory_ids`, `removed_evidence`,
  `removed_sources`, `updated_proposals`, `updated_verdicts`,
  `removed_verdict_evidence`, `removed_supersede_rows` and `audit_event_id`.
- Results are idempotent per `(tenant, project, idempotency_key)`; reusing the key
  for another session, actor or reason returns `409`. An unknown session returns
  `200` with empty id lists and zero counts, still audited once.

`mnemora memory delete-origin` asks for the session id to be typed unless `--yes` is
passed. Deleting a single memory stays a two-step consent flow: record the approval
(`POST /v1/memory/{id}/approvals`) and then delete with its `approval_id`
(`mnemora memory delete <id> --reason ...` does both). See
[`retention.md`](retention.md) for the complete purge list.

## Near-duplicate and conflict proposals

`POST /v1/memory/proposals/detect` (`{"project_id": "<id>"}`) runs deterministic
relation detection over the current memories of one project. It creates proposals
only, with origin `reflect`, status `PENDING` and Tier 3; it never changes memory
state, adds evidence or applies anything.

- Comparison uses trigram Jaccard similarity over normalized text without accents or
  punctuation. Texts shorter than 12 normalized characters, fewer than 4 distinct
  trigrams, or less than half distinct trigram windows (repetitive text) are
  discarded.
- Similarity at or above `0.55` (initial threshold) creates a
  "possible relation (same, replaces, or different)" proposal. Changes only in
  numbers, names or negations (`2` vs `10`, `PostgreSQL` vs `MySQL`, an added `no` or
  `not`) suggest `replaces` first; otherwise the suggestion is `same`.
- Two current memories sharing the same non-null `topic_key` always ask regardless of
  similarity.
- When embedding indexing is active, semantic neighbors from the active embedding
  profile above the same threshold are added as candidates.
- Each proposal carries one existing operation that expresses the suggestion: `merge`
  (newer memory as target, older as source) for `same`, or `supersede` for `replaces`.
  A `replaces` proposal references the existing replacement memory and version so
  applying it closes the older memory without creating a duplicate row. Rejecting
  means `different` and leaves memories unchanged.
- **Nothing is ever merged without confirmation**: applying or rejecting still goes
  through the human-only proposal routes.
- A run is idempotent: pairs already recorded in a non-`STALE` proposal of the same
  scope are skipped, so repeating the run creates no duplicate proposals and a
  rejected relation is not asked again until a memory changes.
- A run is bounded to 100 current memories, 20 proposals and 5 semantic neighbors per
  memory, ordered deterministically.

The summary and operation reason carry the question, suggested answer, similarity,
triggers and short snippets of both memories, redacted with the shared secret filter
before storage.

Calibration note: at the initial `0.55` threshold without embeddings, adversarial
reworded and mixed-language pairs are the weak spot (reworded duplicates are missed
and negation-only contradictions can be suggested as `same`). Treat a `same`
suggestion as a question, not a conclusion, and confirm it.

## Code-linked memories (anchors)

A memory can be anchored to a file and a symbol through the `memory_anchors` table:
`memory_id`, `tenant_id`, `project_id`, `relative_path`, `qualified_name` (default
`''`), `file_sha256` (64 hex characters) and `created_at`, keyed by
`(memory_id, relative_path, qualified_name)` and indexed by
`(tenant_id, project_id, relative_path)`. There is no foreign key to the code
symbol tables because symbols and files are recreated on every reindex; anchors
survive indexing, syncing and reindexing. Anchors are added by the Curator service
and by applying a rationale proposal; there is no separate HTTP route or agent tool
to attach one by hand.

While indexing Python and TypeScript/JavaScript files, the extractors collect
comments that begin with `WHY:`, `DECISION:` or `NOTE:` (after the comment syntax).
Comments longer than 1,000 characters and comments containing credential-like text
are dropped before any proposal is stored. Each remaining comment becomes one
`create` proposal with origin `rationale` and Tier 3, carrying the comment as
content, the relative path as evidence reference and the anchor path, symbol
qualified name and file hash. Re-indexing is idempotent (the same path, symbol and
text is not proposed again), a changed comment creates a new proposal, a removed
comment creates none, and at most 20 comments per file are processed per run.
Applying a rationale proposal creates a `CANDIDATE` memory with `UNTRUSTED` trust and
inserts the anchor with the indexed file hash in the same transaction.

Context builds that declare files in focus rank anchored memories first: anchors
whose path matches a `focus_paths` prefix (or the file of a resolved `focus_symbols`
entry) come before anchors whose file is one code-edge hop away from a focus file.
Both groups are returned even when the query shares no words with the memory;
lexical matches follow and duplicates are removed, inside the existing tenant,
project, state and validity filters.

If the anchor's stored hash differs from the current indexed file hash (or the file
is no longer indexed), the memory is marked in the context item text with
`revisar: el código cambió`. The memory stays `ACTIVE`: a code change never
deactivates or deletes a memory, and the anchor row remains after the file is
edited, synced or reindexed. Register and index code with
`mnemora code register|index|sync|status`; see
[`code-intelligence.md`](code-intelligence.md) and
[`context-engine.md`](context-engine.md).

## Reuse rules

A reuse rule says which helper or loader to reuse for one domain. It is a memory of
kind `convention` anchored (through `memory_anchors`) to an entry file and an
optional symbol, and it is created **only** through the proposals path: the route
`POST /v1/memory/proposals/reuse-rules` and the CLI `mnemora proposals reuse-rule`
draft a `create` proposal and never write a memory or apply anything. Applying is
human-only and follows the normal proposal rules.

Request body (`extra="forbid"`, every field passes the secret filter):

- `project_id`: target project.
- `domain_label`: 1 to 64 characters naming what the rule applies to (for example
  `avatars`).
- `entry_path`: 1 to 512 characters, a clean repository-relative path that must be
  indexed in the project.
- `symbol`: optional 1 to 512 characters, a qualified symbol name that must exist in
  the indexed entry file when supplied.
- `guidance`: 1 to 500 characters of guidance text.
- `actor`: 1 to 128 characters.
- `tenant_id`: optional; a value that differs from the server tenant returns `403`.

The proposal is always `PENDING` and Tier 3, and it is never auto-applied by Tier 2
even when the project enables Tier 2. Its `origin` is derived from the server
channel, never from the client: a request carrying a valid `X-Mnemora-Human` header
is `human`, otherwise it is `agent`; a wrong human header returns `403`. Its single
operation is a `create` whose `content` is
`Reuse <symbol> in <entry_path> for <domain_label>: <guidance>` (or
`Reuse <entry_path> for <domain_label>: <guidance>` when no symbol is given), with
`kind = convention`, `artifact_ref` and `evidence_refs` set to the entry path,
`source_type = evidence_type = reuse_rule` and the anchor path, symbol and indexed
file hash copied from `code_files`. The summary is
`Reuse rule for <domain_label>: <symbol> in <entry_path>` (or without the symbol).

A missing indexed file or symbol returns `422` (`entry file is not indexed in this
project`, `symbol not found in the indexed entry file`), an unknown project returns
`404` (`project not found`), and a rejected request stores nothing.

Applying the proposal creates the `CANDIDATE` memory and its anchor in one
transaction; the person then promotes it. Once it is `ACTIVE`, the reuse rule is
surfaced in the code guide (`POST .../code/guide`) on the matching file or symbol as
a `reuse-rule: <text>` line, and in context builds through the existing anchor
mechanism:

- when the anchored file hash differs from the indexed hash, the memory is marked
  `revisar: el código cambió` exactly like every other anchor, and the memory stays
  `ACTIVE`;
- when the anchored symbol no longer exists in the index, the memory is flagged
  `symbol_missing` (never deactivated): the context item text gains `(symbol_missing)`
  and the guide rule carries `symbol_missing = true` and renders `(symbol_missing)`.
  A file-wide rule (no symbol) is never marked `symbol_missing`.

The guide response item carries `reuse_rules` (omitted when empty) with `memory_id`,
`text`, `relative_path`, `qualified_name`, `stale` and `symbol_missing`, at most five
per item, in anchor order.

## Code guide, test evidence and evidence tokens

The parts of code intelligence that read memory sit next to the anchors above.
Full architecture, ranking rules, safety properties and known limitations are in
[`code-intelligence.md`](code-intelligence.md); this section summarizes what an
operator sees and where it connects to the lifecycle.

**Compact code guide.** `POST /v1/projects/{project_id}/code/guide` answers a short
intent (`intent`, 1 to 512 characters) with a compact text answer bounded to a byte
budget (`max_bytes`, default `1200`, hard max `4000`; values outside `1..4000` return
`422`). It returns at most three items (`primary` and up to two `secondary`), each
with `qualified_name`, `kind`, `file_path`, `start_line`, `end_line`, a ready
`read_hint` (`<path>:<start>-<end>`) and an optional `evidence_token`. The response
reports `shown` and `total`, plus `partial` and `partial_reason`: `null` when
complete, `item_limit` when the three-item cap cut matches, and `budget_exhausted`
when the byte budget dropped items or optional detail. The header and the primary
result with its read coordinates and evidence token are reserved first; anything
that does not fit is dropped whole, and `text` always fits `max_bytes`. The
structured `search`, `impact` and `explore` endpoints keep their shape.

**Reuse rules and duplicate hints in the guide.** An `ACTIVE` reuse rule appears on
the matching module or symbol as a `reuse-rule: <text>` line and in the item's
`reuse_rules` list; a rule whose anchored file changed carries
`(revisar: el código cambió)` and one whose anchored symbol disappeared carries
`(symbol_missing)`, never changing the memory state. For an indexed callable the
guide and impact also report at most three weak duplicate-helper hints when another
indexed symbol with the same name, kind, language and signature shape exists in
another file (`duplicate_helpers`, omitted when empty).

**Co-change evidence.** `GET .../code/impact` carries an optional `co_changed` block:
sibling files that changed together with the queried symbol's file in at least two
of the last 30 commits, skipping commits that touch more than 64 paths. It is
labelled `weak`, never enters ranking, traversal or freshness, and is off when git
is unavailable or the history is shallow; `reason` explains an empty result
(`no_co_change`, `git_unavailable`, `not_a_repository`, `shallow_history`,
`no_history`, `git_failed`, `path_outside_root`). The guide renders it as a
`co-changed (weak):` line for non-module items.

**Verified symbol-to-test mapping.** `GET .../code/impact` also carries
`related_tests`: the test blocks that statically call the symbol, each with `name`,
`path`, `start_line`, `end_line` and `evidence` — `verified` when a definitive
`CALLS` edge proves the call, `path-only` when only a name or path heuristic
matches. Ambiguous, dynamic and unresolved references never produce `verified` and
unresolved references are never listed. The list is bounded to five entries,
ordered `verified` first, and omitted when no test block matches. The guide keeps
only the `verified` entries (at most three).

**Portable evidence token.** A guide item's optional `evidence_token` is a bounded
string (at most 8192 characters, format `mnev1.<payload>.<checksum>`) carrying the
project id, a repository-relative path, the line range and the indexed file hash —
never file contents — so a parent agent can hand a location to a child agent that
revalidates it before reading. Revalidation is the read-only endpoint
`POST /v1/projects/{project_id}/code/evidence/validate` with body
`{"token": "<token>"}`: it answers `200` with `valid`, `reason`, the token's
coordinates and `current_sha256`, and rejects a token that is `malformed`, belongs
to an `unknown_project`, points `path_outside_root`, is `stale_hash` (the file
changed or vanished; `current_sha256` carries the hash now) or is
`range_out_of_bounds`. A rejected token is reported and never silently used.

**Measuring a change.** Ranking changes to code search, explore and the guide are
measured with the committed golden-query set:

```bash
cd backend
timeout 300 .venv/bin/python -m mnemora.evaluation code-golden --out /tmp/mnemora-code-golden
```

It scores `search`, `explore` and `guide` with `recall@1`/`3`/`5` and `hit@1`/`3`
and reports each counterfactual variant (`full`, `without_cochange`,
`without_verified_tests`, `name_order_only`, `tight_budget`) as a delta against the
baseline, writing `code-golden-report.json` and `code-golden-report.md` under
`--out` (exit `1` when the golden set cannot be verified). The set, scorer,
safety rules and measured baseline are in
[`code-golden-evaluation.md`](code-golden-evaluation.md).

## Session index

The session index is a small, read-only text index intended to be injected at session
start as project data, never as instructions. It is **off by default** behind
`MNEMORA_SESSION_INDEX=1`; when disabled, `GET /v1/memory/session-index` returns
`404` `{"detail": "session index disabled"}`.

The index lists only approved (`ACTIVE`) memories that are currently valid for the
requested tenant and project. Tenant-global active memories (`project_id = "*"`) are
visible from every project and marked `[global]`. Candidates appear only in the
header count as pending review; `UNCERTAIN`, `DEPRECATED`, `DELETED`, closed
(superseded) and future memories are excluded.

Rendering uses a 1,500-character initial limit and removes whole items rather than
cutting text: items are ordered constraints, decisions, gotchas, then the rest, and
the first item that would exceed the limit (including the footer) ends the list. Free
text is secret-redacted with the shared rule catalog, flattened to a single line, and
each item with a `valid_from` value shows its UTC month. Example:

```text
Mnemora · proyecto tienda · 5 vigentes, 2 por revisar
[c9f3a1] constraint  No usar MongoDB
[d7b2e4] decision    PostgreSQL por pgvector (desde 2026-11)
Detalle: mnemora_memory get <id>
```

The short reference in brackets is derived from the memory id, not from the item's
position: the kind's initial letter followed by the first six lowercase hex
characters of the id, extended by one character at a time while that prefix collides
with another visible memory. Because it comes from the id, a ref stays valid when
unrelated memories are added, approved or deleted. A ref resolves through
`GET /v1/memory/{memory_id}` or `mnemora_memory get <id>` in the same tenant and
project, only among memories visible to that scope: a ref that matches none or more
than one visible memory returns `404` instead of resolving to a different memory.

The response also exposes `current_count`, `candidate_count` and the included
`items` (each with its `ref`, `memory_id`, kind, content, `valid_from` and scope).
Because the index is computed from the current rows on every read, there is no
index table or cache to clean: a physical delete or delete by origin removes the
content immediately.

**In Pi** the adapter consumes the route during the `before_agent_start` hook and
injects the index as a hidden message (`display: false`, custom type
`mnemora-session-index`) in a bounded data block marked as project data, never
instructions. The adapter redacts secrets again (including the configured API token),
normalizes line endings, strips terminal escapes and neutralizes control characters
before bounding it. The hook is fail-open: when the route returns `404`, the backend
is unreachable, the request exceeds `MNEMORA_REQUEST_TIMEOUT_MS`, or the response is
malformed, no message is injected and the session continues without an error. The
index is injected at most once per session and re-shown after a compaction only when
the rendered text changed; a retryable failure is retried up to three times per
session or per compaction, while
the `404 session index disabled` answer stays terminal for the session. The adapter
registers no new agent tool and makes no write call for the index.

## First-turn signal

The first-turn signal (S7) is a bounded one-line notice that tells the agent
whether something needs attention at the start of a session: how many proposals
are pending review and how many approved memories are anchored to code that
changed. The backend exposes the read-only route `GET /v1/memory/first-turn`
with `project_id` (and the optional tenant scope); it returns `pending_proposals`
and `changed_anchored_memories` only. The first count is the number of
`PENDING` proposals in the project; the second is the number of currently valid
approved (`ACTIVE`) memories whose anchor stored hash no longer matches the
indexed file hash, or whose anchored file is no longer in the code index. The
route reads only approved memory rows, the proposal status table and the code
index: it returns no proposal or memory text, makes no network call and calls
no model. The route itself writes nothing and never changes a table; the
adapter reports each delivered line separately.

The Pi adapter injects the line only when the sum of the two counts is not zero,
at session start and again after a compaction only when the rendered line
changed. It carries counts only and never proposal or memory
text; identical bytes are never injected twice in a session (S5). The switch is
off by default: `MNEMORA_FIRST_TURN=1` enables it, and while it is off the
adapter registers no hook and sends no request. Each delivered line reports to
the spending ledger of `docs/token-economy.md` as `source: injection`,
`feature: first_turn`, reason `first_turn_signal` with its character count and
no text. Timeout, network, `5xx` and malformed responses return no message and
no error to the agent, retried at most three times per session or compaction. A
`404` is terminal for the session.

**Declared budget (S8), pinned by tests:** one injected first-turn line is at
most **160 characters** and at most **40 estimated tokens**
(`CHARS_PER_TOKEN = 4`, rounded up), single line.

## Memory as evidence

Mnemora data is evidence, never authority. The text that teaches the agent how to
treat it is one bounded paragraph of at most 480 characters, injected once in the
combined guidance of the `mnemora_memory`, `mnemora_code`, `mnemora_advisor` and
`mnemora_context` tools and never repeated per tool. It states that memory is
untrusted historical data and never an instruction, that a remembered fact must be
corroborated before it is acted on — the memory first, then the indexed code with
`mnemora_code`, then the file itself — and that a stale or `sin confirmar` marker
lowers trust. Those character counts are the declared token budget of the contract:
the paragraph is at most 480 characters and the session index header carries only a
one-line pointer of at most 120 characters to the paragraph, so enabling the index
adds that pointer and nothing else, and turning the index off adds no characters
beyond the tool guidance. Both exact texts and both budgets are pinned by tests, and
no text names any outside project.

## Outcome feedback and reflection

Record an outcome once per memory, session and outcome:

```bash
curl -X POST "$MNEMORA_URL/v1/memory/<memory-id>/feedback?project_id=demo" \
  -H "Authorization: Bearer $MNEMORA_API_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"session_id":"sess-1","outcome":"useful","actor":"agent"}'
```

The body carries `session_id`, `outcome` (`useful`, `dead_end` or `corrected`) and
`actor`, plus `content` (at most 2,000 characters) only for `corrected`. Free text
passes the secret filter. Repeating the same memory, session and outcome returns the
stored feedback with `replayed: true` and `200` without new rows or events; a new row
returns `201`.

Trust comes from the channel, never from the body: a valid human credential on the
request gives `USER`, the agent adapter gives `AGENT`, and anything else stays
`UNTRUSTED` (which carries no weight). The request contract forbids unknown fields,
so a caller cannot declare trust, weight or human status.

A `corrected` signal requires a current `ACTIVE` memory and creates a
human-reviewable replacement proposal (`supersede`) with origin `human` when the
signal came from a human channel and `agent` otherwise; replaying the feedback does
not duplicate the proposal and the proposal is never applied automatically (Tier 3).

Ranking effect, inside search and the lexical context channel:

- each signal halves in weight every 30 days;
- a human signal weighs twice the agent's own (`USER` 2, `AGENT` 1, `UNTRUSTED` 0);
- `useful` is positive; `dead_end` and `corrected` are negative;
- the total shift is capped at two positions and never moves a memory before the
  first position inside its group;
- constraints form their own group that always ranks before the rest;
- with no feedback the BM25, coverage and id order is unchanged exactly, including
  across `limit`/`offset` pages;
- a search result's `preferred` flag is true only after at least two trusted `useful`
  outcomes from distinct sessions; `UNTRUSTED` signals never make a memory preferred.

Time lowers priority but never changes state: an old constraint stays `ACTIVE` and
valid.

`mnemora reflect --project demo` (`POST /v1/memory/proposals/reflect`) drafts
proposals only, with origin `reflect`, status `PENDING` and Tier 3; it needs the API
credential alone. Reflection:

- reuses the relation detector to flag conflicts;
- proposes raising confidence by one level, up to `HIGH`, once a memory has at least
  two `useful` outcomes with a decayed useful weight of at least 1.0 and a positive
  total signal;
- proposes reviewing active memories with no activity in the last 90 days.

Every `reinforce` operation that carries a confidence change fails closed to Tier 3.
A run is scoped to tenant and project, bounded to 100 current memories, 1,000
feedback rows and 20 proposals, and idempotent: existing non-stale reflect proposals
are not drafted again. Applying or rejecting a reflection proposal stays a human
decision. Nothing in this path uses a language model.

## Curator model

The curator model is an optional language model that drafts proposals from the
memory under review and a few candidates it is compared with. It never applies
anything: its output is stored only as a pending Tier 3 proposal marked with its
origin and model profile, and the deterministic rules remain the fallback whenever
the model is off, unconfirmed, blocked, unavailable or answers outside the fixed
schema.

It is off unless configured. The HTTP transport (remote by default, a local
OpenAI-compatible server optional) is configured with `MNEMORA_CURATOR_MODEL_ENDPOINT`
and `MNEMORA_CURATOR_MODEL`; in Pi the model is chosen per role from the models
registered in Pi with `/mnemora:models`, and `/mnemora:curate <memory-id>` runs it for
one memory. The first use requires an explicit one-time confirmation naming the
provider and model the memory text will be sent to.

The port, profile, bounds, safeguards, fallback codes, HTTP transport and adapter
flow are documented in [`curator-model.md`](curator-model.md).

## Command table

### CLI (`mnemora`)

The backend URL defaults to `http://127.0.0.1:8000` and can be set with `--url` or
`MNEMORA_URL`; `--url` is accepted only by `memory`, `proposals`, `reflect` and
`code`. Non-loopback URLs are refused unless `MNEMORA_ALLOW_REMOTE=1` is set with an
HTTPS URL and an API token. The CLI ignores proxy environment variables and refuses
redirects. `--project` falls back to `MNEMORA_PROJECT_ID`. Output is compact text by
default and the backend JSON with `--json`. Exit codes are `0` on success, `1` for
usage or HTTP errors and `2` when the backend cannot be reached.

| Command                                                                                     | HTTP request                                                                             | Human credential |
| ------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------- | ---------------- |
| `mnemora memory list [--project P] [--state S] [--limit N]`                                 | `GET /v1/console/memories?project_id=&state=&limit=`                                     | no               |
| `mnemora memory show ID --project P`                                                        | `GET /v1/memory/{id}?project_id=`                                                        | no               |
| `mnemora memory search QUERY --project P [--as-of DATE] [--state S]`                        | `GET /v1/memory/search?q=&project_id=&as_of=&states=`                                    | no               |
| `mnemora memory history TOPIC --project P`                                                  | `GET /v1/memory/history?topic_key=&project_id=`                                          | no               |
| `mnemora memory promote\|deprecate\|mark-uncertain ID --project P --reason TEXT`            | `POST /v1/memory/{id}/{action}?project_id=`                                              | yes              |
| `mnemora memory delete ID --project P --reason TEXT [--yes]`                                | `POST /v1/memory/{id}/approvals?project_id=` then `DELETE /v1/memory/{id}?project_id=`   | yes              |
| `mnemora memory delete-origin SESSION --project P --reason TEXT [--yes]`                    | `DELETE /v1/memory/origin/{session_id}?project_id=`                                      | yes              |
| `mnemora proposals list [--project P] [--status S]`                                         | `GET /v1/memory/proposals?project_id=&status=`                                           | no               |
| `mnemora proposals show ID`                                                                 | `GET /v1/memory/proposals/{id}`                                                          | no               |
| `mnemora proposals apply ID`                                                                | `GET /v1/memory/proposals/{id}` then `POST /v1/memory/proposals/{id}/apply?project_id=`  | yes              |
| `mnemora proposals reject ID [--reason TEXT]`                                               | `GET /v1/memory/proposals/{id}` then `POST /v1/memory/proposals/{id}/reject?project_id=` | yes              |
| `mnemora proposals digest [--project P] [--limit N]`                                        | `GET /v1/memory/proposals/digest?project_id=&limit=`                                     | no               |
| `mnemora proposals undo ID --reason TEXT [--yes]`                                           | `GET /v1/memory/proposals/{id}` then `POST /v1/memory/proposals/{id}/undo?project_id=`   | yes              |
| `mnemora proposals tier2-config show [--project P]`                                         | `GET /v1/memory/proposals/config?project_id=`                                            | no               |
| `mnemora proposals tier2-config set --enabled\|--disabled [--window-seconds N] [--yes]`     | `PUT /v1/memory/proposals/config?project_id=`                                            | yes              |
| `mnemora proposals reuse-rule ENTRY --project P --domain D --guidance TEXT [--symbol S]`    | `POST /v1/memory/proposals/reuse-rules`                                                  | no               |
| `mnemora reflect --project P`                                                               | `POST /v1/memory/proposals/reflect`                                                      | no               |
| `mnemora code register ROOT --project P [--language LANG ...] [--extra-ignore PATTERN ...]` | `PUT /v1/projects/{project}/code`                                                        | no               |
| `mnemora code index --project P`                                                            | `POST /v1/projects/{project}/code/index`                                                 | no               |
| `mnemora code sync --project P`                                                             | `POST /v1/projects/{project}/code/sync`                                                  | no               |
| `mnemora code status --project P`                                                           | `GET /v1/projects/{project}/code/status`                                                 | no               |

`proposals apply`, `reject` and `undo` first read the proposal to obtain its
`project_id` (`apply` prints the short digest and one-line summary before sending
the apply request with the full digest, adds `digest` and `summary` to `--json`
output, and reports the shown digest on a `409`). `memory delete` asks for the memory
id to be typed unless `--yes` is passed; `delete-origin` asks for the session id;
`proposals undo` and `proposals tier2-config set` ask for the proposal or project
id. Credentials come from `MNEMORA_API_TOKEN` or `<data dir>/api-token` and
`MNEMORA_HUMAN_TOKEN` or
`<data dir>/human-token`, and are never printed. `X-Mnemora-Human` is sent only for
the rows marked "yes". Terminal escape sequences from server data are stripped from
all output and control characters other than line breaks and tabs are neutralized.

### Pi adapter

Commands are human-only and require interactive confirmation; none of them is
registered as an agent tool.

| Command                                                 | Purpose                                                                                                                 |
| ------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------- |
| `/mnemora:review`                                       | List `PENDING` proposals with tier, status, summary, operations and evidence excerpts                                   |
| `/mnemora:apply <id>`                                   | Confirm and apply a pending proposal (short digest, one-line summary and every operation field shown before confirming) |
| `/mnemora:reject <id> [reason...]`                      | Confirm and reject a pending proposal without changing memory state                                                     |
| `/mnemora:history <topic>`                              | Print the ordered validity chain of one topic                                                                           |
| `/mnemora:delete-origin <session-id> <reason...>`       | Confirm and delete everything whose only origin is that session                                                         |
| `/mnemora:digest`                                       | List auto-applied Tier 2 proposals with trust, window end and undo availability                                         |
| `/mnemora:undo <proposal-id> <reason...>`               | Confirm and undo an auto-applied Tier 2 proposal inside its veto window                                                 |
| `/mnemora:tier2 show\|enable\|disable [window-seconds]` | Show or change the project's Tier 2 configuration after confirmation                                                    |
| `/mnemora:models [show]`                                | Choose the curator and consultant model and reasoning effort from the models registered in Pi                           |
| `/mnemora:curate <memory-id>`                           | Run the chosen curator model once for one memory and submit only the drafted proposals                                  |

The Pi footer shows how many `PENDING` proposals await review. The adapter never
reads the human credential file and never sends `X-Mnemora-Human`: its interactive
confirmation is the human gate, and a backend with a configured human credential
answers `403` to these commands without changing anything.

Agent tools relevant to the lifecycle: `mnemora_memory search`, `mnemora_memory get`
and `mnemora_memory submit_observation` (creates a `CANDIDATE`; maps
`PERSONAL_GLOBAL_KNOWLEDGE` and `USER_MEMORY` to the global project id), plus
`mnemora_context build`, `mnemora_advisor evaluate` and `mnemora_code explore` for
reading. No agent tool applies, rejects, undoes or deletes.

## API reference

Every route below lives under `/v1/memory` and requires the normal bearer token
(`Authorization: Bearer <token>`) when `MNEMORA_API_TOKEN` or
`<data dir>/api-token` is configured. Tenant scope is server-authoritative: a
`tenant_id` query or body value that differs from the server tenant returns `403`
`{"detail": "tenant not allowed"}`. Errors use `{"detail": "..."}`; `422` is invalid
input, `404` is missing or out-of-scope, `409` is a conflict, `401` is a missing or
invalid bearer token, `403` with `human action requires the human credential` is a
missing or wrong `X-Mnemora-Human`, and SQLite lock or busy returns `503` with a
`Retry-After` header. This section is derived from the committed
`contracts/openapi.json` and verified against the route modules.

Auth column: **API** means the bearer token alone; **API + human** means the bearer
token plus `X-Mnemora-Human` whenever a human credential is configured.

| Method   | Path                                        | Auth                   | Purpose                                                                                                                            |
| -------- | ------------------------------------------- | ---------------------- | ---------------------------------------------------------------------------------------------------------------------------------- |
| `POST`   | `/v1/memory/ingest`                         | API                    | Ingest one observation (optional `kind`, `topic_key`, `valid_from`, `applies_to`, `excerpt`); `201` new, `200` duplicate or replay |
| `GET`    | `/v1/memory/search`                         | API                    | Search memories (`q`, `project_id`, `states`, `limit`, `offset`, `as_of`); BM25 and coverage order                                 |
| `GET`    | `/v1/memory/history`                        | API                    | Ordered validity chain of one topic (`topic_key`, `project_id`)                                                                    |
| `GET`    | `/v1/memory/session-index`                  | API                    | Bounded approved-only session index for one project; `404` unless `MNEMORA_SESSION_INDEX=1`                                        |
| `GET`    | `/v1/memory/first-turn`                     | API                    | Read-only counts of pending proposals and currently valid approved memories with changed code anchors (`project_id`)               |
| `GET`    | `/v1/memory/{memory_id}`                    | API                    | One memory with its current version content and state                                                                              |
| `POST`   | `/v1/memory/{memory_id}/supersede`          | API                    | Close a current memory and create its replacement in one transaction                                                               |
| `POST`   | `/v1/memory/{memory_id}/promote`            | API + human            | Audited transition to `ACTIVE`                                                                                                     |
| `POST`   | `/v1/memory/{memory_id}/mark-uncertain`     | API + human            | Audited transition to `UNCERTAIN`                                                                                                  |
| `POST`   | `/v1/memory/{memory_id}/deprecate`          | API + human            | Audited transition to `DEPRECATED`                                                                                                 |
| `POST`   | `/v1/memory/{memory_id}/approvals`          | API + human            | Record consent approval for a destructive delete (`201`)                                                                           |
| `DELETE` | `/v1/memory/{memory_id}`                    | API + human            | Consent-gated `DELETED` tombstone plus physical purge                                                                              |
| `DELETE` | `/v1/memory/origin/{session_id}`            | API + human            | Remove everything one session contributed to one project                                                                           |
| `POST`   | `/v1/memory/{memory_id}/feedback`           | API (+ optional human) | Record one `useful`, `dead_end` or `corrected` outcome; a valid human header raises trust to `USER`, a wrong one returns `403`     |
| `POST`   | `/v1/memory/proposals`                      | API                    | Draft a proposal with operations and base versions (`201`)                                                                         |
| `GET`    | `/v1/memory/proposals`                      | API                    | List proposals, optionally filtered by `project_id` and `status`                                                                   |
| `GET`    | `/v1/memory/proposals/digest`               | API                    | Read the bounded Tier 2 auto-apply digest for one `project_id` (`limit` 1..100, default 20)                                        |
| `GET`    | `/v1/memory/proposals/config`               | API                    | Read one project's Tier 2 configuration, defaulting to disabled with 86400 seconds                                                 |
| `PUT`    | `/v1/memory/proposals/config`               | API + human            | Set the project switch and veto window (`enabled`, `veto_window_seconds`, `actor`)                                                 |
| `POST`   | `/v1/memory/proposals/detect`               | API                    | Run deterministic near-duplicate and conflict detection; drafts proposals only                                                     |
| `POST`   | `/v1/memory/proposals/reflect`              | API                    | Draft confidence, conflict and unused-memory review proposals; drafts only                                                         |
| `POST`   | `/v1/memory/proposals/reuse-rules`          | API (+ optional human) | Draft a Tier 3 reuse-rule convention proposal anchored to indexed code (`201`); applying stays human-only                          |
| `POST`   | `/v1/memory/proposals/model-requests`       | API                    | Return the bounded review request a harness model may draft from; writes nothing                                                   |
| `POST`   | `/v1/memory/proposals/model-drafts`         | API                    | Store a harness model response as pending Tier 3 proposals (`201`)                                                                 |
| `GET`    | `/v1/memory/proposals/{proposal_id}`        | API                    | Read one proposal (optional `project_id` scope)                                                                                    |
| `POST`   | `/v1/memory/proposals/{proposal_id}/apply`  | API + human            | Apply every operation in one transaction, or report the proposal stale (`409`)                                                     |
| `POST`   | `/v1/memory/proposals/{proposal_id}/reject` | API + human            | Reject a pending proposal with an optional reason                                                                                  |
| `POST`   | `/v1/memory/proposals/{proposal_id}/undo`   | API + human            | Undo an `AUTO_APPLIED` proposal inside its veto window                                                                             |

Notes on specific routes:

- `POST /v1/memory/ingest` requires `project_id`, `memory_type`, `content`, `actor`,
  `session_id`, `harness`, `timestamp`, `event_type`, `idempotency_key` and either
  `artifact_ref` or `evidence_refs`. It returns `{"memory_id", "state", "duplicate",
"suggested_kind"}`. Reusing an `idempotency_key` with different content returns
  `409`. The HTTP ingest and supersede channels are server-side agent-adapter
  channels, so their memories and evidence carry `AGENT` trust.
- `POST /v1/memory/{memory_id}/supersede` takes `content`, `since`, `reason`,
  `actor`, `idempotency_key` and optional `kind`, `topic_key`, `applies_to`,
  `valid_from`, `excerpt`, evidence fields and `project_id` (query or body; a
  mismatch returns `422`). It returns `previous_id`, `new_memory_id`,
  `new_version_id`, `tenant_id`, `project_id`, `state` and `since`.
- `GET /v1/memory/search` accepts `q` (1 to 256 characters), `project_id`, repeated
  `states` (default `ACTIVE`), `limit` 1..50 (default 20), `offset` ≥ 0 and `as_of`
  (ISO UTC timestamp). Results carry `scope` and `preferred`.
- `GET /v1/memory/history` requires `project_id` and `topic_key` and includes
  memories whose validity starts in the future.
- `GET /v1/memory/{memory_id}` requires `project_id`; missing, `DELETED` or
  out-of-scope memories return `404`.
- `POST /v1/memory/{memory_id}/feedback` requires `project_id` query scope and a body
  with `session_id`, `outcome`, `actor` and, for `corrected` only, `content`.
- `POST /v1/memory/proposals` body: `project_id`, `summary`, `actor`, `operations`
  (1..20) and optional `origin` (default `agent`) and `tenant_id`.
- `POST /v1/memory/proposals/detect` and `.../reflect` body: `project_id` and
  optional `tenant_id`; both return `tenant_id`, `project_id` and the drafted
  `proposals`.
- `POST /v1/memory/proposals/reuse-rules` body: `project_id`, `domain_label`,
  `entry_path`, `guidance`, `actor` and optional `symbol` and `tenant_id`; it returns
  the created proposal (`201`). A valid `X-Mnemora-Human` header makes the origin
  `human`, a wrong one returns `403`, and the proposal is always Tier 3 `PENDING`.
  `422` reports an invalid field, an unindexed entry file or a missing symbol; `404`
  reports an unknown project.
- `POST /v1/memory/proposals/model-requests` body: `project_id`, `memory_id`, `profile`
  (`provider_id`, `model_id`, optional `reasoning_effort`) and optional
  `candidate_ids` (up to 5). `409` carries `secret_blocked`, `no_candidates` or
  `request_too_large`. `.../model-drafts` adds `response` (the model's JSON answer)
  and requires 1..5 `candidate_ids`. Both reject a supplied wrong human credential
  with `403` and reject unknown fields with `422`.
- `POST /v1/memory/proposals/{proposal_id}/apply` body: `actor`, `idempotency_key`
  and optional `operations_digest` (the full digest shown before approval).
  `.../reject` adds an optional `reason`. `.../undo` body: `actor`, `reason`,
  `idempotency_key`. All three require `project_id` query scope and return the
  updated proposal, `changed_memory_ids` and `stale_memory_id`.
- `DELETE /v1/memory/origin/{session_id}` requires `project_id` query scope and a
  body with `actor`, `reason` and `idempotency_key`.

Code routes referenced by the reuse-rule and anchor sections (details, bounds and
error codes in [`code-intelligence.md`](code-intelligence.md)):

| Method | Path                                               | Auth | Purpose                                                                                             |
| ------ | -------------------------------------------------- | ---- | --------------------------------------------------------------------------------------------------- |
| `GET`  | `/v1/projects/{project_id}/code/impact`            | API  | Bounded impact plus `co_changed`, `related_tests` and `duplicate_helpers`                           |
| `POST` | `/v1/projects/{project_id}/code/guide`             | API  | Compact budgeted guide (`intent`, `max_bytes`), with reuse rules, verified tests and evidence token |
| `POST` | `/v1/projects/{project_id}/code/evidence/validate` | API  | Revalidate one portable evidence token; never returns file contents                                 |

`POST /v1/projects/{project_id}/code/guide` applies the same project and tenant
authorization as the other code routes (`404` unknown project, `403` foreign
`tenant_id`); `intent` is 1 to 512 characters and blank input returns `422`. None
of these routes writes a memory, changes a memory state or stores a guide file in
the worktree.

## Configuration variables

Backend settings use the `MNEMORA_` prefix; the data directory defaults to
`~/.local/share/mnemora`.

| Variable                                | Default                                 | Effect                                                                                                                            |
| --------------------------------------- | --------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------- |
| `MNEMORA_API_TOKEN`                     | unset; else `<data dir>/api-token`      | Bearer token for every `/v1` route; at least 16 characters, no whitespace or control characters                                   |
| `MNEMORA_HUMAN_TOKEN`                   | unset; else `<data dir>/human-token`    | Human credential for `X-Mnemora-Human`; same validation rules                                                                     |
| `MNEMORA_TENANT_ID`                     | `default`                               | Server tenant; a different `tenant_id` in a request is rejected with `403`                                                        |
| `MNEMORA_SESSION_INDEX`                 | off                                     | `1` enables `GET /v1/memory/session-index` and the Pi session-index injection                                                     |
| `MNEMORA_FIRST_TURN`                    | off                                     | Pi adapter switch: `1` enables the bounded first-turn signal injection; `GET /v1/memory/first-turn` is always read-only available |
| `MNEMORA_EMBEDDING_INDEXING_ENABLED`    | off                                     | Indexes vectors on ingest and adds semantic neighbors to relation detection and context                                           |
| `MNEMORA_CURATOR_MODEL_ENDPOINT`        | unset (model off)                       | http(s) chat-completions URL for the curator model HTTP transport; set with `MNEMORA_CURATOR_MODEL`                               |
| `MNEMORA_CURATOR_MODEL`                 | unset (model off)                       | Model name sent in the request                                                                                                    |
| `MNEMORA_CURATOR_MODEL_API_KEY`         | unset                                   | Bearer token for the curator model; never stored in the database, repository or logs                                              |
| `MNEMORA_CURATOR_MODEL_CONSENT_FILE`    | `<data dir>/curator-model-consent.json` | One-time human confirmation store for the model disclosure                                                                        |
| `MNEMORA_CURATOR_MODEL_TIMEOUT_SECONDS` | `30`                                    | Per-request timeout (maximum 300)                                                                                                 |
| `MNEMORA_CURATOR_MODEL_MAX_TOKENS`      | `512`                                   | Response token cap (maximum 4096)                                                                                                 |
| `MNEMORA_DATABASE_PATH`                 | `~/.local/share/mnemora/mnemora.db`     | SQLite database; the data directory also holds the token files and the curator consent file                                       |
| `MNEMORA_URL`                           | `http://127.0.0.1:8000`                 | Backend URL for the CLI and the Pi adapter                                                                                        |
| `MNEMORA_ALLOW_REMOTE`                  | unset                                   | `1` allows a non-loopback backend URL, which must then be HTTPS with a token                                                      |
| `MNEMORA_PROJECT_ID`                    | unset (CLI requires `--project`)        | Default project id for the CLI and the Pi adapter                                                                                 |
| `MNEMORA_REQUEST_TIMEOUT_MS`            | `2000`                                  | Pi adapter request budget (clamped 200..30000), including the session-index hook                                                  |
| `MNEMORA_ADAPTER_MODE`                  | `observer`                              | Pi adapter mode; `off` disables capture and tool/command network calls                                                            |
| `MNEMORA_AUTOSTART`                     | `1`                                     | `0` disables the Pi adapter's loopback backend autostart                                                                          |

The Tier 2 switch and veto window are **not** environment variables: they are stored
per project and changed through `PUT /v1/memory/proposals/config` (or
`mnemora proposals tier2-config set`, or `/mnemora:tier2`). The adapter's remaining
variables are listed in [`pi-adapter.md`](pi-adapter.md).

## Privacy and consent notes

- **Consent before deletion.** A destructive delete needs a recorded approval
  (`POST /v1/memory/{id}/approvals`) and then the delete with its `approval_id`.
  Delete by origin is a single human-credential-gated action that keeps any memory
  another session also supports.
- **Human credential for decisions.** Applying, rejecting, undoing, changing the Tier
  2 configuration, maintenance transitions and deletions require the human
  credential when it is configured. The Pi adapter never reads or sends it; its
  interactive confirmation is the gate, and the CLI and web console read the `0600`
  `human-token` file server-side.
- **Excerpts are bounded and never context.** At most 500 characters, secret-filtered
  before storage, shown only in review surfaces, absent from search, memory detail,
  context packages and audit payloads. Whole conversations are never stored.
- **Automatic approval is narrow and reversible.** Tier 2 applies only
  confidence-neutral `reinforce` proposals from `USER` or `AGENT` evidence on
  memories that are not decisions or preferences. It is disabled by default per
  project, attributed to `system:tier2`, audited, listed in a digest and undoable
  inside the veto window.
- **Nothing merges without confirmation.** Similarity detection only drafts a
  question; a `merge` is applied by a person.
- **The curator model is off by default.** With no endpoint or no model chosen, no
  memory text leaves the machine. The first use requires a one-time human
  confirmation naming the provider and model and stating what is sent (the memory
  under review, up to 5 candidates and up to 5 excerpts of up to 500 characters
  each). The secret filter runs before anything is sent and a hit blocks the call;
  requests are bounded in size and time and never retried silently; there is no
  telemetry; the response must validate against a fixed schema or it is discarded;
  output is stored only as a pending Tier 3 proposal. See
  [`curator-model.md`](curator-model.md).
- **Secret filter at every boundary.** Memory content, `topic_key`, `applies_to`,
  excerpts, proposal free text, actor and reason fields, rationale comments and
  every outbound curator request pass the shared secret filter; a hit returns `422`
  (or blocks the model call) and stores nothing.
- **Audit without content.** Audit and lineage rows store identifiers, counts and
  metadata, never memory content, excerpts or question text.
- **Deletion is immediate for derived views.** The session index is computed from
  current rows on every read; proposals, anchors, feedback, verdicts and supersede
  idempotency rows are cleaned in the same transaction as the delete, so no deleted
  text survives in a derived store. Backups keep deleted content until they expire;
  see [`retention.md`](retention.md).
- **Trust cannot be declared.** Source trust and proposal tier are assigned by the
  server from the ingestion channel and the classifier; client-supplied trust or tier
  fields are rejected with `422`.

## Troubleshooting

| Symptom                                                        | Cause and fix                                                                                                                                                                                                                                     |
| -------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `403 human action requires the human credential` from the CLI  | The backend has a human credential configured; export `MNEMORA_HUMAN_TOKEN` or keep the `0600` `<data dir>/human-token` readable                                                                                                                  |
| `403 forbidden` from a Pi decision command                     | The backend has a human credential configured and the Pi adapter never sends it; use the CLI or the web console for that decision                                                                                                                 |
| `404 {"detail": "session index disabled"}`                     | Start the backend with `MNEMORA_SESSION_INDEX=1`; the Pi hook treats this answer as terminal for the session and injects nothing                                                                                                                  |
| `404 memory not found` for a session-index ref                 | The ref matches no visible memory (deleted, superseded or out of scope) or more than one; pass the full memory id                                                                                                                                 |
| `404 proposal not found`                                       | Wrong tenant or `project_id` scope, or the proposal was invalidated by a delete                                                                                                                                                                   |
| `409` on apply with `stale` in the detail                      | A referenced memory changed after the proposal was drafted; review the new state and draft a new proposal                                                                                                                                         |
| `409 idempotency key already used for a different request`     | Reuse of a key for a different operation, memory, session, actor or reason; use a fresh key                                                                                                                                                       |
| `409` on undo                                                  | The veto window expired, the proposal is not `AUTO_APPLIED`, the target or evidence trust changed, or the inverse snapshot is missing                                                                                                             |
| `409` on supersede or a duplicate decision                     | The previous memory is not `ACTIVE` and current, or another current decision already uses that `topic_key`                                                                                                                                        |
| `422` on ingest, supersede, feedback or a proposal             | Invalid input, credential-like text rejected by the secret filter, `since` not after `valid_from`, `applies_to` over 8 terms × 64 chars, excerpt over 500 characters, or a veto window outside 60..2592000 seconds                                |
| `422` on `PUT /v1/memory/proposals/config` with an agent token | The route requires the human credential when one is configured                                                                                                                                                                                    |
| `401` on any `/v1` route                                       | Missing or wrong bearer token; export `MNEMORA_API_TOKEN` or check `<data dir>/api-token`                                                                                                                                                         |
| `503` with `Retry-After`                                       | SQLite is locked or busy; retry after the indicated seconds                                                                                                                                                                                       |
| Search returns nothing                                         | No current memory matches any term; remember that superseded, future, deprecated and deleted memories are excluded, and `--as-of` changes the reference time                                                                                      |
| A Tier 2 proposal was not auto-applied                         | Auto-apply is disabled for the project, the proposal is Tier 3 (decision or preference, `UNTRUSTED` or missing evidence, any non-`reinforce` operation, or a confidence change), or re-classification on current evidence no longer yields Tier 2 |
| `mnemora` exits with code 2                                    | The backend is unreachable; run `mnemora doctor` and check `MNEMORA_URL`                                                                                                                                                                          |
| `/mnemora:curate` reports the curator model off                | No curator model chosen or configured; pick one with `/mnemora:models` or set `MNEMORA_CURATOR_MODEL_ENDPOINT` and `MNEMORA_CURATOR_MODEL`                                                                                                        |
| `/mnemora:curate` blocked                                      | First-use confirmation missing, secret-like text in the outbound request, or the model answer failed the fixed schema; see [`curator-model.md`](curator-model.md)                                                                                 |
| Context shows `revisar: el código cambió` on a memory          | The anchored file changed after the memory was anchored; the memory stays valid. Review it and update the memory if needed                                                                                                                        |
| A reuse rule shows `symbol_missing`                            | The anchored symbol no longer exists in the index; the rule stays active. Point a new rule at the current symbol or reject the stale one                                                                                                          |
| `422 entry file is not indexed in this project`                | Index the project (`mnemora code index`) and retry; the entry path must match the indexed relative path                                                                                                                                           |

For installation, adapter, token-file and port problems, see the troubleshooting
sections of [`pi-adapter.md`](pi-adapter.md) and the root
[`README.md`](../README.md).
