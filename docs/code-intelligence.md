# Mnemora — Code Intelligence Graph (Phase 3)

Phase 3 implements the code intelligence graph described by specs 11, 16.1, 17.2-D,
18.2/18.3 and 19.3 (S1–S15, decisions D1–D12). It adds static extraction and
resolution for Python and TypeScript/TSX/JavaScript/JSX, SQLite persistence,
authorized-root discovery, explicit `index`/`sync` runs, freshness checks, bounded
queries, structured `code.explore` context packaging and the HTTP surface. Code
embeddings are postponed (S15, ADR-015): FTS5 search and graph relations are the
only code-intelligence mechanisms, and vector similarity never produces edges.

## Architecture and boundaries (S2, D1)

- Domain (`backend/src/mnemora/code_intel/`): `kinds`, `ids`, `extraction`,
  `resolution`, `ports`, `index_ports`, `registration`, `filesystem`, `discovery`,
  `freshness`, `indexer`, `query_ports`, `queries`, `explore`, `explore_anchors`,
  `identifier_segments` and `search_ranking`. It never imports SQLite,
  Tree-sitter or FastAPI (`tests/test_architecture.py` enforces this).
- Extractors and resolvers (`backend/src/mnemora/infra/codeintel/`): Tree-sitter
  grammars are pinned base dependencies loaded lazily from the installed wheels
  (nothing is downloaded at index time). `registry.py` maps each language to its
  extractor and resolver.
- SQLite adapters (`backend/src/mnemora/infra/sqlite/code_*.py`): migration 0009
  owns `code_projects`, `code_files`, `code_symbols`, `code_edges`,
  `code_unresolved_refs`, `code_unresolved_candidates`, `code_index_runs` and
  `code_symbol_fts`; migration 0025 adds the companion `code_symbol_segment_fts`
  segment index. Only metadata, spans, hashes and derived relations are stored
  — never file content.
- HTTP (`backend/src/mnemora/api/`): `routers/code.py`, `code_schemas.py` and the
  per-request `CodeServices` wiring in `dependencies.py`. Endpoints validate and
  delegate to the pure services; they contain no indexing or graph logic.

## Migrations (S8, D6)

Numbered SQL files in `backend/src/mnemora/infra/sqlite/migrations/` are applied in
order, and each applied row records its version, name and SHA-256 checksum in
`schema_migrations`. Startup verifies every applied checksum against the packaged
file and raises `MigrationError` on drift.

Migration `0009_code_graph.sql` was amended in place before its first release
(`code_index_runs` status and count/duration parity, `code_files.resolution_pending`,
`code_index_runs.unsupported_constructs`, normalized `code_unresolved_candidates`,
scoped foreign-key child indexes, the extended `code_symbols` file index and the
FTS5 content shadow `symbol_id` index); from the first release on, schema changes
require a new numbered migration. A local development database created from an
earlier unreleased draft of 0009 keeps the old checksum recorded in
`schema_migrations`, so startup fails loudly with checksum drift instead of hitting
missing tables or columns.

Migration `0024_code_extractor_version.sql` adds `code_files.extractor_version`
(the extractor-version key of S11/B4): a short bounded identifier of the
extractor that produced the stored symbols of that file. Rows written before
the migration, or by an older extractor, carry a different version (the empty
string for pre-0024 rows), so the next incremental sync re-extracts exactly the
files whose stored version differs from the current one and a fixed extractor
reaches files that are already indexed. The column stores only the version
key, never file content.

Migration `0025_code_symbol_segments.sql` adds the additive C2/S3 segment index:
a companion FTS5 table `code_symbol_segment_fts` (`symbol_id`, `tenant_id`,
`project_id` UNINDEXED plus the indexed `segments` text) mirrored by rowid to
`code_symbols`, with a shadow-table `symbol_id` index matching
`idx_code_symbol_fts_content_symbol_id`. It does not alter any existing table.
The migration's backfill step derives the bounded lower-cased segments from the
`name` and `qualified_name` of every existing `code_symbols` row (skipping
secret-like rows exactly like the symbol FTS) inside the migration transaction,
so an existing database is searchable through the segment tiers immediately and
no stored symbol, file or edge is rewritten. Every later per-file replacement
updates both FTS tables in one savepoint, and `rebuild_symbol_fts(tenant,
project)` rebuilds the segment rows from `code_symbols`.

The checksum-drift error names the drifted migration and explains that the recorded
checksum differs from the packaged file. Recovery is to restore the build or commit
that created the database; only for a disposable development database, back up the
database file first (`cp`) and recreate it. The SQLite file also contains memory,
embedding and audit data and must never be removed without a backup.

## Nodes, edges and confidence (S5–S7, D3)

Implemented node kinds produced by extractors: `module`, `class`, `interface`
(Python `Protocol`), `function`, `method`, `property`, `variable`, `constant`,
`type_alias` and `enum`. Every successfully parsed file has one `module` symbol at
line 1; `parent_symbol_id` records lexical containment. TypeScript nested
function declarations are extracted as `function` symbols parented under the
enclosing function (for example
`...createCodeIndexController.registerRoot`), so search finds them. `parameter`
nodes are not produced in V1, and `project`/`file` are reserved structural kinds in
the schema that extractors do not emit.

Implemented persisted edge kinds: `IMPORTS`, `EXPORTS`, `CALLS`, `REFERENCES`,
`EXTENDS` and `IMPLEMENTS`. `CONTAINS` is schema-allowed and queryable but V1
extractors do not emit it; containment is represented by `parent_symbol_id`.
`TYPE_OF`, `RETURNS`, `INSTANTIATES` and `OVERRIDES` are not produced and are not
faked (D3). `CALLS` edges are never created by name-only matching.

Confidence values:

- `RESOLVED_EXACT` and `RESOLVED_STATIC` are definitive and stored in `code_edges`.
  `RESOLVED_STATIC` marks deterministic indirection (barrel/re-export chains,
  package re-exports, inherited member lookup).
- `AMBIGUOUS`, `UNRESOLVED` and `UNSUPPORTED_DYNAMIC` are stored only in
  `code_unresolved_refs` with a reason code and optional sorted candidates. They
  are returned separately from relations and never traversed as edges. Each edge
  keeps its syntactic evidence source, reference span and resolution strategy.

TypeScript member calls resolve only statically: a call to a method of a class
defined in the same file (`LocalClass.method()`) produces a `CALLS` edge instead
of an unresolved reference, and `this.<field>.<method>()` resolves through the
field's declared type when the type is known from a class property annotation or
a constructor parameter property. `<parameter>.<field>.<method>()` resolves
through the parameter's annotated type (a class, interface or object type alias,
same file or imported) and the field's declared type (including optional
`field?: T`, `T | undefined` unions and optional-chaining calls
`<parameter>.<field>?.<method>()`) before the member lookup; parameters of
enclosing functions are visible to nested functions. The TypeScript extractor
version is bumped whenever a stored extraction or a resolution-only fix needs
the next incremental sync to re-extract already indexed files, so existing
unresolved references are re-resolved. When the parameter type, field or member
cannot be resolved the call stays unresolved (visible through the caller-side
unresolved references below); no name-only `CALLS` edge is ever created.

## Spans and columns

Spans use 1-based lines and 1-based Unicode code-point columns (not UTF-8 byte
offsets), with an exclusive end line/column; a tab counts as one character.
A UTF-8 BOM at the start of line 1 is not counted (the first character after it
is column 1), and CRLF line endings do not affect columns.

## Authorized root and exclusions (S12, D5)

