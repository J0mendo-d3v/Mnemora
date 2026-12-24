# Mnemora - Context Engine (Phase 4)

Phase 4 implements the minimal Context Engine described by specs 12.1-12.4 and
25.6-25.7 (S2-S5; decisions D3, D4). It builds a deterministic, filtered, fused
and byte-budgeted context package with per-item provenance and citations for the
Advisor and for inspection through a provisional HTTP endpoint.

## Channels

The engine reads through pure ports and fuses up to three ranked channels:

- Lexical (`lexical`): SQLite FTS5 BM25 over active memory content. Every
  filter (tenant, project, states, source kinds, inclusive `created_at` date
  range) is pushed into the SQL query before ranking. The query tokens are
  quoted and joined with `OR`, after removing Spanish and English stop words
  (original tokens are kept when all tokens are stop words). Long questions are
  tokenized before the 256-character bound and the longer, rarer tokens are
  kept first. Ranking orders by BM25, then term coverage plus an exact-phrase
  bonus, then the stable memory id. If no term matches a query with meaningful
  tokens, the channel returns the valid memories in the same filter scope
  ordered by creation time and memory id instead of an empty channel. When a
  request declares `focus_paths` or `focus_symbols`, memories anchored to a
  focus file through `memory_anchors` are placed first, before memories anchored
  to files one code-edge hop away; anchored memories surface even when the query
  shares no words with them. An anchor whose stored file hash no longer matches
  the indexed file hash is rendered with the marker `revisar: el código cambió`
  while the memory stays `ACTIVE`.
- Semantic (`semantic`): SQLite-Vector search, wired on the HTTP request path
  when the request and profile enable the channel. The embedding provider is
  resolved lazily only when the channel actually runs (or, when embedding
  indexing is enabled, by the ingest dependency before the Curator's write
  transaction starts) and loaded once at application scope, so lexical-only or
  code-only builds, semantic-disabled advisor evaluations, profile reads,
  search lookups and diagnostics never trigger the model load. While the
  one-time load runs, `GET /diagnostics` reports
  `embeddings.provider_status=loading` without blocking; a failed load is
  cached until restart and logged once, and closing during a load publishes
  `provider_status=unavailable` with `provider_reason=closed`. When the
  optional runtime/model is absent the channel degrades to `provider_unavailable`.
  A vector-store open failure is transient and retried after a 30 s cooldown
  unless it positively identifies the SQLite-Vector extension as missing or
  unloadable (the typed `EmbeddingVectorStoreUnavailableError`, the missing
  `sqlite_vector` package, unsupported `enable_load_extension`, a load error
  naming the packaged extension binary, or `no such module: vector0`), which
  stays latched; `OSError` and other `sqlite3` errors never latch. Each
  transition into the degraded state logs once and recovery clears the
  diagnostics reason. While degraded, the channel reports
  `unavailable:EmbeddingVectorStoreUnavailableError` (with
  `embeddings.provider_reason=vector_store_unavailable` in diagnostics), and
  encoding/load failures degrade to the sanitized unavailable reason without
  failing the request. `GET /diagnostics` reports the provider state under
  `embeddings`.
- Code symbols (`code`): structural search over the indexed code graph, honoring
  `focus_symbols`, `focus_paths` prefixes and `languages`, and marking stale
  symbols when file content no longer matches the indexed hash.

## Filters before retrieval (S2, S3, D3)

Every request carries the server-authoritative tenant, target project, state
filter (default `ACTIVE`), source kinds, date range, languages, focus
symbols/paths, channel switches and byte budget. Authorization and scope filters
run before retrieval and packaging:

- `UNCERTAIN` memories enter only the `UNCERTAIN_FACT` section (prefixed
  `UNCERTAIN: `) and only when the request filters on `UNCERTAIN`.
- `CANDIDATE`, `DEPRECATED` and `DELETED` memories never reach a section; a
  request filter of `DEPRECATED` or `DELETED` is rejected with `422`.
