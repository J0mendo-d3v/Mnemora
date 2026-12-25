# Mnemora / Quipu 0.2.0 — release notes

- **Version:** `0.2.0` (consistent across `backend/pyproject.toml`,
  root/workspace `package.json` files, `contracts/openapi.json` and
  `mnemora --version` / `mnemora version`).
- **What this version adds:**
  - **Memory lifecycle** — kinds and constraints, validity with `as_of` and
    supersede, global preferences, reviewable proposals with human-only
    decisions, risk-tiered approval (Tier 2 auto-apply with a review digest and
    a veto-window undo), bounded evidence excerpts, delete by origin,
    near-duplicate and conflict proposals, code-linked memories (anchors), the
    opt-in session index behind `MNEMORA_SESSION_INDEX=1` and outcome feedback
    with the `reflect` command. Guide: [`memory-lifecycle.md`](memory-lifecycle.md);
    one-week trial checklist: [`mvp-trial.md`](mvp-trial.md).
  - **Curator model** — an optional model that only drafts reviewable proposals,
    with the deterministic rules as the fallback, and its selection in the Pi
    adapter ([`curator-model.md`](curator-model.md)).
  - **Code intelligence** — optional co-change signal, verified symbol-to-test
    mapping, the byte-budgeted code guide with portable evidence tokens and
    reuse rules as anchored Tier 3 proposals
    ([`code-intelligence.md`](code-intelligence.md)).
  - **Evaluation sets** — committed code golden-query set with counterfactual
    ablation ([`code-golden-evaluation.md`](code-golden-evaluation.md)) and
    committed curation evaluation set with model selection
    ([`curator-evaluation.md`](curator-evaluation.md)).
  - **Hardening** — content preservation on ingestion and `409` on a conflicting
    idempotency key, `Host`/`Origin` validation with a local token, adapter
    backend identity verification before sending credentials, a single
    generated secret catalog for Python and TypeScript, and a stable project id
    with an explicit migration.

The 0.1.0 MVP notes follow.

# Mnemora / Quipu 0.1.0 — MVP release notes

- **Version:** `0.1.0` (stable MVP candidate; consistent across
  `backend/pyproject.toml`, root/workspace `package.json` files,
  `contracts/openapi.json` and `mnemora --version` / `mnemora version`).
- **Release date:** 2026-12-22.
- **Branch:** `feat/mvp-closure` (tag created after merge by the repository
  owner).
- **Scope:** technology spec V1.1 section 17.2 A–H; section 17.3 is out of
  scope.
- **Requirement status and evidence:** [`mvp-closure-matrix.md`](mvp-closure-matrix.md)
  and [`release-evidence.md`](release-evidence.md).
- **Security summary:** [`security-review.md`](security-review.md).

## What is included (spec 17.2 A–H)

### 17.2-A — Foundation and operations

- FastAPI backend with typed modules and committed OpenAPI/JSON-Schema
  contracts (`contracts/`), Python 3.12, SQLite with 13 ordered migrations and
  the spec 6.1 connection pragmas.
- `GET /health`, `GET /ready` (database and migration readiness, `200`/`503`),
  `GET /diagnostics` (safe process, database, migration, embedding and vector
  store summaries; no memory content or private paths) and structured JSON
  logs.
- Minimal PIP configuration: per-project profile with channel switches, RRF
  parameters and context budget; `autonomous_decision` and
  `external_models_allowed = true` are rejected. This implements the
  advisor/context subset of spec §14, not the full PIP feature set.
- Minimal read-only console API (`/v1/console/*`) and server-rendered web
  console (dashboard, projects, project code-index state, memories list/detail
  and code explore).

### 17.2-B — Memory foundation

- Memory items with immutable versions, sources, evidence and append-only
  lineage events; states `CANDIDATE`, `ACTIVE`, `UNCERTAIN`, `DEPRECATED` and
  terminal `DELETED` with legal transitions enforced.
