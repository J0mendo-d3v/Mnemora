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

Event payload fields (`tool_name`, `path_refs`, `evidence_ref`, and `counts`
keys) are redacted with the same pattern set as
`mnemora.context_engine.scrub` (parity is covered by tests): prefixed API and
provider tokens, JWT pairs, bearer credentials, password/secret assignments,
and whole PEM private-key blocks. Matches become `[REDACTED]` and the count is
stored on the event row.

## Identifier rules

`actor`, `harness`, `session_id`, and `source` are stored verbatim by alphabet
but are rejected with a validation error (`422` later) when the value matches
any credential redaction pattern used by `redact_text`. No extra length,
digit, or entropy heuristic is applied. Ordinary identifiers such as a plain
UUID (36 characters with dashes), ULID-like 26-character ids, KSUID-like
27-character ids, and a 40-character hexadecimal run that does not match a
credential pattern are accepted.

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
