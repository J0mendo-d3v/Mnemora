# Token economy: spending ledger and reason codes

Mnemora spends tokens only when it can say why: every injection of text into an
agent and every model call declares a reason code from a closed registry, the
feature that requests it and how much it expects to cost. The spending ledger
records what was spent so the person can read it, and later features (the
Consultant daily cap, value measures, the digest) are built on that record.
Nothing in this document depends on a network call: the backend records and
reports locally and never calls out to report a spend.

## What the ledger records

Migration `0023_spend_ledger.sql` creates two tables, both scoped by
`tenant_id` and `project_id`:

- `spend_ledger`: one row per spend, keyed by `(tenant_id, project_id,
entry_id)`. Columns: `session_id`, `source`, `feature`, `reason_code`,
  `estimated_tokens`, `actual_tokens` (nullable), `used` (nullable boolean),
  `created_at`. There is **no content text column**: the ledger stores sizes and
  identifiers only.
- `spend_refusals`: one row per refused request that carried an unknown reason
  code, with the sanitized code identifier and a timestamp. The rejected
  payload is never stored.

`created_at` uses the same canonical fixed-width UTC ISO text as the capture
journal (`YYYY-MM-DDTHH:MM:SS.ffffff+00:00`), enforced with `CHECK` constraints,
and the table carries indexes on `(tenant_id, project_id, created_at)` and
`(tenant_id, project_id, session_id)`. The ledger is operational telemetry, not
audit evidence: it has **no append-only triggers**, so delete-by-origin and a
future project purge can remove rows.

`source` is a closed set: `injection` (text Mnemora puts into the agent),
`tool_result` (what a Mnemora tool returns to the agent), `curator_model` and
`consultant`.

## Reason-code registry

The registry of reason codes is closed and versioned in code
(`mnemora.spend.registry`, version `1`). The initial codes are:

| Code                     | Meaning                                       |
| ------------------------ | --------------------------------------------- |
| `session_start_index`    | the session index injected at session start   |
| `post_compaction_reshow` | an injected block re-shown after a compaction |
| `first_turn_signal`      | the bounded first-turn signal                 |
| `tool_search`            | a Mnemora search tool result                  |
| `tool_guide`             | a Mnemora code-guide tool result              |
| `tool_context`           | a Mnemora context tool result                 |
| `curator_draft`          | an optional curator model draft call          |
| `explicit_user_request`  | an action a person asked for                  |

A request that declares a code outside this list is refused: the HTTP route
returns `422` and the refusal is counted in `spend_refusals`, leaving the
ledger unchanged. The refusal row stores only a sanitized identifier that must
match `[A-Za-z0-9._:-]{1,32}` as a full match; any other unknown code is
recorded as `invalid_reason_code`, so a code carrying a line feed or characters
outside the allowed set can never fail the insert. The tenant and project of
entry are checked before any refusal row is written, and one request writes at
most `MAX_SUMMARY_REFUSAL_CODES` refusal rows (repeated codes are counted once).
The registry version is reported in every summary so a reader knows which
closed list applied.

## Estimation

Until a harness reports real usage per call, token sizes are estimated from
characters with one documented ratio: `CHARS_PER_TOKEN = 4`, rounded up so any
non-empty text costs at least one token. Every response that carries estimated
figures labels them with `estimate` (`label: "estimate"`, `method:
"characters_divided_by_ratio"`, `chars_per_token: 4`). Estimated and real token
totals are kept separate, and a summary reports `estimated_only: true` when no
row in the window carries real usage. Estimated figures are never presented as a
measured saving of tokens or of answer quality.

## HTTP API

Both routes use the same access model as the rest of `/v1`: when
`MNEMORA_API_TOKEN` is configured they require `Authorization: Bearer <token>`,
and `tenant_id` is server-authoritative (a different value returns `403`
`{"detail": "tenant not allowed"}`). Errors are sanitized `422` entries, SQLite
busy returns `503` with `Retry-After: 1`, and unexpected failures return the
generic `500` body.

### `POST /v1/spend`

