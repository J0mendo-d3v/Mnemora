# Mnemora - Read-only Console API (Phase 6)

The console API exposes read-only backend projections for the minimal UI
(S1, S2; decision D1). Every endpoint is `GET` under `/v1/console/*` and uses
the same access model as the rest of `/v1`. Database-backed console endpoints
open a `PRAGMA query_only = ON` SQLite connection, and no endpoint writes
memory, code index, capture, advisor, audit or migration rows. Search and
memory inspection keep using the existing `/v1/memory/search`,
`/v1/memory/{memory_id}`, code query and context endpoints; the console API
adds no duplicate write or search surface. The console read queries use the
existing tenant/project indexes, so no schema migration is required.

## Access, tenant scope and errors

When `MNEMORA_API_TOKEN` is configured, every `/v1/console/*` route requires
`Authorization: Bearer <token>` (`401` with `WWW-Authenticate: Bearer`
otherwise). `tenant_id` is optional as a query parameter and is always
server-authoritative: a caller-supplied value different from the configured
tenant returns `403` `{"detail": "tenant not allowed"}`, and every query is
filtered by the server tenant. Errors use the shared `{"detail": "..."}`
shape. Invalid query or path bounds return `422`, SQLite busy/locked returns
`503` with `Retry-After: 1`, and unexpected failures return the generic `500`
body `{"detail": "internal error"}`.

## Bounds

- Projects page: `limit` 1 to 100 (default 20), `offset` 0 to 10,000
  (default 0).
- Memories page: `limit` 1 to 50 (default 20), `offset` 0 to 10,000
  (default 0).
- Project identifiers in paths and filters: 1 to 512 characters.
- Memory list summaries: at most 200 characters; full content bodies are never
  returned by the console list.
- Evaluation report file: at most 256 KiB; returned summary projection at most
  64 KiB serialized; `generated_at` at most 128 characters.

## `GET /v1/console/overview`

Returns the application version, a pure process health summary, a database and
migration readiness summary, a safe diagnostics summary, tenant-scoped counts,
and the latest evaluation summary when a valid report exists.

- `health` is `{"status": "ok", "uptime_seconds": ...}` without touching
  persistence for liveness itself.
- `readiness` reuses the `/ready` database and migration verification and
  returns `{"status": "ready", "reason": null, "migrations": 11}` or
  `{"status": "not_ready", "reason": "database"|"migrations", "migrations": null}`
  without database paths or exception text.
- `diagnostics` is a bounded subset of the `/diagnostics` probes:
  `sqlite_version`, `journal_mode`, `foreign_keys`, `integrity_ok`,
  `migrations_applied`, `fts5_available`, `vector_extension_available` and
  `embedding_manifest_verified`. It never includes model directories,
  filesystem paths or raw errors, and the vector probe runs on an in-memory
  connection so the application database is not modified.
- `memory_counts_by_state` and `memory_counts_by_type` always contain every
  `MemoryState` / `MemoryType` key, zero-filled when absent; `memory_total` is
  their sum.
- `capture_session_count` counts tenant `capture_sessions` rows.
- `pending_verdict_count` counts tenant Advisor verdicts in `PROPOSED` status.
- `last_evaluation` is the same bounded projection as
  `GET /v1/console/evaluation/latest`, or `null` when no valid report exists.

Example:

```json
{
  "version": "0.1.0",
  "health": { "status": "ok", "uptime_seconds": 12.5 },
  "readiness": { "status": "ready", "reason": null, "migrations": 11 },
  "diagnostics": {
    "sqlite_version": "3.x.x",
    "journal_mode": "wal",
    "foreign_keys": true,
    "integrity_ok": true,
    "migrations_applied": 11,
    "fts5_available": true,
    "vector_extension_available": true,
    "embedding_manifest_verified": false
  },
  "memory_counts_by_state": {
    "CANDIDATE": 2,
    "ACTIVE": 1,
    "UNCERTAIN": 0,
    "DEPRECATED": 0,
    "DELETED": 0
  },
  "memory_counts_by_type": {
    "PROJECT_MEMORY": 2,
    "PERSONAL_GLOBAL_KNOWLEDGE": 1,
    "USER_MEMORY": 0
  },
  "memory_total": 3,
  "capture_session_count": 1,
  "pending_verdict_count": 1,
  "last_evaluation": null
}
```

## `GET /v1/console/projects`

Lists known project ids (the union of tenant rows in memory items, registered
code projects and capture sessions) with per-project counters, ordered by
`project_id` ascending for deterministic pagination. Query parameters: `limit`
and `offset` within the projects page bounds.