- Ingestion Gateway with secret-looking content rejection, deterministic
  exact deduplication and idempotency keys; FTS5/BM25 search; structured
  capture journal (Phase-5 event subset; see [`capture.md`](capture.md)).
- Curator-only memory writes enforced technically with a write capability and
  architecture tests.
- Re-ingest after `DELETED` creates a new memory with new lineage instead of
  reviving the tombstone (migration 0012).
- HTTP maintenance routes `POST /v1/memory/{memory_id}/promote`,
  `/mark-uncertain` and `/deprecate` with audited reasons and retry-safe
  idempotency keys (`409` on conflicting reuse).
- Consent-gated destructive deletion: `POST /v1/memory/{memory_id}/approvals`
  records an append-only approval and audit row; `DELETE /v1/memory/{memory_id}`
  requires `approval_id` plus `idempotency_key`, writes the terminal `DELETED`
  tombstone and physically purges content, versions, sources, evidence,
  embeddings, unshared cache entries and FTS in one transaction, with an audit
  row and retry replay. Missing or mismatched consent returns `403
{"detail": "delete consent required"}`. See [`memory.md`](memory.md) and
  [`retention.md`](retention.md).
- **MVP limitation:** only version 1 is ever written; multi-version history
  updates are deferred and documented.

### 17.2-C — Embeddings and semantic retrieval

- Local Granite 97M Multilingual R2 provider (384 dimensions) on ONNX Runtime
  CPU and OpenVINO, deterministic profiles, exact hash-keyed cache,
  SQLite-Vector exact search and Curator-transaction deletion of vectors and
  unshared cache entries.
- Runtime decision D1 (ONNX INT8) reproduced by the runtime benchmark.
- Semantic retrieval is wired on the real HTTP Context Engine and Advisor
  paths; the provider loads lazily once at application scope, embedding
  indexing is opt-in via `MNEMORA_EMBEDDING_INDEXING_ENABLED`, and missing or
  failing providers degrade observably without failing requests.
  `GET /v1/memory/search` remains BM25-only.
- The optional `embeddings` dependency group is not part of the base install;
  real-model tests are marked `model`.

### 17.2-D — Code Intelligence Graph

- Read-only Tree-sitter extraction and static resolution for Python,
  TypeScript, TSX, JavaScript and JSX; SQLite persistence, FTS5 symbol search,
  unresolved-reference reporting, explicit full `index`, incremental `sync`,
  freshness checks and authorized-root/secret-exclusion hardening.
- Code query endpoints (search, symbol, callers, callees, dependencies,
  inheritance, implementations, neighborhood, impact) and budgeted
  `code.explore`.
- Code embeddings are postponed per spec S15/ADR-015.
- Knowledge Graph and Document Graph are **out of the MVP** by scope decision
  D1 (spec 17.2-D lists only the Code Graph; spec 10.3 defers document
  extractors). The `backend/src/mnemora/knowledge_graph` and
  `backend/src/mnemora/doc_graph` packages are labeled empty placeholders and
  ship no implementation.

### 17.2-E — Context Engine

- Deterministic filtered Context Engine with lexical, semantic and code-symbol
  channels fused by RRF (`k` and weights configurable per profile), byte
  budget guarantee, provenance/citations, truncation pointers and per-channel
  degradation.
- Filters cover project, server-authoritative tenant, origin, state, date,
  language, focus symbols/paths and channel switches.
- **MVP limitation:** permissions are tenant-level only (single server tenant
  plus optional shared bearer token); fine-grained per-user permissions are
  deferred to the Core.

### 17.2-F — Advisor assisted mode

- Deterministic, evidence-based assisted Advisor (no LLM, no network, no
  memory/repository edits) producing structured verdicts with confidence,
  intervention and escalation rules; verdicts and human decisions are
  persisted with append-only audit.
- `autonomous_decision` and external models remain rejected.

### 17.2-G — Native experimental Pi adapter

- Pi extension `@mnemora/pi-adapter` observing lifecycle events in
  observer-only mode, redacting and batching metadata to the capture journal,
  exposing memory/code/advisor/context tools and human-only commands, and
  autostarting a loopback backend with idle self-shutdown and captured backend
  log.