`PUT /v1/projects/{project_id}/code` canonicalizes the supplied root (`realpath`)
after requiring it to exist and be a directory. The canonical root is stored in
`code_projects`; every later file access re-checks containment under that root, so
symlinks resolving outside it are skipped and counted. Discovery, indexer source
reads and freshness/span checks use descriptor-relative rooted reads
(`list_directory_in_root`/`read_chunks_in_root`), which also refuse files whose
`st_dev` differs from the authorized root device.

A canonicalized root is refused with `422` and detail
`project root not allowed: <reason>` (the path is never echoed) when it is:

- the filesystem root `/` or a system directory (`/etc`, `/proc`, `/sys`, `/dev`,
  `/boot`, `/run`, `/var`, `/usr`, `/bin`, `/sbin`, `/lib`, `/lib64`, `/root`, or a
  descendant of one);
- the user's home directory itself (a project must be a strict subdirectory of
  home or live outside it, but not be a system directory);
- a sensitive dot-directory directly under home (`~/.ssh`, `~/.gnupg`, `~/.aws`,
  `~/.config`, `~/.local/share/mnemora`, or a descendant of one);
- the directory containing the configured SQLite database; or
- outside `code_allowed_roots` when that allowlist is non-empty.

Checks run after `realpath` canonicalization, so symlinks cannot bypass them.
The root policy is enforced by `ProjectRegistration`; settings are wired into
the HTTP dependency composition.

### Configuration

`Settings` (`backend/src/mnemora/config/settings.py`, `MNEMORA_*` environment
variables; see `backend/src/mnemora/config/settings.py` and README):

| Setting                      | Environment variable                 | Default                             | Meaning                                                                                                           |
| ---------------------------- | ------------------------------------ | ----------------------------------- | ----------------------------------------------------------------------------------------------------------------- |
| `tenant_id`                  | `MNEMORA_TENANT_ID`                  | `default`                           | Authoritative single-tenant scope for all `/v1` endpoints                                                         |
| `api_token`                  | `MNEMORA_API_TOKEN`                  | unset, else `<data dir>/api-token`  | Optional bearer token for every `/v1` route (min 16 chars, no whitespace/control characters; blank fails startup) |
| `allowed_hosts`              | `MNEMORA_ALLOWED_HOSTS`              | `127.0.0.1, localhost, [::1]`       | Comma/space-separated `Host` names accepted by the API (ports are stripped before comparison)                     |
| `code_allowed_roots`         | `MNEMORA_CODE_ALLOWED_ROOTS`         | empty (no allowlist)                | Colon-separated canonical allowlist roots when non-empty                                                          |
| `code_max_files_per_project` | `MNEMORA_CODE_MAX_FILES_PER_PROJECT` | `100000`                            | Maximum discovered source files per project walk                                                                  |
| `code_max_walk_entries`      | `MNEMORA_CODE_MAX_WALK_ENTRIES`      | `500000`                            | Maximum directory entries visited per discovery/freshness                                                         |
| `code_freshness_cache_ms`    | `MNEMORA_CODE_FRESHNESS_CACHE_MS`    | `0` (always check)                  | Opt-in bounded freshness cache TTL per project in ms                                                              |
| `database_path`              | `MNEMORA_DATABASE_PATH`              | `~/.local/share/mnemora/mnemora.db` | SQLite database path; its directory is refused as a root                                                          |

Discovery and freshness stop at either cap with a typed `ProjectTooLargeError`.
`PUT`, `index` and `sync` return `422`; `status`, queries and `explore` report
freshness `DEGRADED` with reason `walk_limit_exceeded` instead of walking
unbounded trees.

Repository-relative paths in the domain accept any legal POSIX filename,
including backslashes, spaces, unicode and leading dashes; only NUL bytes,
absolute paths, empty, `.` and `..` segments are rejected (`./src`, `a/./b`,
`a//b` return `422` for `focus_paths` and `search` `path_prefix`). An entry whose
undecodable name cannot be represented as UTF-8 (POSIX surrogateescape bytes) is
skipped and counted with reason `invalid_name` instead of aborting the walk.

Exclusions: `.git`, `node_modules`, `.venv`, `dist`, `build`, `vendor`, binary
files, minified/generated heuristics (`.min.`, `.generated.`, very long lines),
`.gitignore`, `.mnemoraignore`, configured extra ignore patterns, and secret-looking
paths such as `.env*`, `*.pem`, `*.key`, `id_rsa*`, `*.p12`, `*.pfx`, `secrets/`
and `auth.json`. Symbol names, signatures and docstrings that match the ingestion
secret sanitizer are kept out of FTS; snippets matching it are replaced by a
counted `[REDACTED]` snippet, and responses never include secret file contents.
Indexing is read-only and never executes repository code.

## Index, sync and freshness (S9, D8)

- `POST .../code/index` rebuilds the project from scratch for all discovered files.
- `POST .../code/sync` is explicit and incremental: content sha256 and the
  per-file extractor-version key decide created/modified/unchanged (a file
  whose stored `extractor_version` differs from the current extractor version
  is re-extracted even when its content hash is unchanged), moved files are
  delete + add, deleted files cascade
  to symbols/edges/unresolved refs, per-file derived rows and resolution are
  replaced atomically, and affected files are re-resolved. An unchanged file's
  unresolved reference is retried when its reason is `target_removed`,
  `module_not_found`, `no_definition` or `multiple_candidates` and its
  name/module specifier or candidate qualified names match a module name,
  exported symbol name, member name or qualified name of a file created,
  deleted, moved or modified in that run. For a modified file only the symbols
  whose identity was actually added or removed contribute matching tokens
  (unchanged methods/functions no longer re-select unrelated owners, so sync does
  not over-select files sharing a common member name).
  `tsconfig_path` references are also retried when their specifier tokens match
  a changed project path (a created/deleted/moved module can flip the
  tsconfig-path classification); `external_dependency` references are retried
  for a newly added project module matching the specifier, while dynamic
  dispatch and unsupported syntax are not retried by sync. Unrelated unchanged
  files are not re-extracted. The registry reports the current extractor
  version per language (`extractor_version_for`); bumping it after an extractor
  fix makes the next sync re-extract every file produced by the previous
  version and nothing else. A file with a parse error is recorded
  (`PARSE_ERROR` or `PARTIAL`) without stopping the run. The backend has no
  watcher or background loop of its own; the Pi adapter drives background
  incremental syncs from its own `FILE_CHANGED` events (S11, W9; see
  `docs/pi-adapter.md`).
  Incremental sync builds the resolver batch and `ProjectIndex` symbols from the
  affected files plus a bounded dependency closure: depth-1 direct import/export
  targets (their symbols/exports), plus transitive expansion only along
  re-export chains (`from M import X` bindings consulted when M lacks X, package
  `__init__.py` and barrel re-exports, TypeScript `export * from`/`export {x}
from`, alias chains) and base-class `EXTENDS` chains (for inherited member
  lookup). Python star imports (`from M import *`, with or without `__all__`)
  are not resolved by the Python resolver, so the closure does not follow them
  and both full and scoped resolution leave names reached through them
  unresolved (pinned by the sync-equivalence tests). Plain imports of an
  imported module are not followed transitively.
  The closed set includes Python absolute/relative imports, root and `src/`
  layouts, aliases and submodules; TypeScript relative imports/exports, `.js`->
  `.ts` mapping, directory indexes, default/namespace/aliased imports and cyclic
  re-exports. The closure is cycle-safe and bounded by depth 32 and a size
  threshold of 25% of discovered project files; hitting either bound falls back
  to the full project index so correctness never depends on the bound. The full
  known-path set is still exposed for path/module classification, and
  references neither resolver maps to a project file (tsconfig paths,
  `node_modules`, stdlib, dynamic calls) stay unresolved in both modes. The
  result tables are identical to a fresh full `index`; the fixed-seed property
  test, adversarial closure shapes and synthetic/backend-src comparisons check
  symbols, edges with evidence/confidence, unresolved references with retry
  state, candidates, FTS and file fingerprints (closure documentation in
  `backend/src/mnemora/infra/sqlite/code_project_index.py`). Old-state lookups
  for retry matching query only changed/deleted paths and candidate symbol ids,
  not the whole project. Measured 1,000/5,000-file scaling and extractor counts
  are recorded in `docs/benchmarks/code-intel-phase3.md`.