Appends one idempotent batch for a single tenant and project. The body has
`project_id` and `entries` with 1 to 50 entries; each entry carries `entry_id`,
`session_id`, `source`, `feature`, `reason_code`, `characters`, and optional
`tenant_id`, `project_id`, `actual_tokens`, `used` and `created_at`. A batch is
limited to 64 KiB serialized by the streaming body-limit middleware: a body of
exactly 64 KiB is parsed, one byte more returns `413` before routing.

The append is idempotent per client entry id `(tenant_id, project_id,
entry_id)`: resending a retried adapter batch is a no-op counted in
`duplicates` and leaves stored rows unchanged, and resending an existing
`entry_id` with different content keeps the first stored row. An unknown
`reason_code` refuses the whole batch with `422` (`entries.<n>.reason_code:
unknown reason code`), records the refusal and writes nothing to the ledger,
even when the batch also carries entries that would have been accepted. A
SQLite lock during the append returns `503` with `Retry-After: 1` and writes
nothing.

```json
{
  "project_id": "proj-example",
  "entries": [
    {
      "entry_id": "entry-1",
      "session_id": "sess-example",
      "source": "injection",
      "feature": "session_index",
      "reason_code": "session_start_index",
      "characters": 400,
      "created_at": "2026-02-03T12:00:00+00:00"
    }
  ]
}
```

Response: `{"accepted": 1, "duplicates": 0}`.

### `GET /v1/spend/summary`

Returns bounded aggregates by source, by day and by reason code for one project
and time window. Query parameters: `project_id` (required), `since` and `until`
(timezone-aware UTC datetimes; the window must be at most 7 days long, and a
`until` so early that subtracting `days` underflows the calendar returns `422`)
or `days` (1 to 7, default 7, used when `since` or `until` is omitted). The
response repeats the window bounds, the `registry_version`, the `estimate` label
and ratio, `estimated_only`, separate `estimated_tokens` and `actual_tokens`
totals, the bounded groups, `days_total`/`days_truncated`,
`reason_codes_truncated`, and the refusal count plus bounded `refusals.by_code`
with `codes_total` and `truncated`. `by_day` keeps at most
`MAX_SUMMARY_DAY_BUCKETS` days and `by_reason_code` at most
`MAX_SUMMARY_REASON_CODES` codes, each with a truncation flag that is true only
when a bucket was dropped.

The response stays under its declared budget: **at most 2048 bytes** of
canonical compact JSON, which at the documented ratio is at most **512
estimated tokens**. `MAX_SUMMARY_BYTES` and `MAX_SUMMARY_ESTIMATED_TOKENS` in
`mnemora.spend.models` are pinned by a test that seeds the worst case (every
source, day and code with large totals) and fails when the budget is exceeded.

## CLI

```bash
mnemora spend --project demo --days 7
mnemora spend --project demo --json
```

The command resolves `--project` from `MNEMORA_PROJECT_ID` when omitted, uses
the same token and URL handling as the other HTTP commands (local token file or
`MNEMORA_API_TOKEN`, loopback-first URL policy), sanitizes terminal output and
prints the estimate label next to the totals. It needs no human credential.

## Purge and retention

The ledger carries no content text, but its rows are purged with their origin:

- **Delete by origin** (`DELETE /v1/memory/origin/{session_id}?project_id=`)
  deletes the ledger rows of `(tenant, project, session)` inside the same
  Curator transaction that purges that session's memories. The count of removed
  ledger rows is recorded only in the `memory.delete_by_origin` audit payload
  (`removed_spend_rows`) and in the stored idempotency result JSON; the public
  response schema and `OriginDeleteResult` are unchanged. A replay is idempotent
  and does not re-delete, and a rejected call (missing consent, missing or wrong
  credential) leaves the ledger untouched.
- **Project purge helper** (`purge_for_project` in the repository and service)
  deletes every ledger row and every refusal row of `(tenant, project)` with
  identical scoping in one savepoint, and is tested directly, but it is **not
  wired**: the repository has no project deletion path yet, so nothing calls it.
  Delete by origin leaves `spend_refusals` untouched because a refusal row
  carries no session.
- **Capture journal**: `capture_*` tables stay append-only and have no purge;
  that gap is tracked separately as B26. This ledger deliberately does not
  mirror capture's append-only triggers.

## Adapter reporting