Each result has `project_id`, `memories` (all states), `code_files`,
`code_symbols`, `capture_sessions` and `pending_verdicts` (`PROPOSED` only).

```json
{
  "limit": 20,
  "offset": 0,
  "results": [
    {
      "project_id": "proj-example",
      "memories": 2,
      "code_files": 0,
      "code_symbols": 0,
      "capture_sessions": 1,
      "pending_verdicts": 1
    }
  ]
}
```

## `GET /v1/console/projects/{project_id}/index`

Returns stored code index state for one project known in memory, code or
capture tables. An unknown project (including a project that only exists in
another tenant) returns `404` `{"detail": "project not found"}`.

Fields: `project_id`, `registered` (a `code_projects` row exists),
`files`, `symbols`, `edges`, `languages` (`[{"language": "python", "files": 4}]`
ordered by language), `last_indexed_at` (latest stored index/sync run
finished/started time, falling back to the newest stored file `indexed_at`,
otherwise `null`), and `freshness`.

When `registered` is false, `freshness` is `null`. When registered, freshness
is computed with the existing freshness service: it reuses the same metadata
discovery as the existing `/v1/projects/{project_id}/code/status` endpoint
(which may walk the project root metadata) and returns the bounded status,
`is_current`, change counters and reason codes; it never returns the canonical
root or sample paths. No additional filesystem scanning beyond the existing
code endpoints is introduced.

```json
{
  "project_id": "proj-example",
  "registered": true,
  "files": 4,
  "symbols": 12,
  "edges": 8,
  "languages": [{ "language": "python", "files": 4 }],
  "last_indexed_at": "2026-02-03T12:00:00.000000+00:00",
  "freshness": {
    "status": "SYNCED",
    "is_current": true,
    "created": 0,
    "modified": 0,
    "deleted": 0,
    "unchanged": 4,
    "skipped": 0,
    "parse_errors": 0,
    "reasons": []
  }
}
```

## `GET /v1/console/memories`

Paginated read-only memory listing filtered by optional `project_id`, `state`
and `type`, ordered by `updated_at` descending then `id` descending for
deterministic pages. Query parameters: `project_id`, `state`, `type`, `limit`
and `offset` within the memories page bounds.

Each result has `id`, `type`, `state`, `summary`, `confidence`, `created_at`,
`updated_at` and `project_id`. `summary` is the first 200 characters of the
current version content (or empty when no current version exists); full
content bodies are never included. To inspect full content, use the existing
`GET /v1/memory/{memory_id}?project_id=...` endpoint.

```json
{
  "limit": 20,
  "offset": 0,
  "results": [
    {
      "id": "memory-example",
      "type": "PROJECT_MEMORY",
      "state": "ACTIVE",
      "summary": "deploy uses wal mode",
      "confidence": "HIGH",
      "created_at": "2026-02-03T12:00:00+00:00",
      "updated_at": "2026-02-03T12:00:00+00:00",
      "project_id": "proj-example"
    }
  ]
}
```

## `GET /v1/console/evaluation/latest`

Reads the newest integral evaluation report summary from the directory named
by `MNEMORA_EVALUATION_DIR` (default `<data-dir>/evaluation`, where the data
directory is the configured database path's parent). Candidate files match
`evaluation-*.json` and are regular files only; the directory itself and each
candidate are opened without following symlinks and every read is confined to
that directory. Reports are ordered by modification time and then file name.

A report must be at most 256 KiB, valid UTF-8 JSON (no `NaN`/`Infinity`
constants) shaped as
`{"schema_version": 1, "generated_at": "<non-empty string>", "summary": {...}}`,
with a JSON object summary whose canonical serialized form is at most 64 KiB.
Only `generated_at`, `schema_version` and `summary` are returned; extra
top-level fields are dropped. A missing directory, empty directory, symlink,
oversized file, invalid JSON, wrong `schema_version`/types or oversized summary
all return `404` `{"detail": "no evaluation report"}` without leaking paths or
file content. The overview `last_evaluation` field uses the same loader.

```json
{
  "schema_version": 1,
  "generated_at": "2026-02-03T12:00:00+00:00",
  "summary": {
    "quality": { "memory_recall_at_k": 0.9, "code_mrr": 0.7 },
    "time": { "memory_search_p95_ms": 12.5 },
    "consumption": { "peak_rss_mb": 180.0, "database_mb": 4.2 },
    "failures": { "graceful": 4, "crashes": 0 }
  }
}
```

## Status codes

All console endpoints: `200` success, `401` missing/invalid bearer token,
`403` foreign tenant, `404` unknown project or no evaluation report, `422`
invalid or out-of-bounds query/path parameters, `500` generic internal error,
`503` storage busy or locked (`Retry-After: 1`).