- Verified against a fake host, unit/contract suites and a real-backend
  adapter e2e run. Native load/resilience in a real Pi session (T6) remains
  **pending user validation**; the manual checklist is in
  [`pi-adapter.md`](pi-adapter.md).

### 17.2-H — Minimal UI and evaluation

- Read-only Next.js console plus integral evaluation harness CLI with quality,
  latency, consumption and failure metrics, baseline checks and isolated
  workspaces.
- 3D visualization is not required and not implemented; no write UI, code
  editor or autonomous agents with repository authority are included.

### Security and release hardening

- Database directory `0700` and database/`-wal`/`-shm` files `0600`; loopback
  bind by default and `mnemora serve` refuses a non-loopback bind without
  `MNEMORA_API_TOKEN` before binding or touching the database.
- Mutation body limit: 1 MiB default on `POST`/`PUT`/`PATCH`/`DELETE`, 256 KiB
  for capture events.
- Validation errors are sanitized, unexpected failures return generic `500`,
  logs omit authorization headers, bodies and query text, and no permissive
  CORS headers are sent.
- Python and JavaScript dependency audits and a tracked-file secrets scan found
  no vulnerabilities or real credentials; findings and accepted risks are in
  [`security-review.md`](security-review.md).

## Explicitly out of scope

- Spec 17.3 items (advanced 3D UI, own code editor, active multi-tenant SaaS,
  autonomous agents with repository authority, Redis and microservices).
- Knowledge Graph and Document Graph (decision D1; spec 10.3 deferral).
- Code embeddings (spec S15/ADR-015).
- Core multi-user identity, roles, per-user permissions and tenant provisioning
  (the MVP uses one server-authoritative tenant and an optional shared bearer
  token).
- Write surfaces in the web console and Advisor decisions UI beyond the
  human-only Pi command.
- Automatic backup rotation or background file watchers.

## Known limitations

- **Single-token authentication:** one optional shared bearer token with no
  per-user identity or roles. Delete audit and `MEMORY_DELETED` lineage record
  the approver's `actor` as the actor; there is no separate executor identity.
  Loopback mode without a token logs one warning (`api.unauthenticated`) and is
  documented as an accepted local-development risk.
- **T6 real Pi session pending:** the native adapter has simulated-host and
  real-backend e2e evidence but no real Pi session run yet; that validation is
  user-run and recorded separately from automated results.
- **Migration 0013 amended in place on this branch:** databases created on an
  earlier branch draft that applied the previous `0013_memory_deletion.sql`
  checksum fail migration checksum verification and must be recreated (the
  error message explains this). Released sets from `main` (0011) upgrade
  cleanly to 13.
- **Tree-sitter grammar limitation:** valid TypeScript call expressions with an
  `import(...)` type argument, such as
  `importOriginal<typeof import('@/server/backend')>()`, are misparsed as a
  relational expression by the pinned `tree-sitter-typescript` 0.23.2 grammar.
  The six `apps/web/src/**/*.test.tsx` files using that pattern are recorded as
  partial parse errors (index `PARTIAL`, freshness `DEGRADED`,
  `parse_errors: 6`); top-level symbols are still salvaged. This is a pinned
  grammar limitation, not an extractor logic defect; see
  [`code-intelligence.md`](code-intelligence.md) and
  [`release-evidence.md`](release-evidence.md).
- **Historical reports:** benchmark/evaluation reports dated 2026-12-18/20
  remain as historical snapshots; the release-candidate local runs in
  [`release-evidence.md`](release-evidence.md) supersede them for this release.
- **Security follow-up F12:** dependency-audit and secrets-scan jobs are not yet
  automated in CI; the release review was manual and is documented in
  [`security-review.md`](security-review.md).
- **Migrations and readiness:** `/ready` reports the applied migration count
  (13 for a current database); a database migrated only to an older set is not
  ready until migrations run on startup.