- The lexical and semantic channels return only memories currently valid at the
  UTC reference time: `(valid_from IS NULL OR valid_from <= now) AND (valid_to
IS NULL OR valid_to > now)`, with bounds stored and compared as fixed-width UTC
  text. A memory whose `valid_from` is in the future is excluded from default
  context builds until that date. The adapter clock is injectable for
  deterministic tests. Only the stored kind classifies sections: an ACTIVE
  memory with kind `constraint` enters the `CONSTRAINT` section and every other
  ACTIVE memory enters `MEMORY`; keywords never classify a memory.
- For a project, the lexical and semantic channels also include global memories
  with `project_id = "*"` when they are `ACTIVE` and currently valid. Other
  projects are never included.
- When a packaged memory supersedes another memory, its item text shows
  `[project] [desde YYYY-MM] <text> (antes: <previous text>)` for project
  memories or `[global] ...` for global memories, using the memory's
  `valid_from` month and the previous memory content. Text also shows
  `[applies_to: term1, term2]` when a constraint declares scope terms. A memory
  with `valid_from` but no predecessor omits the `(antes: ...)` suffix.
- Every returned memory, code symbol and accepted decision is re-checked for
  tenant and project before packaging, allowing only `"*"` for ACTIVE global
  memories. Any out-of-scope result is dropped and counted in
  `scope_violations_dropped`; it never enters the package.

## Reciprocal Rank Fusion

Ranks from the enabled channels are fused with Reciprocal Rank Fusion:

- Default `k = 60`, equal channel weights (`lexical = semantic = code = 1.0`)
  and candidate limit `50` per channel. `k`, per-channel weights and candidate
  limit are configurable per project profile (PIP) and are not claimed as
  universal values.
- Balanced truncation of packaged item text is UTF-8 safe and adds an explicit
  ellipsis marker counted in the measured size.

### Measured calibration (T4, D9)

Calibration evidence lives in
[`docs/benchmarks/context-engine-phase4.md`](benchmarks/context-engine-phase4.md)
and uses the committed 120-memory / 50-query synthetic corpus with a real ONNX
INT8 Granite embedding provider:

- Best single channel: `semantic` with nDCG@10 `0.8946`.
- Default RRF (`lexical + semantic`, code channel excluded, `k = 60`, equal
  weights): nDCG@10 `0.8987`, Recall@10 `0.9700`, MRR `0.9467`.
- RRF `k` grid (`10`, `30`, `60`, `100`) and weighted variants (`lexical x2`,
  `semantic x2` at `k = 60`) all measured nDCG@10 `0.8987`.
- Acceptance rule D9 (RRF nDCG@10 within `0.02` of the best single channel or
  better) is met, so no production default change was required.
- Permission leaks across all queries and configurations: `0`.

The deterministic fake-provider run is recorded in the same report for
reproduction without the optional model group.

## Budget guarantee (S5, D4)

Budgets are measured in UTF-8 bytes, never real tokens. Request `budget_bytes`
must be between `2048` (2 KiB) and `131072` (128 KiB); the default is `32768`
(32 KiB). A stored profile budget caps the effective request budget.

- Item size is the canonical compact sorted-key UTF-8 JSON size of the item;
  the fixed envelope overhead is `256` bytes, and the reported `bytes_used`
  never exceeds `budget_bytes`.
- `token_estimate` is `bytes_used // 4` and `token_estimate_is_estimate` is
  always `true` (real tokens only when a provider reports them).
- Selection order is priority order: protected sections (`CONSTRAINT`,
  `DECISION`) in input order, then remaining items by descending score with a
  stable item-key tie-break.
- An item that does not fit is shrunk on a code-point boundary with an
  ellipsis marker counted in its size; if even the smallest shrunk form does
  not fit, it and every lower-priority item are dropped.
- Every shrunk or dropped item yields a recoverable pointer (`item_key`,
  `kind`, `reason`, memory/code identifiers) and sets `truncated`,
  `truncated_sections` and `dropped_items` in the budget report.

