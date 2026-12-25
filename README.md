# Mnemora / Quipu

Mnemora is a local-first product for persistent memory, organized knowledge, technical
research, recoverable context and decision intelligence. Quipu is its cognitive engine:
it coordinates projects and profiles, memory, evidence retrieval, context, agents,
tools, audit and traceability.

## MVP scope and status

This is the `0.1.0` MVP implementation of technology spec V1.1 section 17.2 A–H
(section 17.3 is out of scope). Release notes are in
[`docs/release-notes.md`](docs/release-notes.md), requirement-by-requirement state
in [`docs/mvp-closure-matrix.md`](docs/mvp-closure-matrix.md) and local validation
evidence in [`docs/release-evidence.md`](docs/release-evidence.md).

The **Code Graph** is the only graph in the MVP (17.2-D). The **Knowledge Graph**
and **Document Graph** are out of the MVP by scope decision D1; their packages
(`backend/src/mnemora/knowledge_graph` and `backend/src/mnemora/doc_graph`) are
labeled empty placeholders and ship no implementation. Native validation in a
real Pi session remains pending user-run evidence; the automated adapter and
real-backend e2e checks are recorded in `docs/release-evidence.md`.

## Repository layout

- `backend/` — Python 3.12 + FastAPI cognitive engine, SQLite infrastructure and
  contract exporter (`src/mnemora`, `tests/`).
- `apps/web/` — Next.js + React + TypeScript interface, contract types and runtime
  validators.
- `contracts/` — generated OpenAPI document (`openapi.json`) and JSON Schema artifacts
  (`schemas/`), committed as the shared machine-readable contract.
- `integrations/pi-adapter/` — experimental Pi extension (`@mnemora/pi-adapter`); it can
  autostart a loopback Mnemora backend when `/health` is down, and the spawned backend
  self-stops after its idle timeout while a manually started backend is never
  self-stopped (`MNEMORA_AUTOSTART=0` disables). Spawned backend stdout/stderr go to
  `${XDG_STATE_HOME:-~/.local/state}/mnemora/mnemora-backend.log` (appended;
  truncated once before a spawn when larger than 1 MiB);
  see [`docs/pi-adapter.md`](docs/pi-adapter.md).
- `odd/` — ODD task specifications and logs.

Documentation index: [`docs/README.md`](docs/README.md). Phase 6 results,
measured evaluation numbers, security model and remaining limits are summarized in
[`docs/phase-6-report.md`](docs/phase-6-report.md). The memory lifecycle feature set
(kinds, validity and `as_of`, supersede, proposals, risk-tiered approval, evidence
excerpts, anchors, the opt-in session index, outcome feedback, `mnemora reflect`,
the command table, the memory/proposal API reference, configuration variables,
privacy notes and troubleshooting) is documented in
[`docs/memory-lifecycle.md`](docs/memory-lifecycle.md). Measured evaluation of
retrieval and curation changes is documented in
[`docs/code-golden-evaluation.md`](docs/code-golden-evaluation.md) (code golden
queries with counterfactual ablation) and
[`docs/curator-evaluation.md`](docs/curator-evaluation.md) (curation set and model
selection); the one-week trial checklist is
[`docs/mvp-trial.md`](docs/mvp-trial.md).

## Install

Prerequisites: `uv` with Python 3.12 and Pi (`pi`).

```bash
uv tool install "git+https://github.com/J0mendo-d3v/Mnemora#subdirectory=backend"
mnemora setup pi
mnemora doctor
```

No clone is required. The first command installs the backend as the `mnemora` CLI
on your `PATH`; `mnemora setup pi` registers the Pi adapter package from
`git:github.com/J0mendo-d3v/Mnemora` (skipping when it is already registered and
never printing your Pi settings) and, when the corresponding environment variable
is unset, generates `~/.local/share/mnemora/api-token` and
`~/.local/share/mnemora/human-token` with mode `0600` in the `0700` data
directory without printing either token; the backend reads both files
automatically. `api-token` authenticates the normal API client (and the Pi
adapter); `human-token` is the local credential a person uses to decide about
memories, sent in the `X-Mnemora-Human` header on proposal apply, reject and undo,
proposal Tier 2 configuration and memory promote, mark-uncertain, deprecate,
delete-approval, delete and delete by origin. The Pi adapter
never reads or sends `human-token`.
`mnemora doctor` prints the installed version and runs read-only checks for `pi`
on `PATH`, adapter registration, port 8000 free or already serving Mnemora
`/health`, and a writable data directory (`~/.local/share/mnemora`). The Pi
adapter and web console read `MNEMORA_API_TOKEN` (or `<data dir>/api-token`) and
the web console also reads `MNEMORA_HUMAN_TOKEN` (or `<data dir>/human-token`);
export them from the token files without printing when you prefer environment
configuration
(`export MNEMORA_API_TOKEN="$(cat ~/.local/share/mnemora/api-token)"` and
`export MNEMORA_HUMAN_TOKEN="$(cat ~/.local/share/mnemora/human-token)"`), and set
`MNEMORA_URL` (default `http://127.0.0.1:8000`) when needed; then run
`/mnemora:status` inside Pi.