- ## Authentication, tenant authority and threat model

The MVP is a single-tenant local deployment. `Settings.tenant_id`
(`MNEMORA_TENANT_ID`, default `default`) is the authoritative server-side tenant.
A shared FastAPI dependency in `backend/src/mnemora/api/auth.py` is applied to every
code endpoint and every memory endpoint (`ingest`, `search`, `get`): the caller may
omit `tenant_id` (it resolves to the server tenant) or supply a value that equals
the server tenant; any other value returns `403` `{"detail": "tenant not allowed"}`
before project lookup or any write. A caller-supplied tenant id is never trusted to
select another tenant. Memory ingest accepts `tenant_id` in the body with the same
rule (omitted defaults to the server tenant; a different value returns `403`).

When `api_token` (`MNEMORA_API_TOKEN`) is set, every `/v1` route requires
`Authorization: Bearer <token>`. Tokens are compared in constant time with
`hmac.compare_digest`; missing, malformed or invalid credentials return `401` with
`WWW-Authenticate: Bearer` and the generic body `{"detail": "authentication
required"}`. `GET /health` and `GET /diagnostics` stay open. `MNEMORA_API_TOKEN` is
validated at startup and fails closed: a present but blank or whitespace-only value
raises a configuration validation error (`MNEMORA_API_TOKEN is set but empty; unset
it to run without authentication or provide a token of at least 16 characters`),
a value containing whitespace or control characters is rejected
(`MNEMORA_API_TOKEN must not contain whitespace or control characters`), and a
non-blank token shorter than 16 characters is rejected
(`MNEMORA_API_TOKEN must be at least 16 characters`). The 16-character minimum
applies to the token itself. A valid token is never stripped or normalized and is
compared verbatim; HTTP header parsing trims surrounding whitespace from the
presented `Bearer` credential, so `Authorization: Bearer   <token>   ` is accepted
and compared after trimming, while case or character differences return `401`.
When the variable is unset but `<data dir>/api-token` exists, the backend loads that
token; `mnemora setup pi` creates it with mode `0600` in a `0700` data directory
when neither the variable nor the file exists and never prints it. When neither is
present, local single-user development behavior is unchanged and application
startup logs exactly one warning event `api.unauthenticated` whose detail states
`MNEMORA_API_TOKEN is not set`.

Every HTTP request validates `Host` against `allowed_hosts` (loopback names by
default) and returns `400 {"detail":"invalid host header"}` for missing,
malformed or foreign hosts; the test client's `testserver` host is configured only
in test fixtures. Mutating methods (`POST`, `PUT`, `PATCH`, `DELETE`) also reject
foreign or `null` `Origin` headers with `403 {"detail":"origin not allowed"}`;
requests with no `Origin` (curl, CLI, Pi adapter) stay allowed. `GET`/`HEAD` reads
keep their previous behavior and no CORS headers are emitted.

The documented local command (`uv run uvicorn mnemora.api.app:create_app --factory
--host 127.0.0.1 --port 8000 --reload`) binds loopback only. `mnemora.serve`
refuses a non-loopback `--host` when `MNEMORA_API_TOKEN` is unset, exiting `1`
before binding the port or touching the database; there is no `host` setting in
`Settings`, so the bind address remains an explicit serve/uvicorn argument.