- **Single-tenant request scope and v1 content:** only version 1 memory content
  is written; fine-grained permissions are tenant-level only.

## Upgrade and migration notes

- Fresh install: `apply_migrations` creates a new database at version 13 with
  zero foreign-key violations (verified in `docs/release-evidence.md`).
- Upgrade from the last released set (`main`, migration 0011 `capture`): the
  database upgrades through 0012 (`memory_reappearance`) and 0013
  (`memory_deletion`) to version 13 with zero foreign-key violations.
- Development databases created from the current branch before the 0013
  amendment must be recreated; back up the file first if it contains data you
  need, because the SQLite file also holds memory and audit data.
- Existing backups keep deleted content until they expire; the default backup
  retention policy is 30 days, and post-delete checkpoint/`VACUUM` guidance is
  in [`retention.md`](retention.md).
- Install the CLI and adapter as documented in the root
  [`README.md`](../README.md): from a clone run `./tools/install.sh` (or
  `make install`), or install the backend tool and run `mnemora setup pi`.
  Verify with `mnemora --version` (expected `mnemora 0.1.0`), `mnemora doctor`
  or `make doctor`.

## Memory lifecycle additions

Beyond the MVP scope above, the memory lifecycle adds kinds and constraints,
validity with `as_of` and supersede, global preferences, reviewable proposals with
human-only decisions, risk-tiered approval (Tier 2 auto-apply with a review digest
and veto-window undo), bounded evidence excerpts and delete by origin,
near-duplicate and conflict proposals, code-linked memories (anchors), the opt-in
session index behind `MNEMORA_SESSION_INDEX=1`, outcome feedback with the
`reflect` command, and an optional curator model that only drafts proposals. The
task-oriented guide, command table, API reference, configuration variables,
privacy notes and troubleshooting are in
[`memory-lifecycle.md`](memory-lifecycle.md); the curator model is in
[`curator-model.md`](curator-model.md). Migrations `0014` through `0022` extend a
version-13 database in place; existing memories become kind `fact` and source
trust `UNTRUSTED`, and Tier 2 auto-apply stays disabled until it is enabled per
project.

## Code intelligence additions

On top of the MVP code graph, code intelligence adds: an optional read-only co-change
signal derived from the local git history of the authorized root (`co_changed` on
`GET .../code/impact`, labelled `weak`, never part of ranking); a verified
symbol-to-test mapping (`related_tests` in `impact`, marked `verified` when a
definitive call edge proves the call and `path-only` when only a name or path
heuristic matches); a compact byte-budgeted code guide for agents
(`POST /v1/projects/{project_id}/code/guide`) reporting `shown`/`total` and the
reason when partial; a portable evidence token carried by each guide item and
revalidated by the read-only `POST .../code/evidence/validate` endpoint; reuse
rules created only as anchored Tier 3 proposals (`POST
/v1/memory/proposals/reuse-rules`, `mnemora proposals reuse-rule`) with stale and
`symbol_missing` markers and weak duplicate-helper hints; and a committed
golden-query benchmark with counterfactual ablation (`python -m mnemora.evaluation
code-golden`). Details are in [`code-intelligence.md`](code-intelligence.md), the
memory side in [`memory-lifecycle.md`](memory-lifecycle.md) and the benchmark in
[`code-golden-evaluation.md`](code-golden-evaluation.md). These code intelligence
additions add no database migration: they read the existing code, anchor and memory
tables and add no new writable guide file to the worktree.

## Evidence

- Release-candidate local runs (backend, real-model, migration, evaluation,
  benchmarks, e2e and static checks, with environment and exact commands):
  [`release-evidence.md`](release-evidence.md).
- Requirement-by-requirement state and remaining gaps:
  [`mvp-closure-matrix.md`](mvp-closure-matrix.md).
- Security review, audits and accepted risks:
  [`security-review.md`](security-review.md).
- Deletion and retention policy: [`retention.md`](retention.md).
- Curator, maintenance, consent and delete API: [`memory.md`](memory.md).