For a loopback `MNEMORA_URL` the adapter starts the backend on demand by
resolving, in order: an explicit `MNEMORA_BACKEND_PYTHON` override, an executable
`mnemora` found on `PATH` (`mnemora serve --host <host> --port <port>`, as
installed above), or a repository checkout's `backend/.venv/bin/python -m
mnemora.serve`. If none is found the adapter does not spawn and degrades with
`Mnemora backend not found. Install it with: uv tool install "git+https://github.com/J0mendo-d3v/Mnemora#subdirectory=backend"`.
The spawned backend receives `MNEMORA_IDLE_SHUTDOWN_SECONDS` (from
`MNEMORA_AUTOSTART_IDLE_SECONDS`, default 300 s) and self-stops after that many
seconds without requests; while a session is active the adapter heartbeats
`GET /health` every `max(1 s, idle/3)` seconds so an idle-but-open session keeps
it alive, and a manually started backend is never self-stopped.
`MNEMORA_AUTOSTART=0` disables autostart; `MNEMORA_ADAPTER_MODE=off` disables
capture and tool/command network calls while still registering the disabled
responses. Spawned backend stdout/stderr go to
`${XDG_STATE_HOME:-~/.local/state}/mnemora/mnemora-backend.log` (appended;
truncated once before a spawn when larger than 1 MiB), and the degraded warning
names that log path. Configuration and troubleshooting are in
[`docs/pi-adapter.md`](docs/pi-adapter.md).

Upgrade and uninstall:

```bash
uv tool upgrade mnemora-backend
pi remove git:github.com/J0mendo-d3v/Mnemora
uv tool uninstall mnemora-backend
```

### CLI

The `mnemora` CLI includes `memory`, `proposals`, `reflect` and `code` command
groups that talk to a running backend over HTTP. The backend URL defaults to
`http://127.0.0.1:8000` and can be overridden with `--url` or `MNEMORA_URL`;
`--url` is accepted only by `memory`, `proposals`, `reflect` and `code`. Non-loopback URLs are
refused unless `MNEMORA_ALLOW_REMOTE=1` is set with an HTTPS URL and an API token.
The CLI ignores proxy environment variables and refuses HTTP redirects, so
credentials go only to the validated backend URL.

```bash
mnemora memory list --project demo
mnemora memory show <id> --project demo
mnemora memory search "deploy database" --project demo --as-of 2026-01-01
mnemora memory history database --project demo
mnemora memory promote <id> --project demo --reason "reviewed"
mnemora memory deprecate <id> --project demo --reason "obsolete"
mnemora memory mark-uncertain <id> --project demo --reason "needs confirmation"
mnemora memory delete <id> --project demo --reason "cleanup"
mnemora memory delete-origin <session-id> --project demo --reason "remove this session"

mnemora proposals list --project demo --status PENDING
mnemora proposals show <id>
mnemora proposals apply <id>
mnemora proposals reject <id> --reason "not enough evidence"
mnemora proposals digest --project demo
mnemora proposals undo <id> --project demo --reason "applied by mistake"
mnemora proposals tier2-config show --project demo
mnemora reflect --project demo

mnemora code register /abs/path/to/project --project demo --language python
mnemora code index --project demo
mnemora code sync --project demo
mnemora code status --project demo
```

Every command prints compact human-readable text by default and the backend JSON
response with `--json`; terminal escape sequences from server data are stripped
from output and control characters other than line breaks and tabs are
neutralized. `--project` falls back to `MNEMORA_PROJECT_ID`; when both are unset
the command exits with an error asking for `--project` instead of deriving an id
from the working directory.

The CLI reads credentials the same way as the backend: the API credential comes
from `MNEMORA_API_TOKEN` or `<data dir>/api-token`, and the human credential from
`MNEMORA_HUMAN_TOKEN` or `<data dir>/human-token`. Neither credential is ever
printed. `X-Mnemora-Human` is sent only for human-only actions: proposal apply,
reject and undo, proposal Tier 2 configuration, memory promote, deprecate,
mark-uncertain, delete (approval followed by deletion) and delete by origin.
`mnemora memory delete` requires typing the memory id to confirm unless `--yes` is
passed, and `mnemora memory delete-origin` requires typing the session id.
`mnemora proposals list` and `mnemora proposals show` display each operation's
evidence excerpt, credential-redacted and sanitized. The `code` commands use only
the API credential.

