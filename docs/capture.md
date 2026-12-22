# Mnemora - Capture Journal (Phase 5)

The capture journal stores structured lifecycle observations sent by the Pi
adapter (S6, S7; D3, D4). It is a write-only journal for adapter events plus a
read-only snapshot projection: the journal never writes memories, code index
rows, advisor verdicts, or the original transcript.

## Event model

Every event identifies `tenant_id`, `project_id`, `session_id`, `source`,
`seq`, `event_type`, `occurred_at` (timezone-aware, normalized to UTC),
`harness`, `actor`, and optional `tool_name`, `outcome`, `duration_ms`,
`path_refs`, `counts`, and `evidence_ref`. Events carry metadata only; there is
no free-text prompt, output, or reasoning field. Accepted event types are
`SESSION_STARTED`, `TOOL_EXECUTED`, `TOOL_FAILED`, `FILE_CHANGED`,
`SESSION_COMPACTED`, and `SESSION_ENDED`.

Timestamps must be timezone-aware; naive values and values whose UTC
conversion overflows the datetime range are rejected with a typed validation
error (`422` at the API boundary).

## Limits

- Batch: 1 to 100 events and at most 256 KiB serialized.
- Event: at most 4 KiB serialized, up to 20 `path_refs`, up to 10 `counts`
  keys, `duration_ms` at most 86,400,000.
- Identifiers: `session_id` up to 128 characters, `source` up to 32,
  `harness` and `actor` up to 64. Path references must stay relative.

## Redaction rules

Redaction and identifier checks use the single generated rule catalog in
`contracts/secret-rules.json`, rendered into the Python and TypeScript modules
by `tools/secret-catalog/generate.py`;
`python tools/secret-catalog/generate.py --check` fails when a generated file is
missing or stale. The same catalog is shared with context scrubbing and
ingestion sanitization, and rules run on raw text and on its NFKC-normalized
form.

Event payload fields (`tool_name`, `path_refs`, `evidence_ref`, and `counts`
keys) are redacted: the catalog covers whole PEM private-key blocks, AWS access
key ids, OpenAI, GitHub (classic and fine-grained), GitLab, Google API and
Slack tokens, JWTs, bearer credentials, URL credentials, and
password/secret/token assignments (including JSON-quoted keys and `contraseña`).
Matches become `[REDACTED]` and the count is stored on the event row.

## Identifier rules

`actor`, `harness`, `session_id`, and `source` are stored verbatim by alphabet
but are rejected with a validation error (`422` later) when the value matches
any catalog rule in raw or NFKC-normalized form; the same check runs on
`session_id` and `harness` in session state and on `source` in sequence
reports. No extra length, digit, or entropy heuristic is applied. Ordinary
identifiers such as a plain UUID (36 characters with dashes), ULID-like
26-character ids, KSUID-like 27-character ids, and a 40-character hexadecimal
run that does not match a credential pattern are accepted.

`source` matches `^[A-Za-z0-9._:-]{1,32}$`. The Pi adapter names its source
`pi-adapter.<run-nonce>` with an optional `e<epoch>` suffix
(`pi-adapter.<run-nonce>e<epoch>`), where the nonce is 8 lowercase hex
characters generated once per adapter instance and the epoch increments when
that instance evicts a session sequence counter. The source never needs a
special backend rule: it is the caller's way of keeping the
`(session_id, source, seq)` idempotency key unique across adapter restarts and
counter evictions.

## Idempotency and watermarks

A batch append is idempotent by `(tenant_id, project_id, session_id, source,
seq)`: resending an event is counted as a duplicate and leaves stored rows and
redaction counts unchanged. Each `(session, source)` keeps a watermark with
`last_seq` and `last_contiguous_seq`. The contiguous prefix advances only when
the next expected sequence arrives and then extends through already stored
later sequences using primary-key lookups; gaps and out-of-order arrivals leave
the prefix unchanged until the gap is filled. Ingest is atomic per batch.