## Provenance and citations (S4, S5)

Each packaged item carries `scope` (`project` or `global`), an `applies_to`
term list (empty unless the memory is a constraint with scope terms) and
provenance selecting exactly one identity family:

- Memory: `memory_id` and `version_id` (with optional `source_ids`, `evidence_ids`
  and `event_id`), evidence rows are emitted as `EVIDENCE` items for the same
  memory with the same scope.
- Code symbol: `code_symbol_id`, `path`, 1-based `span` and `freshness` plus
  `stale` when the indexed content no longer matches the file.
- Decision: `decision_id` from an `ACCEPTED` verdict of the same tenant and
  project.

The package carries public `citations` (`citation_id`, `kind`, `label`,
`locator`) matching packaged items in deterministic section order.

Packaged item text is scrubbed before packaging with the generated secret rule
catalog in `contracts/secret-rules.json`, rendered into the Python and
TypeScript modules by `tools/secret-catalog/generate.py`;
`python tools/secret-catalog/generate.py --check` fails when a generated file is
missing or stale. The scrub rules run on raw text and on its NFKC-normalized
form: private-key blocks, AWS access key ids, OpenAI, GitHub (classic and
fine-grained), GitLab, Google API and Slack tokens, JWTs, bearer credentials,
URL credentials, and password/secret/token assignments. Matches become
`[REDACTED]` and the total `redactions` count is reported in diagnostics. The
same catalog is used by capture redaction and by the rejection of
credential-like free-text fields in ingestion and maintenance requests.

## Determinism and `context_hash` (S5)

For the same request, stored profile (PIP) and algorithm version, the package is
byte-identical: candidates are ordered by score with stable id tie-breaks, RRF
is deterministic, citations and pointers are ordered deterministically, and
section keys follow the fixed order `CONSTRAINT`, `MEMORY`, `EVIDENCE`,
`CODE_SYMBOL`, `DECISION`, `UNCERTAIN_FACT`.

`context_hash` is the sha256 over the canonical sorted-key compact JSON of the
package excluding `context_hash` itself. The package includes
`algorithm_version` (`context-engine-v2`) and `pip_version`, so a profile or
algorithm change alters the snapshot hash. The Advisor records this hash on the
verdict and in its audit event.

## Provisional HTTP endpoint (D8)

The Phase 4 specification names no context endpoint, so
`POST /v1/context/build` is documented as provisional in its OpenAPI
description and may change. It shares the server-authoritative tenant, optional
bearer token, `{"detail": ...}` error shape, generic `500` boundary and `503`
with `Retry-After: 1` for SQLite lock/busy.

Request body (unknown fields rejected with `422`):

- `project_id`: required.
- `query`: 1 to 2000 characters.
- `state_filter`: `ACTIVE` (default) or `UNCERTAIN`; `DEPRECATED`/`DELETED`
  return `422`.
- `source_kinds`: up to 10 source type filters, each 1 to 64 characters
  matching `[A-Za-z0-9._-]+`; other values return `422`.
- `date_from`, `date_to`: optional inclusive memory `created_at` bounds.
- `languages`: up to 10 entries from the supported language enum
  (`python`, `typescript`, `tsx`, `javascript`, `jsx`); more entries return `422`.
- `focus_symbols`, `focus_paths`: at most 20 entries each, at most 512
  characters per entry.
- `channels`: `lexical`, `semantic`, `code` switches.
- `budget_bytes`: between 2048 and 131072 (default 32768).

Response: `package` (items by section, citations, budget report, recoverable
pointers, algorithm version, PIP version and `context_hash`) plus
`diagnostics` (per-channel `used`/`reason`/`candidates`, fused candidate count,
`scope_violations_dropped` and `redactions`).

The endpoint is read-only and never writes memory, embedding or code tables.
See [`docs/advisor.md`](advisor.md) for the Advisor endpoints and threat model.