Exit codes are `0` on success, `1` for usage or HTTP errors (the server's detail is
printed without credentials), and `2` when the backend cannot be reached (the
message points to `mnemora doctor`).

### From a clone (contributors)

Prerequisites: `uv` with Python 3.12, Node.js 22, pnpm and, optionally, Pi.

```bash
./tools/install.sh   # backend venv, workspace dependencies and Pi adapter registration
./tools/install.sh doctor   # read-only verification of the installation
# or: make install && make doctor
```

`tools/install.sh` (also wrapped by `make install`) checks the prerequisites with
actionable messages, then runs `uv sync --frozen` in `backend/`, `pnpm install
--frozen-lockfile` at the repository root and `pi install
./integrations/pi-adapter`. It is idempotent, never uses `sudo`, never writes
secrets and never downloads the optional embedding model (`--extra embeddings`
stays manual; see [Embeddings](#embeddings-phase-2)). When `pi` is not on `PATH`
the Pi step is skipped with a notice; `tools/install.sh --no-pi` skips it
explicitly. A successful install prints the next steps: export `MNEMORA_URL`
(default `http://127.0.0.1:8000`) and `MNEMORA_API_TOKEN` only if your backend
uses one, then run `/mnemora:status` inside Pi.

Pi picks up the extension from the local package that `pi install
./integrations/pi-adapter` registers in `~/.pi/agent/settings.json` (`pi list`
shows it). Autostart resolves the backend command as documented above; in a
checkout without the `mnemora` CLI on `PATH` it uses `backend/.venv/bin/python`
(provided by `make install`).

`make doctor` runs `tools/install.sh doctor` read-only and prints one `OK`/`FAIL`
line per check: `backend/.venv/bin/python -m mnemora.serve --help` runs, the
adapter entry and its relative imports resolve, the adapter is registered in
`~/.pi/agent/settings.json` (other settings are never printed), and the loopback
port is free or already serving Mnemora `/health`. It exits non-zero on any
`FAIL`.

Uninstall the local Pi extension with `pi remove ./integrations/pi-adapter` (Pi
1.10 provides `pi remove`; `pi uninstall` is an alias). `make install-test` runs
the shell-level install tests with a temporary `HOME` and fake `uv`/`pnpm`/`pi`
shims.

## Development

Requirements: `uv` with Python 3.12, Node.js 22 and pnpm.

### Backend

```bash
cd backend
uv sync --frozen
uv run pytest
uv run ruff check
uv run ruff format --check
uv run mypy
```

Run the API locally with `uv run uvicorn mnemora.api.app:create_app --factory --host 127.0.0.1 --port 8000 --reload`
(serves `GET /health`, `GET /diagnostics` and the Phase 1 memory endpoints below).
The documented default binds loopback (`127.0.0.1`); `mnemora serve` refuses a
non-loopback `--host` without a configured token (`MNEMORA_API_TOKEN` or the
local `0600` `<data dir>/api-token` generated by `mnemora setup pi`) before
binding or touching the database. Every request validates `Host` against
`allowed_hosts` (`MNEMORA_ALLOWED_HOSTS`; loopback names by default) and rejects
foreign or `null` `Origin` on mutation routes (`POST`/`PUT`/`PATCH`/`DELETE`),
while requests without `Origin` stay allowed. Secure defaults create the data
directory as `0700`, the database plus `-wal`/`-shm` sidecars and local token as
`0600`, enforce a 1 MiB body limit on mutation routes (256 KiB for capture
events), send no permissive CORS headers, return a generic
`500 {"detail": "internal error"}` for unexpected failures and never log
authorization headers, request bodies or query text. See
[`docs/security-review.md`](docs/security-review.md) for audits, accepted risks,
security defaults and how to expose the API or web console with authentication.

### Web

The minimal read-only console (dashboard, projects, memories and code explore)
renders on the server against the console API and the existing read endpoints; see
[`docs/web-console.md`](docs/web-console.md) for pages, environment variables and
the security model.

```bash
pnpm install --frozen-lockfile
pnpm dev          # or: pnpm --filter @mnemora/web dev
pnpm test
pnpm typecheck
pnpm build
```

`apps/web` `dev` and `start` run `next dev -H 127.0.0.1` and
`next start -H 127.0.0.1`, so the console is loopback-only by default. The
console has no user authentication of its own and uses the backend credentials on
behalf of every visitor: do not expose it directly. To serve it beyond
loopback, put an authenticating HTTPS reverse proxy in front (SSO, mTLS or HTTP
Basic auth), keep `MNEMORA_API_TOKEN` and `MNEMORA_HUMAN_TOKEN` (or the `0600`
`api-token` and `human-token` files) server-side, and see
[`docs/security-review.md`](docs/security-review.md) for the backend
`MNEMORA_ALLOWED_HOSTS` and token requirements.

### Memory API (Phase 1)

Phase 1 covers the memory foundation: the `memory_*` lineage schema, original-content
preservation with normalized hash deduplication, idempotent ingestion, FTS5 indexing,
BM25 retrieval and the HTTP surface for ingest, search and lookup. Ingested content is
stored as `observation.content.strip()` (internal whitespace, newlines, indentation,
case, paths and Unicode preserved); normalization (NFKC, casefold, collapsed internal
whitespace) is used only for `content_hash`, so `MAX` and `max` remain duplicates.
Memories stored before this change hold normalized text, original unavailable
(`texto normalizado, original no disponible`), and cannot be restored. `project_id` is an
explicit request parameter. `tenant_id` is optional: when omitted it resolves to the
server tenant (`MNEMORA_TENANT_ID`, default `default`), and when supplied it must equal
that server tenant or the request fails with `403` `{"detail": "tenant not allowed"}`.
Curator writes are exposed through the controlled maintenance, consent and delete
routes below; every successful transition is audited and retry-safe with an
idempotency key (see [`docs/memory.md`](docs/memory.md) and
[`docs/retention.md`](docs/retention.md)).

All `/v1` routes share the same access model: when `MNEMORA_API_TOKEN` is set, or
when the local `<data dir>/api-token` generated by `mnemora setup pi` exists,
every `/v1` route requires `Authorization: Bearer <token>` (`401` with
`WWW-Authenticate: Bearer` otherwise), while `/health` and `/diagnostics` stay open.
The token fails closed at startup: a present but blank or whitespace-only value is a
configuration error, any value containing whitespace or control characters is
rejected (`MNEMORA_API_TOKEN must not contain whitespace or control characters`), a
token shorter than 16 characters is rejected, and a valid token is compared
verbatim. HTTP header parsing trims surrounding whitespace from the `Bearer`
credential, so `Authorization: Bearer   <token>   ` is accepted and compared after
trimming, while case or character differences return `401`. When the token is
unset, local single-user development works unchanged on loopback and startup logs
one warning that says `MNEMORA_API_TOKEN is not set`; `mnemora serve` refuses a
non-loopback `--host` without a token before binding or creating the database.

Actions that decide about memories are reserved to a person through a second
local credential that the Pi adapter does not hold. `MNEMORA_HUMAN_TOKEN` (or the
`0600` `<data dir>/human-token` file generated by `mnemora setup pi`) is loaded by
settings like the API token, fails closed when set but blank, rejects whitespace,
control characters and values shorter than 16 characters, and is compared in
constant time. When configured, `X-Mnemora-Human` is required on proposal apply,
reject and undo, proposal Tier 2 configuration and memory promote, mark-uncertain,
deprecate, delete-approval, delete and delete by origin;
a missing header or wrong value returns `403`
`{"detail": "human action requires the human credential"}` and changes nothing,
and the API bearer token alone never suffices on those routes. Installations
without a human credential keep accepting the API bearer token alone and `GET
/ready` reports `human_credential: "not configured"`. The web console reads
`human-token` server-side; the Pi adapter never reads or sends it. Tenant scope is
server-authoritative: a caller-supplied tenant can never select another tenant.
Multi-user authentication is deferred to the Core and must never come from query
parameters.

- `POST /v1/memory/ingest` — body is an observation with full lineage context plus
  `idempotency_key`. Returns `201` with `{"memory_id", "state", "duplicate": false}`
  for a new memory, or `200` with `duplicate: true` for duplicate content or an
  idempotent replay. Reusing an `idempotency_key` with a different content hash
  returns `409` `{"detail": "idempotency key already used for a different request"}`
  and writes nothing. Invalid input and secret-looking content return `422`.
- `GET /v1/memory/search` — query parameters `q` (non-blank, at most 256
  characters), `project_id` (required), `tenant_id` (optional; defaults to the
  server tenant and must match it when supplied), repeated `states` (default
  `ACTIVE`), `limit` (1–50, default 20) and `offset` (non-negative, default 0).
  Results are BM25-ordered and scoped to the server tenant and requested project;
  `DELETED` memories are never returned. Invalid query parameters return `422`.
- `GET /v1/memory/{memory_id}` — requires `project_id`; `tenant_id` is optional
  with the same server-tenant rule (omitted resolves to the server tenant, foreign
  returns `403`) — and returns the memory with its current version content. A
  malformed or missing memory id or `project_id` returns `422`; missing, `DELETED`
  or out-of-scope memories return `404`; a missing or invalid bearer token returns
  `401` when `MNEMORA_API_TOKEN` is configured. Only version 1 is written in the
  MVP (documented limitation).
- `POST /v1/memory/{memory_id}/promote`, `POST /v1/memory/{memory_id}/mark-uncertain`
  and `POST /v1/memory/{memory_id}/deprecate` — audited Curator maintenance
  transitions (`CANDIDATE`/`UNCERTAIN` → `ACTIVE`; `CANDIDATE`/`ACTIVE` →
  `UNCERTAIN`; `CANDIDATE`/`ACTIVE`/`UNCERTAIN` → `DEPRECATED`). The body requires
  `actor`, `reason` and a non-blank `idempotency_key`, with optional `evidence_ref`;
  `project_id` is required query scope and `tenant_id` follows the same rule as the
  other memory routes. Retrying the same route/memory/key returns the original
  `200` response and writes nothing; reusing a key for a different operation,
  memory or delete approval returns `409 {"detail": "idempotency key already used
for a different request"}`. Invalid transitions return `409`; unknown or
  cross-scope memories return `404`/`403`; `DELETED` memories are never revived.
- `POST /v1/memory/{memory_id}/approvals` — records explicit consent for a
  destructive delete (`201` with `approval_id`, `audit_event_id`, scope actor,
  reason and timestamp) in append-only `memory_approvals` and `audit_events`.
  Body: `actor` (1–128 chars) and `reason` (1–1000 chars); `project_id` query
  required; blank fields or unknown fields return `422`; missing/cross-scope
  memories return `404`/`403` and already-`DELETED` memories return `409`.
- `DELETE /v1/memory/{memory_id}` — consent-gated logical `DELETED` tombstone plus
  physical purge in one transaction: content, all versions, sources, evidence,
  embedding vectors, unshared cache entries and FTS are deleted. Body requires
  `approval_id` and `idempotency_key`; the approval must match tenant, project,
  memory and `DELETE` operation or the route returns `403 {"detail": "delete
consent required"}` and changes nothing. Success returns `200` with `state:
"DELETED"` and writes `MEMORY_DELETED` lineage plus a `memory.delete` audit row
  (approver actor recorded as actor under single-token auth). Retrying with the
  same approval and key replays the original `200`; a new key on an already
  `DELETED` memory returns `409`. Re-ingesting the same content afterwards creates
  a new memory with new lineage.

- `POST /v1/memory/{memory_id}/feedback` — records one outcome (`useful`,
  `dead_end` or `corrected`) once per memory, session and outcome; `corrected`
  also drafts a replacement proposal. `POST /v1/memory/proposals/reflect` drafts
  confidence, conflict and unused-memory review proposals without applying them.
  See [`docs/memory.md`](docs/memory.md) for trust, decay, ranking and bounds.

Error responses share one shape: `{"detail": "..."}`. Invalid input or search
parameters return `422`; tenant violations return `403` `{"detail": "tenant not
allowed"}`; missing or invalid bearer credentials return `401`. When SQLite is locked or busy, the memory endpoints return
`503` with a `Retry-After` header so clients can retry; rejected or unavailable
requests write no rows, versions, sources, evidence, events or search-index entries.

### Embeddings (Phase 2)

Phase 2 adds the embedding foundation: deterministic profiles, an exact (hash-keyed)
embedding cache, a local Granite 97M Multilingual R2 provider on ONNX Runtime CPU, a
SQLite-Vector exact-search store over `embedding_*` tables, Curator deletion of vectors
and unshared cache entries, the retrieval quality harness and semantic search service,
plus non-sensitive embedding fields and provider state in `GET /diagnostics`. The HTTP
Context Engine and Advisor paths enable the semantic channel when a provider is
available, and HTTP ingest indexes vectors when `MNEMORA_EMBEDDING_INDEXING_ENABLED` is
enabled; the provider is loaded lazily once per process and degrades gracefully when
absent. `GET /v1/memory/search` remains BM25-only. See
[`docs/embeddings.md`](docs/embeddings.md) for profiles, cache key, deletion rules and
measured baselines.

The optional `embeddings` dependency group is never part of the base install; the base
test suite passes without it, and real-model tests are marked `model` and skip when the
model or extras are absent:

```bash
cd backend
uv sync --extra embeddings
```

Model files live outside the repository at
`~/.local/share/mnemora/models/granite-embedding-97m-multilingual-r2/<revision>/` with the
revision pinned in `backend/embedding-manifest.json`; no model binaries are committed.
Fetch exactly the manifest-pinned files with size and sha256 verification:

```bash
cd backend
uv run --extra embeddings python -m mnemora.infra.embeddings.download
```

The command exits non-zero if any downloaded file fails manifest size/sha256 verification
(`--manifest` and `--model-root` override the defaults).

Run the benchmarks and real-model tests:

```bash
# Retrieval quality on the committed es / technical en / code corpus
uv run --project backend --extra embeddings python backend/benchmarks/run_quality_benchmark.py
# Runtime load/memory/latency comparison (ONNX FP32, ONNX INT8, OpenVINO INT8)
uv run --project backend --extra embeddings python backend/benchmarks/run_runtime_benchmark.py
# Vector-store scale benchmark
uv run --project backend --extra embeddings python backend/benchmarks/run_vector_scale_benchmark.py --size 10000
# Real-model tests (skipped without model files or the optional group)
cd backend && uv run --extra embeddings pytest -m model -q
```

Measured reports live in [`docs/benchmarks/embedding-phase2.md`](docs/benchmarks/embedding-phase2.md)
and [`docs/benchmarks/vector-store-phase2.md`](docs/benchmarks/vector-store-phase2.md).
`GET /diagnostics` reports embedding table presence, profile/vector/cache counts, model
manifest verification (without loading the model), the model directory name and the
active runtime/precision when configured; it exposes no memory content or private paths.

### Code Intelligence API (Phase 3)

Phase 3 adds a static code intelligence graph for Python and
TypeScript/TSX/JavaScript/JSX: Tree-sitter extraction and resolution, SQLite
persistence (migration 0009), authorized-root registration, explicit `index` and
incremental `sync`, freshness checks, bounded graph queries and structured
`code.explore` context packaging. Code embeddings are postponed (S15, ADR-015).
Full architecture, node/edge kinds, confidence semantics, limits and known
limitations are documented in [`docs/code-intelligence.md`](docs/code-intelligence.md).

All endpoints live under `/v1/projects/{project_id}/code` and accept an optional
`tenant_id` query parameter: when omitted it defaults to the server tenant
(`MNEMORA_TENANT_ID`, default `default`), and when supplied it must equal that server
tenant or the request fails with `403` `{"detail": "tenant not allowed"}`.

- `PUT /v1/projects/{project_id}/code` — register or update the authorized root
  (canonicalized realpath, must exist and be a directory), optional `languages`
  and `extra_ignores`. Invalid input returns `422`; dangerous roots (`/`, system
  directories, the home directory itself, sensitive `~/.ssh`-style directories,
  the SQLite database directory, or roots outside a configured allowlist) return
  `422` with `{"detail": "project root not allowed: <reason>"}`. An unreadable root
  (`OSError`) returns a generic `422` without echoing server paths. Registration and
  its first freshness check are atomic, so a failed request leaves no project
  row. Discovery/freshness walks are bounded by `MNEMORA_CODE_MAX_WALK_ENTRIES`
  (default `500000`) and `MNEMORA_CODE_MAX_FILES_PER_PROJECT` (default `100000`);
  over-cap `PUT`/`index`/`sync` return `422`, while `status`/queries/`explore`
  report freshness `DEGRADED` with reason `walk_limit_exceeded`. Optional
  `MNEMORA_CODE_ALLOWED_ROOTS` is a colon-separated allowlist (empty = none).
  `MNEMORA_CODE_FRESHNESS_CACHE_MS` (default `0` = live freshness check on every
  query) opts into a per-process bounded freshness cache; cached freshness blocks
  report `cached: true` and `age_ms` and are invalidated by `index`, `sync`, `PUT`
  or TTL expiry.
- `POST .../code/index` and `POST .../code/sync` — synchronous full rebuild and
  incremental content-hash sync; sync retries only unresolved refs plausibly
  affected by changed/created/deleted/moved files (external-dependency and dynamic
  refs require a full index or a matching new module) and returns run status, all
  counts, error/skip lists and freshness. Unknown project `404`, busy run `409`,
  unlistable root `422`.
- `GET .../code/status` — freshness block (`SYNCED`/`PENDING`/`DEGRADED` with
  counts) plus the last run.
- `GET .../code/search` — BM25 symbol search with `kind`, `language`,
  `path_prefix`, `limit` and `offset` filters; `path_prefix` uses the same
  relative-path validation as `focus_paths` (`422` on traversal or absolute
  values).
- `GET .../code/symbol`, `/callers`, `/callees`, `/dependencies`,
  `/inheritance`, `/implementations`, `/neighborhood` and `/impact` — bounded
  traversals (default `max_depth=2`/max 4, `max_nodes=200`/max 500,
  `max_edges=500`/max 1000) over definitive edges only; ambiguous/unresolved/
  dynamic refs are reported separately and never traversed as edges. Every
  response caps unresolved refs with `unresolved_limit` (default `100`, hard max
  `500`; above returns `422`) and reports `unresolved_total` and
  `unresolved_truncated`.
- `POST .../code/explore` — structured S11 response with a guaranteed overall
  serialized JSON budget (`max_bytes`, default 65536, min 4096, max 262144;
  section caps 30 relevant symbols, 60 call paths, 60 dependency edges, 30
  unresolved refs, 20 x 40-line snippets): summary, relevant symbols, call
  paths/dependencies, hash-verified bounded snippets (character budget that
  accounts for `STALE`/`[REDACTED]` marker length before emitting, `STALE` marker
  when changed, `[REDACTED]` for secret-like content), impact with assumptions,
  unresolved refs, freshness, evidence/provenance and context limits reporting
  `response_bytes`, per-category truncation flags, `truncated_response_budget`,
  `truncated_summary`, `query_truncated`, `unresolved_limit`/
  `unresolved_effective_limit`/`unresolved_budget_shrunk`/`unresolved_total`/
  `unresolved_truncated` and `dropped_blocks`. Requests cap `query` at 2,000
  characters (echoed truncated to 200 with `query_truncated`), `focus_symbols` at
  20 entries × 512 chars and `focus_paths` at 20 entries × 512 chars (`422`
  above). Shrinking is deterministic and progressive: lists first (lowest rank
  first), then summary/impact text and assumptions, then snippet text, then
  optional blocks in the documented order `evidence`, `call_paths`,
  `dependencies`, `snippets`, `impact`, `unresolved_refs`, `relations`,
  `relevant_symbols`; `freshness`, `context_limits`, `summary` and `evidence`
  core fields are never dropped.

Errors always use `{"detail": "..."}`. Unexpected failures return `500` with the
generic body `{"detail": "internal error"}` (response bodies never include paths or
file content; the unexpected exception is logged with `logger.exception` traceback
plus route name, method and project/tenant ids — the logged route, method,
`project_id` and `tenant_id` are truncated to 128 characters with control
characters replaced, and query text,
request body, headers such as `Authorization` and code snippets are never logged;
tracebacks may contain server file paths, so logs must be treated as sensitive).
SQLite lock/busy returns `503` with
`Retry-After: 1` via the shared translation on every code endpoint, and rejected
requests write no rows. POSIX filenames with backslashes, spaces,
unicode or leading dashes are indexed normally; `.` and `..`/empty segments are
rejected (`422`) in `focus_paths` and `path_prefix`; undecodable names are
skipped and counted as `invalid_name`.
See the measured D12 benchmark numbers in
[`docs/benchmarks/code-intel-phase3.md`](docs/benchmarks/code-intel-phase3.md).

### Advisor, Profiles and Context Engine API (Phase 4)

Phase 4 adds the assisted Advisor, per-project profiles and the minimal Context
Engine. The Advisor is deterministic and evidence-based: it never calls an LLM,
never opens a network connection, never modifies memory or repositories, and
always keeps `authority_required = USER`. Autonomous mode and external models
are rejected in this phase. See [`docs/advisor.md`](docs/advisor.md) for the
dictamen fields, confidence/intervention/recommendation rules, persistence,
audit and threat model, and [`docs/context-engine.md`](docs/context-engine.md)
for channels, filters, RRF calibration, byte budget, provenance and
`context_hash`.

All new routes use the same access model as the rest of `/v1`: optional bearer
token (required when `MNEMORA_API_TOKEN` is configured), server-authoritative
tenant (foreign `tenant_id` returns `403`), `{"detail": ...}` errors, `422` for
invalid input, `409` for conflicts, `404` for out-of-scope verdicts, generic
`500` boundary and `503` with `Retry-After: 1` when SQLite is busy.

| Method | Path                                         | Purpose                                                   |
| ------ | -------------------------------------------- | --------------------------------------------------------- |
| `POST` | `/v1/advisor/evaluate`                       | Evaluate a question and persist a `PROPOSED` verdict      |
| `GET`  | `/v1/advisor/verdicts/{verdict_id}`          | Read one verdict (`project_id` query required)            |
| `GET`  | `/v1/advisor/verdicts`                       | List project verdicts (`status`, `limit` 1-100, `offset`) |
| `POST` | `/v1/advisor/verdicts/{verdict_id}/decision` | Record `ACCEPT` or `REJECT` (server actor `api-user`)     |
| `GET`  | `/v1/projects/{project_id}/profile`          | Effective profile plus `stored` flag                      |
| `PUT`  | `/v1/projects/{project_id}/profile`          | Update profile; increments version and audits             |
| `POST` | `/v1/context/build`                          | Provisional context package plus diagnostics              |

`POST /v1/advisor/evaluate` accepts `project_id`, `question` (1-4000
characters), up to 10 `alternatives` (id/title up to 200, description up to
2000 characters), `impact` (`LOW` default, escalating classes force
`ESCALATION`) and `context_budget_bytes` (2048-131072). Its response includes the
verdict id, status `PROPOSED`, the full dictamen, intervention level,
`context_hash`, citations, PIP version, generator id/version and a diagnostics
summary. Decisions record `outcome` (`ACCEPT` or `REJECT`) and `reason` up to
1000 characters; a second decision returns `409`. Profile guards reject
`autonomous_decision` and `external_models_allowed = true` with `422`. The
provisional context endpoint applies state, source, date, language, focus and
channel filters before retrieval, respects the UTF-8 byte budget with
truncation flags and recoverable pointers, and never returns another tenant or
project. Audit events store identifiers and digests only, never question text,
memory content or decision reason text. Evaluation, decisions and context build
leave every `memory_*`, `embedding_*` and `code_*` table unchanged.

### Capture Journal and Readiness API (Phase 5 backend)

Phase 5 backend adds the append-only capture journal that receives redacted
lifecycle events from the Pi adapter, plus a database readiness probe. The
journal is metadata-only and writes only `capture_*` tables; memory, code,
embedding and advisor tables are never modified. See
[`docs/capture.md`](docs/capture.md) for the event model, redaction rules,
idempotency, watermarks, snapshot projection and HTTP examples.

All `/v1/capture` routes use the same bearer token and server-authoritative
tenant rules as the rest of `/v1`. `GET /ready` is unauthenticated like
`GET /health`, opens the database, runs `SELECT 1` and verifies that migrations
match the latest packaged version.

| Method | Path                                         | Purpose                                                       |
| ------ | -------------------------------------------- | ------------------------------------------------------------- |
| `POST` | `/v1/capture/events`                         | Append an idempotent batch of 1-100 redacted events           |
| `GET`  | `/v1/capture/sessions`                       | List project sessions (`limit` 1-100, `offset` to 10,000)     |
| `GET`  | `/v1/capture/sessions/{session_id}/snapshot` | Deterministic compact session snapshot (`project_id` query)   |
| `GET`  | `/ready`                                     | Database and migration readiness (`200`/`503`, `Retry-After`) |

`POST /v1/capture/events` accepts 1 to 100 events, each up to 4 KiB
serialized, with a 256 KiB serialized request body limit (`413` above it).
Domain validation failures return sanitized `422` field messages without
echoing values; duplicate resends return `200` with duplicate counts and no
new rows; unknown or cross-scope snapshots return `404`; SQLite lock/busy
returns `503` with `Retry-After: 1`. `GET /ready` returns
`{"status": "ready", "migrations": N}` or `503` with
`{"status": "not_ready", "reason": "database"|"migrations"}` and never
exposes paths or exception text.

### Contracts

Regenerate the OpenAPI document, JSON Schemas (including the memory API request,
response and error contracts) and TypeScript types:

```bash
cd backend
uv run python -m mnemora.contracts.export

cd ..
pnpm contracts:generate
```

Check that committed artifacts match the backend models:

```bash
cd backend
uv run python -m mnemora.contracts.export --check

cd ..
pnpm contracts:check
```

### Pi Adapter (Phase 5)

The experimental Pi adapter is the workspace package `integrations/pi-adapter`.
It observes Pi lifecycle events (observer mode only), sends redacted metadata to
the capture journal, and exposes grouped memory, code, advisor and context
tools plus human-only commands. Install and configuration, the threat model,
troubleshooting and the manual real-session checklist are documented in
[`docs/pi-adapter.md`](docs/pi-adapter.md); the capture journal API lives in
[`docs/capture.md`](docs/capture.md).

```bash
pnpm --filter @mnemora/pi-adapter test
pnpm --filter @mnemora/pi-adapter test:e2e   # needs backend/.venv/bin/python
```

### Checks

`make contracts`, `make backend-test`, `make web-test`, `make adapter-test`,
`make adapter-e2e` and `make check` wrap the commands above.