## Snapshot

`GET /v1/capture/sessions/{session_id}/snapshot` returns a deterministic
compact snapshot with an `algorithm_version` and sha256 `snapshot_hash` over
canonical JSON. The hash is independent of arrival order. All snapshot reads
run inside one deferred read transaction so session, event counts, tool counts,
modified file paths, watermarks, and pending advisor verdict counts are
mutually consistent under a concurrent writer.

The projection uses SQL aggregation and never loads every event row into
memory. It reports event counts, top 10 `tool_counts` and `tool_failure_counts`,
up to 50 sorted `modified_files` plus `modified_files_total`, compaction count,
and up to the top 20 `last_seq_by_source` entries ranked by `last_seq`
descending then source name, plus `sources_total` and `sources_truncated`.

## HTTP API

All `/v1/capture` routes use the same access model as the rest of `/v1`:
when `MNEMORA_API_TOKEN` is configured they require
`Authorization: Bearer <token>` (`401` with `WWW-Authenticate: Bearer`
otherwise); `tenant_id` is optional and server-authoritative, so a
caller-supplied value different from the server tenant returns `403`
`{"detail": "tenant not allowed"}`. Errors always use `{"detail": "..."}`,
invalid input returns `422` with sanitized `field: <constraint code>` entries
(for example `events.0.session_id: string_too_long`) sourced from the
validation error type and the model-field allow-list; multiple errors on the
same field are listed, at most 10 entries are returned, and rejected input
values are never echoed. SQLite lock/busy returns `503` with `Retry-After: 1`,
and unexpected failures return the generic `500` body
`{"detail": "internal error"}`. Capture requests never write memory, code,
embedding or advisor tables.

### `POST /v1/capture/events`

Appends one idempotent, redacted batch for a single tenant and project. The
request body has `project_id` and `events` with 1 to 100 events; each event
carries the domain fields `session_id`, `source`, `seq`, `event_type`,
`occurred_at`, `harness`, `actor`, and optional `tenant_id`, `project_id`,
`tool_name`, `outcome`, `duration_ms`, `path_refs`, `counts` and
`evidence_ref`. Optional event scope fields must match the request scope.
Each event is limited to 4 KiB serialized, up to 20 `path_refs`, up to 10
`counts` keys and `duration_ms` at most 86,400,000. The serialized request body
is limited to 256 KiB by a streaming ASGI middleware that runs before routing
and authentication: a declared `Content-Length` over the limit returns `413`
without reading the body, and chunked or body-length-mismatched payloads are
counted as they stream and aborted once the running total exceeds the limit.
Falling back to counting bytes for a malformed `Content-Length` is the direct
ASGI-middleware behavior; behind uvicorn, a malformed or lying `Content-Length`
(or an HTTP/1.0 request without a length) is rejected at the HTTP framing layer
with `400` or a closed connection before the middleware runs. In every case
nothing from such a request is ingested. If the client
disconnects before the body completes, the partial body is discarded and the
downstream app is not called with a truncated request.

The response reports `accepted`, `duplicates`, `redactions`, per-session and
per-source `watermarks` (`last_seq` and `last_contiguous_seq`), and `gaps` /
`out_of_order` reports. Resending the same `(session_id, source, seq)` is a
no-op counted in `duplicates`; a batch where every event is a duplicate still
returns `200` with `accepted: 0`.

Request example:

```json
{
  "project_id": "proj-example",
  "events": [
    {
      "session_id": "sess-example",
      "source": "pi",
      "seq": 0,
      "event_type": "SESSION_STARTED",
      "occurred_at": "2026-02-03T12:00:00+00:00",
      "harness": "pi",
      "actor": "developer"
    },
    {
      "session_id": "sess-example",
      "source": "pi",
      "seq": 1,
      "event_type": "TOOL_EXECUTED",
      "occurred_at": "2026-02-03T12:00:05+00:00",
      "harness": "pi",
      "actor": "developer",
      "tool_name": "read",
      "outcome": "OK",
      "duration_ms": 12,
      "path_refs": ["src/example.py"],
      "counts": { "files": 1 }
    }
  ]
}
```