The backend keeps the SQLite database, `-wal` and `-shm` files owner-only
(`0600`) inside a `0700` data directory created on first use, and all mutation
requests (`POST`, `PUT`, `PATCH`, `DELETE`) are limited by the ASGI body-limit
middleware before routing or authentication (256 KiB for capture events, 1 MiB
for other mutation routes). No CORS middleware is
installed: cross-origin browser reads are denied by default and the web console
proxies backend calls on the server. The MVP uses one shared bearer token with
no per-user identity or roles; audit actor values are recorded as supplied (for
delete, the approver's actor) and there is no separate executor identity.

What the API trusts: the local operator's environment configuration
(`MNEMORA_TENANT_ID`, `MNEMORA_API_TOKEN`, database and code-root limits), the
authorized-root registration lifecycle (canonical realpath stored in `code_projects`
with containment and policy re-checked on every access), and its own SQLite storage.
What it does not trust: caller-supplied tenant or project ids (tenant must match the
server tenant; project scope isolation returns `404` for another project), request
bodies/queries at trust boundaries (validated and bounded), repository paths and
symlinks (containment and secret exclusion), repository content (read-only static
analysis, never executed, never transmitted externally, secret-like content
redacted/excluded), and SQLite lock failures (translated to retryable `503`).
Unexpected failures return the generic `500` body while logging a traceback with
route name, method and project/tenant ids, without logging query text, request
body, headers (including `Authorization`) or code snippets. The logged route,
method, `project_id` and `tenant_id` are bounded and neutralized: truncated to 128
characters with control characters replaced. Tracebacks may still contain server
file paths and exception messages,
so application logs must be treated as sensitive. Multi-tenant authentication,
users and permissions are deferred and must come from the Core, never from query
parameters.

## Index, sync and freshness (S9, D8)

`GET .../code/status` and every query response carry a `freshness` block from
`FreshnessService`: status `SYNCED`, `PENDING` (created/modified/deleted files)
or `DEGRADED` (parse errors/partial files, skipped files, pending resolution,
unreadable paths, `walk_limit_exceeded` or a failed/partial last run), with
counts, sample paths, reasons and the last run summary. `is_current` is true only for `SYNCED`;
`PENDING`/`DEGRADED` data is never presented as current. Snippet text is read at
query time and verified against the stored file hash; a mismatch returns the
`STALE` marker and `stale: true` instead of stale code.

- Freshness checks run live by default (`MNEMORA_CODE_FRESHNESS_CACHE_MS=0`). A
  deployment with a large tree may opt into a bounded staleness window by setting
  a positive TTL in milliseconds: per-process results are keyed by tenant,
  project and root, return within the TTL, and are invalidated by any `index`,
  `sync`, `PUT` or TTL expiry. Every freshness block exposes `cached: bool` and
  `age_ms: int`, so a cached answer is never presented as a live check; the
  trade-off is that `PENDING` filesystem changes may be missed until the TTL
  expires or an explicit run invalidates the cache.

## Rationale comments and memory anchors (S9)

Python and TypeScript extractors read comment nodes from the Tree-sitter tree
and emit only comments marked `WHY:`, `DECISION:` or `NOTE:` (multiline block
comments are normalized to one line and each comment records its enclosing
symbol's qualified name, or the module qualified name outside symbols). Extractors
stay AST-only and never read files or execute code. During `index` and `sync`,
marked comments are handed to `RationaleProposalSink`, which creates one
`create` proposal per new comment with origin `rationale` and Tier 3
(human-only); the shared secret filter drops credential-like comments, at most
20 comments per file and 1,000 characters per comment are processed, and the
proposal carries the file path, qualified name and file hash for anchoring.
Re-indexing does not duplicate an unchanged comment; changed comments create a
new proposal and removed comments create none. Proposals store only the
comment text, path, symbol and hash, never file content. Memory anchors are
stored outside the `code_*` schema in `memory_anchors` (migration `0021`) with
no foreign key to `code_symbols` or `code_files`, so reindexing that replaces
symbols leaves anchors intact; stale anchors are detected by comparing the
stored hash with the current `code_files` hash.

## Bounded queries and `code.explore` (S10, S11, D10)

Every graph traversal accepts `max_depth` (default 2, hard max 4), `max_nodes`
(default 200, hard max 500) and `max_edges` (default 500, hard max 1000), is scoped
to one tenant and project, uses only definitive edges, dedupes edges by their full
edge identity, orders nodes/edges deterministically and reports
`truncated_nodes`/`truncated_edges`/`truncated_depth` plus returned counts and
applied bounds. Traversals supported by `CodeQueryService`:
`callers`/`callees` (incoming/outgoing `CALLS`), `dependencies`
(module-to-module `IMPORTS`/`EXPORTS`, direct and transitive), `inheritance`
(`EXTENDS`) and `implementations` (`IMPLEMENTS`) in either/both directions,
`neighborhood` (all definitive kinds) and `impact` (incoming `CALLS` and
`REFERENCES`, direct and transitive, with assumptions such as `dynamic dispatch
unresolved` and relevant unresolved references listed separately).

Unresolved-reference collection is bounded per response with `unresolved_limit`
(default `100`, hard max `500`; values outside `1..500` return `422`). It runs
with a SQL-level deterministic `ORDER BY` + `LIMIT`, and every symbol, graph,
impact and explore response reports `unresolved_limit`, `unresolved_total` and
`unresolved_truncated` (in `context_limits` for explore), where the total is the
full match count before the limit. For a method target, `callers` and `impact`
also include the caller-side unresolved references whose target ends in
`.<method>` (for example `deps.spend.report` for `SpendReporter.report`) in
`unresolved_refs` and in the additive `unresolved_callers` field; the field is
omitted when empty, so the existing response shape is unchanged for queries with
no such reference and an empty caller result is never silent. Explore honors the requested
`unresolved_limit` end to end (default `100`, hard max `500`) without a second
fixed slice. Its `context_limits` reports `unresolved_effective_limit` as the
number of unresolved refs the response was allowed to carry: the requested
limit, lowered only when the guaranteed `max_bytes` response budget removes
items the limit would have allowed. `unresolved_budget_shrunk` is true only in
that budget-shrink case; having fewer matching rows than the requested limit
leaves it false and does not lower `unresolved_effective_limit` (for example,
`unresolved_limit=500` with 120 matches reports effective limit 500 and
`unresolved_truncated=false`). Budget shrinking is also reported through
`truncated_response_budget` and `truncated_unresolved_refs`. Candidates are stored normalized in
`code_unresolved_candidates` (`tenant_id`, `project_id`, `unresolved_ref_id` FK
`ON DELETE CASCADE`, nullable `candidate_symbol_id`, `candidate_qualified_name`)
with indexes on `(tenant_id, project_id, candidate_symbol_id)` and qualified
name. The unresolved repository populates it in the same transaction as the
reference, including replacement and `target_removed` conversion; queries use
chunked `IN (...)` lookups (chunks of at most 400 ids) and never `LIKE` scans or
one-`OR`-per-id chains. The legacy JSON `candidates` column is retained for
retry/listing readers.

`POST .../code/explore` (`CodeExploreService`) takes a query, optional focus
symbols/paths and budgets; it runs exact-name anchoring plus FTS5 candidates ->
ranking -> bounded graph expansion -> hash-verified snippets and returns:
`summary`, `relevant_symbols`, `relations`, `call_paths`, `dependencies`,
`anchors`, `anchor_path_status`, `anchor_call_paths`, `unresolved_callers`,
`snippets`, `impact`, `unresolved_refs`, `evidence`, `freshness` and
`context_limits`. The anchoring fields are additive and omitted when the query
names no code-like symbol with a resolved anchor, so an unanchored answer keeps
the previous response shape. Request input is capped: `query` at 2,000 characters,
`focus_symbols` at 20 entries (each at most 512 characters), `focus_paths` at 20
entries (each at most 512 characters, validated as relative paths) and
`unresolved_limit` at 1–500; larger values return `422`. The echoed `query` in
the response is truncated to 200 characters with `context_limits.query_truncated`
set when truncation occurred. Snippets are at most 40 lines and 20 snippets, skip
module/file symbols so whole files are never returned, respect the total
character budget (default 8000), account for marker length before emitting
`STALE` or `[REDACTED]` text (a snippet is skipped rather than exceeding
`max_chars` when the remaining budget is smaller than the marker), are marked
`stale` with text `STALE` when the stored hash differs, and are replaced by
`[REDACTED]` with `redacted: true` when secret-like.

### Exact-name anchoring and anchor call paths (S4, C3)

`explore` scans the query for bounded code-like names before ranking FTS hits
(`code_intel/explore_anchors.py`): camelCase, PascalCase, snake_case identifiers,
dotted paths such as `SpendReporter.report`, backticked names and repository file
paths. Extraction keeps at most `MAX_ANCHOR_NAMES = 8` unique names of at most
`MAX_ANCHOR_NAME_CHARS = 256` characters. Plain lowercase words, numbers and
ordinary prose are not treated as code names.

Each extracted name is resolved through the C2 symbol lookup first: exact
qualified name, exact name, dotted qualified-name suffix, or exact file path for
a path (definitions rank above `module`/`file`/`project` symbols). A dotted name
matches a qualified name case-insensitively when it equals it or when the dotted
suffix starts at a module or path boundary (`/`, `.` or the start), so
`spend.SpendReporter` and `spend.SpendReporter.report` anchor the definitions in
`src/spend.ts` while `pend.SpendReporter` does not match mid-token. Only when that
lookup finds nothing is the C2 segment-tiered search consulted, and only hits in
the exact or exact-segment-sequence tier are accepted; prefix and BM25 matches
never become anchors. Up to `MAX_ANCHORS = 6` anchored definitions are kept in
query order. Anchored definitions are added to `relevant_symbols` before FTS
hits (they never displace an explicit `focus_symbols` entry) and are always
included in the seed set, so an exact-name seed is never displaced by a
higher-scoring unrelated symbol; FTS fills the remaining relevant symbols and
seeds as fallback.

`anchors` lists the resolved anchored definitions in deterministic order.
`anchor_call_paths` contains paths between distinct anchored definitions built
only from existing definitive `CALLS` and `REFERENCES` edges
(`RESOLVED_EXACT`/`RESOLVED_STATIC`); a `NAME_ONLY` or non-definitive reference
never produces an edge or path (S11). Paths are bounded by the query `max_depth`
(hard max 4), `MAX_ANCHOR_PATH_NODES = 128` expanded nodes and
`MAX_ANCHOR_CALL_PATHS = 20` paths, in deterministic anchor order and
shortest-first BFS with the existing edge ordering. `anchor_path_status` is
`found` when at least one definitive path exists, `no_definitive_path` when the
anchored definitions exist but no definitive path exists, and `truncated` when
the response byte budget dropped the `anchors` or `anchor_call_paths` block.
`found` always carries a non-empty `anchors` and `anchor_call_paths` payload; a
genuinely empty `anchor_call_paths` is serialized as `[]` only with
`no_definitive_path`, while a dropped `anchor_call_paths` block is omitted instead
of serialized as an empty list, and `context_limits.dropped_blocks` and the
truncation flags stay consistent with the omitted block. An empty
`anchor_call_paths` never fabricates a path. When no path
exists, the caller-side unresolved references for the anchors (the G1
`unresolved_callers` data, such as `deps.spend.report` for a method target) are
listed in the additive `unresolved_callers` field instead. The new fields are
returned ahead of `snippets`.

The serialized response obeys an overall budget as a guarantee: `max_bytes`
(default 65536 bytes of compact JSON, minimum 4096, hard max 262144; values
below 4096 or above the hard max return `422`). Together with section caps of 30
relevant symbols, 60 call paths, 60 dependency edges and 30 unresolved refs, it
shrinks deterministically and progressively until `response_bytes <= max_bytes`:
(1) lists first from lowest rank/tail (relevant symbols, anchors, call paths,
anchor call paths, dependencies, relations, impact transitive/direct/relations,
unresolved callers, unresolved refs, evidence); (2) summary text and impact
assumptions/roots; (3) snippet text; (4) as a last resort optional response
blocks in the documented order `evidence`, `call_paths`, `dependencies`,
`snippets`, `impact`, `unresolved_refs`, `relations`, `relevant_symbols`,
`anchors`, `anchor_call_paths`, `unresolved_callers`. `freshness`,
`context_limits`, `summary` and `evidence` core fields are never omitted.
`context_limits` reports the final
`response_bytes`, every per-category truncation flag, `truncated_response_budget`,
`truncated_summary`, `truncated_anchors`, `truncated_anchor_call_paths`,
`truncated_unresolved_callers`, `query_truncated`, `unresolved_limit`/
`unresolved_effective_limit`/`unresolved_budget_shrunk`/`unresolved_total`/
`unresolved_truncated` and `dropped_blocks` (wholesale dropped optional blocks).
When the budget drops the `anchors` or `anchor_call_paths` block,
`anchor_path_status` becomes `truncated` and the dropped anchor call paths are
omitted rather than serialized as `[]`.
Property-style tests cover budgets from 4096 bytes to 256 KiB on both corpora and
a dense synthetic project. Graph query endpoints still use the D10 traversal
bounds. Results are deterministic for the same index state.

## Identifier-segment symbol search (S3, C2)

`GET .../code/search` and every internal caller of `search_symbols`
(`explore`, `guide`, `related_tests`) rank symbols through the segment index
before BM25. The pure domain helper `code_intel/identifier_segments.py` splits
identifiers deterministically into lower-cased segments: camelCase and
PascalCase boundaries, acronym runs (`HTTPServer` -> `http`, `server`), digits
(`sha256sum` -> `sha`, `256`, `sum`), and `snake_case`/`kebab-case`/whitespace
separators. The same helper segments the query, so `registerRoot`,
`register_root` and `register root` all produce the same segment sequence and
find the same symbol, and `spend reporter` finds `SpendReporter`.

Ranking tiers sit strictly ahead of BM25 (`code_intel/search_ranking.py`):

1. exact qualified-name or exact name match (case-insensitive);
2. exact segment-sequence match against the symbol name or qualified name
   (`spend reporter` matches `SpendReporter`);
3. segment-aware prefix match (`register` matches `registerRoot`, and a
   multi-segment query may finish with a partial final segment such as
   `formatR` matching `formatReport`; a single lowercase segment must match a
   whole segment, so `const` does not prefix-match `constructor`);
4. BM25 over the symbol's segment index, with the legacy symbol FTS score as
   fallback for matches in signatures, docstrings and paths (for example
   `const` or `entry point`).

Query segment matching also requires every leading query segment (all but the
final one) to match a whole indexed segment, and only the final segment may use
a prefix, so multi-word queries such as `order test` do not match incidental
longer module/path tokens like `orders`. Within a tier, definitions (`class`,
`interface`, `function`, `method`, `property`, `variable`, `constant`,
`type_alias`, `enum`) add a fixed kind bonus over `module`/`file`/`project`
symbols, so an exact name match ranks a definition above a module or file
symbol of the same name; deterministic qualified-name/id tie-breaks still
resolve the remaining ties.

Generated, test and fixture paths (directory names `test`, `tests`,
`__tests__`, `fixture`, `fixtures`, `__fixtures__`, `testdata`, `generated`,
`__generated__`, `gen`, or file-name tokens `test`, `tests`, `spec`, `fixture`,
`fixtures`, `generated`, `min`) carry half weight inside their tier but are
never hidden or filtered out. Within equal tier, path weight and normalized
BM25, results break ties deterministically by qualified name and symbol id.
The search candidate source is bounded (`MAX_SEARCH_CANDIDATES = 500` ranked
candidates); the query is limited to `MAX_SEARCH_QUERY_CHARS = 256`
characters (the HTTP route and the service both reject longer input with
`422`/`CodeQueryValidationError`), a single symbol indexes at most
`MAX_SEGMENTS_PER_SYMBOL = 32` segments of at most `MAX_SEGMENT_CHARS = 64`
characters, and a query contributes at most `MAX_QUERY_SEGMENTS = 32`
segments. The search response shape is unchanged; the existing `score` carries
the composite ranking score. Candidates still require all query tokens (AND
semantics) and keep the existing `kind`, `language`, `path_prefix`, `limit` and
`offset` filters.

## Co-change evidence (S2)

`GET .../code/impact` carries an additional, optional `co_changed` block: a
read-only, advisory signal derived from the local git history of the
authorized project root. It answers which sibling files changed together with
the file that defines the queried symbol, and it is labelled `weak` evidence —
it never enters graph traversal, ranking or freshness, and it never changes any
existing field of the impact response.

Rules:

- The last 30 commits are inspected; a commit that touches more than 64 paths is
  skipped and counted in `skipped_bulk_commits`.
- A sibling file is reported only when it shares at least two inspected commits
  with the anchor file. Files are ordered by shared-commit count descending, then
  by path ascending, and at most five are returned.
- The anchor file itself is never listed, and renames are not followed.
- `label` is always `weak`.

The block is `files`, `reason`, `inspected_commits`, `skipped_bulk_commits` and
`label`. When no files qualify, `files` is empty and `reason` explains why:

| Reason              | Meaning                                                          |
| ------------------- | ---------------------------------------------------------------- |
| `no_co_change`      | History was read but no sibling reached the two-commit threshold |
| `git_unavailable`   | The git executable could not be started                          |
| `not_a_repository`  | The authorized root is not the top level of a git repository     |
| `shallow_history`   | The repository is a shallow clone                                |
| `no_history`        | The repository has no commits yet                                |
| `git_failed`        | git timed out, failed, or produced more output than the bound    |
| `path_outside_root` | The anchor path is not a clean path inside the authorized root   |

Safety properties, enforced in `code_intel/cochange.py`:

- git runs without a shell, with a fixed argument vector, a 5-second timeout and
  a 256 KiB captured-output bound; the process group is killed on timeout or
  overflow;
- the working directory is the authorized root and the root must equal the
  repository top level reported by git, so a parent repository is never used;
- the anchor path must validate as a repository-relative path and canonicalize
  inside the authorized root, otherwise no process runs at all;
- the environment is rebuilt from scratch: inherited `GIT_*` variables are
  dropped, system and global git configuration point at `GIT_CONFIG_NOSYSTEM`/
  `/dev/null`, `HOME` is the root, prompts, optional locks and lazy fetching
  (`GIT_NO_LAZY_FETCH=1`) are disabled and `GIT_CEILING_DIRECTORIES` is the
  root's parent;
- `--no-ext-diff`, `--no-textconv`, `--no-renames` and `core.fsmonitor=false`/
  `core.hooksPath=/dev/null` overrides are passed so repository configuration
  cannot execute code and no hooks run during the read-only walk;
- every git command is unable to reach the network or invoke a credential or
  transport command: `protocol.allow=never`, `credential.helper=`,
  `core.askPass=`, `core.sshCommand=` and `transfer.credentialsInUrl=die` are
  passed, so a promisor remote cannot fetch a missing object; a missing object
  fails the walk and yields `git_failed`;
- only changed file names are read; no file content is captured or stored.

## Verified symbol-to-test mapping (S3)

`GET .../code/impact` carries an additional, optional `related_tests` list: the
test blocks related to the queried symbol, with the line range of each block and
the evidence that relates them. It is read-only over the symbols and definitive
`CALLS` edges the index already stores — no repository file is parsed again and
nothing is written — and it never changes any existing field of the impact
response.

Each entry is `name`, `path`, `start_line`, `end_line` and `evidence`, where
`evidence` is one of:

| Evidence    | Meaning                                                                                          |
| ----------- | ------------------------------------------------------------------------------------------------ |
| `verified`  | A definitive `CALLS` edge (`RESOLVED_EXACT`/`RESOLVED_STATIC`) proves the block calls the symbol |
| `path-only` | Name or path heuristic only; no call proof                                                       |

Rules:

- A test block is an indexed symbol in a test file (a path with a `test`,
  `tests` or `__tests__` directory, or a file name with a `test`/`tests`/`spec`
  token). For Python it is a `test_*` function, or a `test_*` method of a class
  whose name starts with `Test`. For TypeScript/JavaScript it is a function,
  method or constant whose name starts with `test`; `describe`/`it`/`test`
  callback blocks are not indexed as symbols, so they are not reported.
- `verified` requires a definitive `CALLS` edge from the block to the symbol.
  Ambiguous, dynamic and unresolved references are never consulted, so they can
  never produce a `verified` entry; unresolved references never appear in the
  list at all.
- `path-only` is a heuristic match on the indexed test blocks: the block name
  carries every token of the symbol name (case-insensitive, split on
  camelCase/snake_case boundaries), or the test file path carries the tokens of
  the symbol's file stem.
- A block reached by a definitive call keeps `verified`; the same block is never
  listed twice.
- Entries are ordered by evidence (`verified` first), then path, start line, end
  line and name, and at most five are returned.
- When no test block matches, the field is omitted from the response entirely, so
  an impact answer without related tests is byte-identical to the one before
  this field existed.

## Compact code guide (S4)

`POST .../code/guide` (`CodeGuideService`) answers a short natural-language intent
with a compact, byte-budgeted guide for agents. It is read-only, reuses the
existing code search/explore ranking without adding a ranking of its own, keeps
the structured endpoints unchanged, never executes repository code and keeps the
redaction rules of the code query layer.

The request body is `intent` (1–512 characters, blank rejected with `422`) and an
optional `max_bytes` (default `1200`, hard max `4000`; values outside `1..4000`
return `422`). The endpoint registers and authorizes the project exactly like the
other code queries: an unknown project returns `404`, a foreign `tenant_id`
returns `403` before any read, and the optional bearer token applies to it.

The response returns at most three recommended modules or symbols:

- `primary` — the first ranked result, with `qualified_name`, `kind`, `file_path`,
  `start_line`, `end_line`, a ready `read_hint` (`<path>:<start>-<end>`), its
  optional `evidence_token` (S6), its verified `callers` and `tests`, and the
  optional `co_changed` block;
- `secondary` — up to two further results in the same shape;
- `shown`/`total` — results rendered versus ranked matches;
- `partial` and `partial_reason` — `null`, `item_limit` when the three-item cap cut
  matches, or `budget_exhausted` when the byte budget dropped a result, a verified
  block or a reuse rule; omitting the optional evidence token alone is not a cut
  and reports no partial reason;
- `freshness` — the same freshness block every code query response carries;
- `text` — the rendered compact text that fits `max_bytes` exactly.

Evidence per item is only what the index already stores: `callers` are definitive
incoming `CALLS` edges (at most three, ordered by qualified name, file path and
line range), `tests` are the `verified` entries of the related symbol-to-test
mapping (at most three; unresolved, dynamic and ambiguous references are never
consulted) and `co_changed` is the labelled `weak` co-change block (S2), present
only when sibling files qualify. Fields that match the code query redaction are
replaced by `[REDACTED]`, so secret-like text never reaches the answer.

The rendered text is one header line (`freshness: <STATUS>`) followed by whole
lines per item. The budget is applied deterministically: the header and each
item's head line with its read coordinates are reserved before any optional
detail, then the item's `evidence: <token>` line and its other optional blocks
are restored whole, and secondary items are added one at a time in the same way.
An item's reserved unit is its head line alone; the `evidence: <token>` line is
optional detail, so a budget that fits a head but not its token keeps the item
and omits only the token instead of dropping the result. Anything that does not
fit is dropped whole — nothing is cut mid-item — and when even the header exceeds
the budget the text is empty. Rejected input and unauthorized requests write nothing.

## Portable evidence tokens (S6)

A code guide item carries an optional `evidence_token`: a bounded string a parent
agent can hand to a child agent to reference one location without sending any file
contents. The token is additive (an optional `evidence_token` field on each guide
item and one rendered `evidence: <token>` line right after the item head); an item
whose file has no indexed hash, whose indexed coordinates cannot form a token (for
example a non-positive or inverted line range) or whose indexed hash is not 64
lowercase hex characters omits it, never failing the guide, and no structured
endpoint changes shape. The token is a plain integrity-checked string, not a
capability: it grants no access by itself, carries no secret and contains only the
fields below.

Token format: `mnev1.<payload>.<checksum>`, at most 8192 characters. `<payload>`
is unpadded URL-safe base64 of the sorted, compact UTF-8 JSON object

```json
{
  "end_line": 2,
  "path": "pkg/solo.py",
  "project_id": "demo",
  "sha256": "<64 hex>",
  "start_line": 1
}
```

and `<checksum>` is the first 16 hex characters of the SHA-256 over the
length-prefixed fields `("mnev1", project_id, path, start_line, end_line, sha256)` —
the same length-prefixed digest construction used for symbol ids. The token never
contains file contents, and its `sha256` is the indexed file hash from `code_files`.

Revalidation is the read-only endpoint
`POST /v1/projects/{project_id}/code/evidence/validate`, whose body is
`{"token": "<token>"}` (1–8192 characters; empty or longer input returns `422`).
It authorizes the project like the other code queries (unknown project `404`,
foreign `tenant_id` `403`, optional bearer token) and answers `200` with:

| Field                                          | Valid                   | Rejected                                             |
| ---------------------------------------------- | ----------------------- | ---------------------------------------------------- |
| `valid`                                        | `true`                  | `false`                                              |
| `reason`                                       | `null`                  | one typed code below                                 |
| `project_id`, `path`, `start_line`, `end_line` | the token's coordinates | `null`                                               |
| `current_sha256`                               | the file hash now       | the file hash now for `stale_hash`, otherwise `null` |

Typed rejection reasons, checked in this order:

| Reason                | Meaning                                                                                                                                                                                                                                                                                          |
| --------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `malformed`           | Not a well-formed `mnev1` token: wrong part count or version, bad base64 or JSON, a field set that is not exactly the five payload fields, a tampered payload, a checksum that is not 16 lowercase hex characters, a bad checksum or an oversize token; any hostile payload is reported here too |
| `unknown_project`     | A validly checksummed token whose `project_id` is not the path project                                                                                                                                                                                                                           |
| `path_outside_root`   | The token's path is not a clean repository-relative path (absolute, `..`, `.` or `//` segments) or resolves outside the authorized root (a symlink escape is caught before any read)                                                                                                             |
| `stale_hash`          | The file vanished or changed since it was indexed; `current_sha256` carries the file's hash now                                                                                                                                                                                                  |
| `range_out_of_bounds` | The range is not positive, is inverted, or `end_line` exceeds the file's current line count                                                                                                                                                                                                      |

Validation is deterministic and read-only: the parse of a token performs no
filesystem access, bounds the payload size and parse work before decoding, and
answers `200` with `malformed` for any payload it cannot read safely — an integer
with more digits than the interpreter converts, deeply nested input, an unpaired
surrogate escape or bytes that are not valid UTF-8 — instead of failing the
request. Once a token passes the shape and project check the service resolves the
path under the authorized root, streams the file once for its SHA-256 and line
count (never retained or returned), compares the hash with the recorded one, and
then bounds the range. The line count follows the file as editors and `read` see
it: a trailing newline ends the last line instead of starting a new one, a last
line without a trailing newline still counts, and an empty file has zero lines. A
stale, malformed or out-of-root token is rejected and reported, never silently
accepted; no repository code is executed and rejected input changes no stored row.

## Reuse rules and duplicate-helper hints (S5)

The code guide (`POST .../code/guide`) and code impact (`GET .../code/impact`) carry
read-only hints derived from indexed reuse rules and from the symbol index itself;
neither changes any existing field of either response.

**Reuse rules.** A reuse rule is a `convention` memory anchored to an entry file
and an optional symbol, created only through the proposals path (see
[`memory-lifecycle.md`](memory-lifecycle.md#reuse-rules)). The guide attaches the
active rules anchored to a result to its `reuse_rules` list (omitted when empty):
`memory_id`, `text`, `relative_path`, `qualified_name`, `stale` and `symbol_missing`,
at most five per item, in anchor order. A module item receives every rule of its
file; any other symbol receives the rules anchored to that symbol or to the file
without a symbol. The rendered text adds one `reuse-rule: <text>` line per rule,
with ` (revisar: el código cambió)` when the anchor hash no longer matches the
indexed file hash and ` (symbol_missing)` when the anchored symbol disappeared from
`code_symbols`; a rule without markers carries no parenthesized suffix. The stale
marker is the one the context engine already uses for every anchor, so the guide
and context never disagree.

**Duplicate-helper hints.** For an indexed callable (function or method), the
guide and impact report a weak hint when another indexed symbol with the same
`name`, kind, language and signature shape exists in a different file.
`signature_shape` is deterministic: it normalizes whitespace, keeps parameter order
and arity, parameter types, `*`/`**`/`...` spread markers, optional and default
markers and the return annotation, and drops parameter names. Signatures with no
callable shape (a class, a variable without a call) never produce a hint. Hints are
bounded to three, ordered by file path, start line and qualified name, and each is
`label = weak`, `name`, `qualified_name`, `file_path`, `start_line` and `end_line`.
When no duplicate exists the `duplicate_helpers` field is omitted from the impact
response and from the guide item, so an answer without hints is byte-identical to
the one before the field existed. The guide renders them as one
`duplicate (weak): <qualified_name> <path>:<start>-<end>` line per item.

## CLI commands (S5)

The `mnemora code` command group manages registered projects and their index over
HTTP using the existing `/v1/projects/{project_id}/code` routes; it adds no new
endpoints. `--project` falls back to `MNEMORA_PROJECT_ID`, and `--url` accepted by
`memory`, `proposals` and `code` keeps the CLI's loopback-first URL policy,
redirect refusal and proxy bypass.

| Command                                                                                     | HTTP request                                                                           |
| ------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------- |
| `mnemora code register ROOT --project P [--language LANG ...] [--extra-ignore PATTERN ...]` | `PUT /v1/projects/{project}/code` with `root` and optional `languages`/`extra_ignores` |
| `mnemora code index --project P`                                                            | `POST /v1/projects/{project}/code/index`                                               |
| `mnemora code sync --project P`                                                             | `POST /v1/projects/{project}/code/sync`                                                |
| `mnemora code status --project P`                                                           | `GET /v1/projects/{project}/code/status`                                               |

The commands send only the API credential (`Authorization: Bearer`), never the
human decision credential. Human output summarizes the canonical root, languages,
extra ignores and freshness for `register`; run status and file/graph counts for
`index` and `sync`; and freshness, file counts, reasons and the last run for
`status`. `--json` prints the backend response. Terminal escape sequences from
server data are stripped from printed output and remaining control characters are
neutralized. Exit codes are `0` on success, `1` for usage or HTTP errors (the
server's `detail` is shown without credentials) and `2` for connection failures
with a message pointing to `mnemora doctor`.

## HTTP endpoints (S13)

All endpoints are under `/v1/projects/{project_id}/code` and take an optional
`tenant_id` query parameter that defaults to the server tenant
(`MNEMORA_TENANT_ID`, default `default`) and must equal it when supplied;
`project_id` is explicit and every query is isolated by tenant and project. Symbol,
graph and impact endpoints accept `unresolved_limit` (default `100`, hard max `500`),
and `explore` accepts it in its body. Errors use `{"detail": "..."}`.

| Method | Path                             | Purpose                                                                                                          | Success |
| ------ | -------------------------------- | ---------------------------------------------------------------------------------------------------------------- | ------: |
| PUT    | `/v1/projects/{project_id}/code` | Register/update authorized root (`root`, optional `languages`, `extra_ignores`)                                  |     200 |
| POST   | `.../code/index`                 | Full synchronous rebuild                                                                                         |     200 |
| POST   | `.../code/sync`                  | Incremental synchronous sync                                                                                     |     200 |
| GET    | `.../code/status`                | Freshness block plus last run                                                                                    |     200 |
| GET    | `.../code/search`                | Segment-tiered FTS5/BM25 search (`q` ≤ 256, repeated `kind`, `language`, `path_prefix`, `limit` 1–100, `offset`) |     200 |
| GET    | `.../code/symbol`                | Definition by `symbol_id` or `qualified_name`                                                                    |     200 |
| GET    | `.../code/callers`               | Bounded incoming `CALLS`                                                                                         |     200 |
| GET    | `.../code/callees`               | Bounded outgoing `CALLS`                                                                                         |     200 |
| GET    | `.../code/dependencies`          | Bounded module `IMPORTS`/`EXPORTS` (`direction`)                                                                 |     200 |
| GET    | `.../code/inheritance`           | Bounded `EXTENDS` (`direction` both/outgoing/incoming)                                                           |     200 |
| GET    | `.../code/implementations`       | Bounded `IMPLEMENTS` (`direction`)                                                                               |     200 |
| GET    | `.../code/neighborhood`          | Bounded all definitive edges (`direction`)                                                                       |     200 |
| GET    | `.../code/impact`                | Bounded impact plus assumptions, co-change and related tests                                                     |     200 |
| POST   | `.../code/explore`               | Structured bounded context package                                                                               |     200 |
| POST   | `.../code/guide`                 | Compact budgeted code guide for agents                                                                           |     200 |
| POST   | `.../code/evidence/validate`     | Revalidate a portable evidence token                                                                             |     200 |

Error codes:

- `401` missing or invalid bearer token when `MNEMORA_API_TOKEN` is configured,
  with `WWW-Authenticate: Bearer`.
- `403` caller-supplied `tenant_id` differs from the server tenant
  (`{"detail": "tenant not allowed"}`).
- `404` unknown project or unknown symbol.
- `409` another non-stale `RUNNING` index/sync run exists for the project.
- `422` invalid body/query/bounds/unresolved limit/focus list/focus path/explore
  response budget, invalid `search` `path_prefix` (validated like `focus_paths`),
  root missing or not a
  directory on `PUT`, refused root (`project root not allowed: <reason>`), an
  unreadable root (`OSError`, generic `{"detail": "authorized project root cannot be read"}`
  with no server paths), walk/file cap exceeded (`ProjectTooLargeError`), or an
  authorized root that can no longer be listed by `index`/`sync`.
- `500` unexpected internal failure mapped to the generic body
  `{"detail": "internal error"}` (no stack trace, path or file content) and logged
  with `logger.exception` (traceback) plus route name, method and project/tenant ids;
  the logged route, method, `project_id` and `tenant_id` are truncated to 128
  characters with control characters replaced, and query text, request body,
  headers (including `Authorization`) and
  snippets are never logged. Tracebacks may contain server file paths, so logs must
  be treated as sensitive. `PUT` registration and its first freshness check share
  one transaction so a failed registration leaves `code_projects` unchanged.
- `503` SQLite busy/locked on every code endpoint, with `Retry-After: 1` and the
  shared memory storage translation detail (`memory storage is busy; retry later`).
  Rejected requests leave stored rows unchanged; a busy run returns `409` without
  writing a run row.

Example:

```bash
curl -X PUT "http://127.0.0.1:8000/v1/projects/demo/code" \
  -H "content-type: application/json" \
  -d '{"root": "/abs/path/to/project", "languages": ["python", "typescript"]}'
curl -X POST "http://127.0.0.1:8000/v1/projects/demo/code/index"
curl "http://127.0.0.1:8000/v1/projects/demo/code/search?q=User&kind=class&limit=10"
curl "http://127.0.0.1:8000/v1/projects/demo/code/impact?qualified_name=app.models.User&max_depth=2"
curl -X POST "http://127.0.0.1:8000/v1/projects/demo/code/explore" \
  -H "content-type: application/json" \
  -d '{"query": "UserService", "max_snippets": 10, "max_chars": 4000, "max_bytes": 32768}'
curl -X POST "http://127.0.0.1:8000/v1/projects/demo/code/guide" \
  -H "content-type: application/json" \
  -d '{"intent": "where is a user built", "max_bytes": 1200}'
```

## Behavior notes

- The symbol segment FTS table (`code_symbol_segment_fts`) mirrors the
  rowid/id/scope mapping and redaction of `code_symbol_fts`, is maintained in
  the same per-file savepoint, and is rebuilt from `code_symbols` by
  `rebuild_symbol_fts`. Missing segment storage is recreated and repopulated
  from `code_symbols` the same way as the symbol FTS storage.
- FTS5 search storage is shared across tenants/projects. When `code_symbol_fts`
  or its content shadow table is missing, a per-file replace recreates the
  storage and repopulates every tenant/project so no other project loses its
  search rows; a missing shadow index (`idx_code_symbol_fts_content_symbol_id`)
  is recreated once in the same transaction and logged once, falling back to the
  public-table lookup with one warning per connection only if recreation fails.
  An explicit `rebuild_symbol_fts(tenant_id, project_id)` that finds FTS storage
  missing recreates it and repopulates only the requested tenant/project with
  that project's rowids and counts; other tenants/projects keep their
  `code_symbols` rows untouched and must run their own rebuild to restore their
  FTS rows.
- `code.explore` requires `max_bytes` between `4096` and `262144`; values below
  `4096` or above the hard max return `422`. The API validation detail for a
  too-small budget is exactly
  `body.max_bytes: Input should be greater than or equal to 4096`.
- Repository-relative paths (`explore` `focus_paths`, `search` `path_prefix`)
  reject empty, `.` and `..` segments instead of normalizing them: `./src`,
  `a/./b` and `a//b` return `422`. The API details are exactly
  `invalid focus path: relative path contains an invalid segment: '<value>'`
  for `explore` and
  `invalid path_prefix: relative path contains an invalid segment: '<value>'`
  for `search`. Backslashes, spaces, unicode and leading dashes remain legal
  filename characters.
- Both behavior changes are intentional hardening relative to the pre-review
  baseline and are pinned by
  `backend/tests/test_code_query_hardening.py`.

## Known limitations (measured/observed)

- tsconfig `paths`, `node_modules` and package imports remain `UNRESOLVED`
  (`tsconfig_path`/`external_dependency`); no path alias expansion.
- Python dynamic dispatch (`getattr`, `eval`, `exec`, `__import__`,
  `importlib.import_module`) remains `UNSUPPORTED_DYNAMIC`; ambiguous calls stay
  `AMBIGUOUS`. Tree-sitter is not a type checker.
- `CONTAINS`, `TYPE_OF`, `RETURNS`, `INSTANTIATES`, `OVERRIDES` and `parameter`
  nodes are not produced in V1 (D3).
- Code embeddings are postponed (S15, ADR-015); search is segment-tiered
  FTS5/BM25 plus graph relations only.
- Pinned grammar limitation handled by retry: `tree-sitter-typescript` 0.23.2
  misparses a valid generic call whose type argument contains a `typeof import()`
  type query with a string literal, for example
  `importOriginal<typeof import('@/server/backend')>()` (and the
  `foo<import('x')>()` form without `await`). At expression position the
  grammar reads `<` as a relational operator (`binary_expression`) and then
  emits an `ERROR (formal_parameters)` node instead of a `call_expression` with
  `type_arguments`. Both the TypeScript and TSX grammars are affected and the
  same construct parses cleanly in a type annotation or `type` alias. The
  extractor retries once, and only when the first parse has errors, replacing
  the six bytes of the `import` keyword inside that ambiguous type query with a
  same-length identifier before parsing again. String literals, template
  strings and comments are skipped, so their text is never rewritten; names,
  signatures, spans, the stored hash and the stored size are always read from
  the original source bytes. If the retried tree still has errors the original
  error result is kept unchanged, so genuinely broken files (including a broken
  TSX such as `export const A = () => <div>;`) still report `PARTIAL` or
  `PARSE_ERROR` exactly as before. This handles the six
  `apps/web/src/**/*.test.tsx` files and
  `integrations/pi-adapter/test/human-credential.test.ts` in this repository
  without a grammar upgrade; the construct still only parses when it appears
  in the ambiguous `<` expression position, and other pinned-grammar
  misparses remain unhandled.
- Sync retries only precisely affected unresolved references; external-dependency
  references still require a full `index` or a newly added project module
  matching the specifier, and dynamic/unsupported references require a full
  `index`; tsconfig-path references also re-evaluate when changed project paths
  match their specifier (see `docs/benchmarks/code-intel-phase3.md`).
- The MVP is single-tenant local: server-tenant authority plus an optional bearer
  token only. There are no users, per-user permissions or multi-tenant
  authentication; future multi-tenant auth is deferred and must come from the Core,
  never from query parameters. The backend has no file watcher of its own (the
  Pi adapter drives background syncs from its `FILE_CHANGED` events); one
  authorized root per `(tenant_id, project_id)`.
- Benchmark and test evidence are recorded only for the committed fixture corpora,
  this repository's `backend/src`+`apps/web/src`, a synthetic ~1k-file project and
  a synthetic 5,000-file Python/TypeScript project used for the sync scale
  decision; no absolute latency targets are claimed (19.5). The supported project
  size is bounded by the configured caps (`100000` files / `500000` walk entries)
  and by the measured index/freshness costs in
  `docs/benchmarks/code-intel-phase3.md`; incremental sync scopes its resolver
  index to the affected files plus depth-1 direct imports and transitive
  re-export/base-class chains, falling back to the full project index when the
  closure bound (depth 32 or >25% of discovered files) is hit.