The Pi adapter reports the spending it causes through the same routes, and only
sizes and identifiers ever leave the machine: no injected text, no prompt, no
memory content and no model answer. Each report carries the source, the feature,
a reason code from the closed registry, the character count, the session id and
a timestamp; real tokens are added only when the harness reports usage.

What is reported (registry version 1):

| Event                                                        | Source          | Feature         | Reason code              |
| ------------------------------------------------------------ | --------------- | --------------- | ------------------------ |
| Session index injected at session start                      | `injection`     | `session_index` | `session_start_index`    |
| Session index re-shown after compaction with changed content | `injection`     | `session_index` | `post_compaction_reshow` |
| First-turn signal injected at session start or re-shown      | `injection`     | `first_turn`    | `first_turn_signal`      |
| Curator model draft call                                     | `curator_model` | `curator`       | `curator_draft`          |

A compaction re-show whose rendered text is identical to what the session
already received is suppressed and reports nothing: no row is written because no
tokens were spent.

Reporting is fail-open in every path: an unreachable, slow, busy (`503`) or
refusing backend never blocks a hook or a command, never surfaces an error to the
agent and never changes an injected message. The adapter batches up to 50 entries
per request (inside the 64 KiB batch budget), keeps a bounded drop-oldest queue,
reuses the entry ids of a retried batch so the backend counts a resend as a
duplicate instead of double counting, and opens a circuit breaker after repeated
unavailable responses. Pending entries are flushed on the periodic flush and
within the shutdown deadline. A flush owns its deadline: it keeps draining until
every queued entry is sent or kept for a later retry, a retryable failure stops
the drain, or its own deadline expires. That holds for a queue larger than one
batch of 50, for entries reported mid-drain, and when the flush starts by
joining a drain already running under a shorter deadline, so a shutdown or
periodic flush never returns with entries still queued behind a shorter drain.
When the adapter is off, or an entry carries an unknown reason code or an
invalid session id or feature, nothing is sent.

`used` is recorded only when it is actually known, and the backend field stays
an optional boolean: an absent value means "not known", never "false". The
session index injection (and its compaction re-show) sets `used: true` because
the message is delivered into the turn. The curator model call leaves `used`
unset: its output is a draft proposal whose acceptance is decided later by a
person, so use is not known when the spend is reported. Injection sites that do
not know whether the content was used leave it unset as well.

## Inject only on change and stable content

Passive injections spend tokens whether or not the agent reads them, so an
injected block is sent only when it changes and its bytes are stable enough for
a provider cache to reuse. Both rules are applied to the session index
(`docs/pi-adapter.md`, "Session index injection").

**Inject only on change.** The session index is injected once per session and
again only after a compaction whose index text actually changed. The same
rendered bytes are never injected twice in the same session: a compaction
re-show with unchanged content is skipped and writes no ledger row. A change
between two turns without a compaction is not fetched, so it costs nothing.

**Stable content.** The injected block has a stable prefix: a fixed one-line
pointer to the memory-as-evidence contract, fixed block markers and no timestamp
or counter added by the adapter. Ordering and the id-derived short references
come from the server projection and are never re-sorted, so the same index
produces the same bytes on every render and at any time, and a change in the
bytes is a change in meaning.

**Declared budget.** One injected session index message is at most **1,500
characters** and at most **375 estimated tokens** (`CHARS_PER_TOKEN = 4`, rounded
up, derived from the character ceiling). Both figures are pinned by tests that
fail when the budget is exceeded, and the token figure is an estimate, never a
measured count.

**First-turn signal.** The bounded first-turn signal follows the same rules: it
is injected once per session and again after a compaction only when its line
changed, it carries counts only (never proposal or memory text), and one
injected line is at most **160 characters** and at most **40 estimated tokens**
(`CHARS_PER_TOKEN = 4`, rounded up). Both figures are pinned by tests that fail
when the budget is exceeded (`docs/pi-adapter.md`, "First-turn signal").

## Not built yet

The gate that refuses unjustified model calls, value measures (injected tokens
against use, cost per accepted decision) and the digest are later work; the
registry and the ledger come first so those features can be calibrated with
real data. Model calls are not refused by this work unit.