Response example:

```json
{
  "accepted": 2,
  "duplicates": 0,
  "redactions": 0,
  "watermarks": [
    {
      "session_id": "sess-example",
      "source": "pi",
      "last_seq": 1,
      "last_contiguous_seq": 1
    }
  ],
  "gaps": [],
  "out_of_order": []
}
```

Status codes: `200` accepted or fully duplicate batch, `401` missing or
invalid bearer token, `403` foreign tenant, `413` body over 256 KiB (checked
before authentication), `422` invalid event, path, field or limit, `500`
generic internal error, `503` storage busy or locked.

### `GET /v1/capture/sessions`

Lists capture sessions of one project newest activity first. Query parameters:
`project_id` (required), `limit` (1 to 100, default 20) and `offset` (0 to
10,000, default 0). Each result has `tenant_id`, `project_id`, `session_id`,
`harness`, `first_seen_at`, `last_seen_at`, `ended_at` and `event_count`.

```json
{
  "project_id": "proj-example",
  "limit": 20,
  "offset": 0,
  "results": [
    {
      "tenant_id": "default",
      "project_id": "proj-example",
      "session_id": "sess-example",
      "harness": "pi",
      "first_seen_at": "2026-02-03T12:00:00+00:00",
      "last_seen_at": "2026-02-03T12:00:05+00:00",
      "ended_at": null,
      "event_count": 2
    }
  ]
}
```

Status codes: `200` listing, `401`, `403`, `422` invalid query, `500`, `503`.

### `GET /v1/capture/sessions/{session_id}/snapshot`

Returns the deterministic compact snapshot for one session. `project_id` is
required as a query parameter; an unknown session or a session in another
tenant or project returns `404` `{"detail": "capture session not found"}`. The
snapshot includes `algorithm_version`, `snapshot_hash`, bounded event and tool
counts, modified file paths and total, compaction count, bounded per-source
watermarks and the pending Advisor `PROPOSED` verdict count. The hash is stable
across arrival orders and repeated reads.

```json
{
  "algorithm_version": 1,
  "tenant_id": "default",
  "project_id": "proj-example",
  "session_id": "sess-example",
  "started_at": "2026-02-03T12:00:00+00:00",
  "ended_at": null,
  "event_counts": { "SESSION_STARTED": 1, "TOOL_EXECUTED": 1 },
  "tool_counts": { "read": 1 },
  "tool_failure_counts": {},
  "modified_files": ["src/example.py"],
  "modified_files_total": 1,
  "compaction_count": 0,
  "last_seq_by_source": { "pi": 1 },
  "sources_total": 1,
  "sources_truncated": false,
  "pending_verdicts": 0,
  "snapshot_hash": "<64-character-lowercase-hex>"
}
```

Status codes: `200` snapshot, `401`, `403`, `404` unknown or cross-scope
session, `422` invalid query, `500`, `503`.

### Readiness (`GET /ready`)

`GET /ready` is unauthenticated like `GET /health`. It opens the configured
SQLite database, runs `SELECT 1` and verifies that the applied migrations equal
the latest packaged migrations. It returns `200`
`{"status": "ready", "migrations": 13}` when healthy or `503` with
`Retry-After: 1` and `{"status": "not_ready", "reason": "database"}` (or
`"migrations"`) when not. A missing or mismatched `schema_migrations` state
reports `"migrations"`; any other database read failure such as busy, locked
or I/O errors reports `"database"`. Responses never include database paths or
exception text. Each failed probe logs at most one `ready.not_ready` warning
per `(reason, error_class)` pair per 30 seconds with only `reason` and
`error_class` fields (never the message or database path). `GET /health`
remains a pure process liveness check without persistence.
