# Phase 3 — Code Intelligence Graph: POC and Benchmark

Date: 2026-12-18 (branch `feat/phase-3-code-intelligence`)

Scope so far: **T1 / S1, S2, S4, S5, S6, S7** POC evidence. T6 extends this file
with the D12 benchmark (indexing time per 1k files, search p50/p95, peak RSS and
`code.explore` payload size).

## POC: pinned grammars, versions and ABI (S1, S4, D2)

Tree-sitter grammars are base dependencies pinned with `==` in `backend/pyproject.toml`
and resolved in `backend/uv.lock`. They ship inside the wheels; nothing is downloaded
during indexing of a private repository (S4). The architecture tests forbid
`tree_sitter*` imports outside `backend/src/mnemora/infra/codeintel/` and require the
grammar adapter to import tree-sitter lazily.

| Package                  | Installed (pinned) | Grammar / language   | Language ABI | Minimum compatible ABI (runtime) |
| ------------------------ | ------------------ | -------------------- | -----------: | -------------------------------: |
| `tree-sitter`            | 0.27.0             | runtime              |           15 |                               13 |
| `tree-sitter-python`     | 0.25.0             | `python`             |           15 |                               13 |
| `tree-sitter-typescript` | 0.23.2             | `typescript`         |           14 |                               13 |
| `tree-sitter-typescript` | 0.23.2             | `tsx`                |           14 |                               13 |
| `tree-sitter-javascript` | 0.25.0             | `javascript`         |           15 |                               13 |
| `tree-sitter-javascript` | 0.25.0             | `jsx` (same grammar) |           15 |                               13 |
| `pathspec`               | 1.1.1              | ignore matching      |            — |                                — |

Runtime ABI window of the installed `tree_sitter` 0.27.0:
`LANGUAGE_VERSION = 15`, `MIN_COMPATIBLE_LANGUAGE_VERSION = 13`. Every grammar ABI
(14 or 15) lies inside that window, so `tree_sitter.Language(capsule)` accepts all of
them.

`backend/tests/test_code_intel_grammars.py` (GREEN):

- asserts the five packages are exactly pinned (`==`) and match the installed
  distribution metadata;
- loads `python`, `typescript`, `tsx`, `javascript` (and `jsx`, which shares the
  JavaScript grammar) through the pinned `tree_sitter` API, asserts the ABI is inside
  the runtime window and that the cached `Language` object is reused;
- parses a tiny snippet per language and asserts a clean tree (`has_error` false), plus
  a broken snippet that reports error nodes.

## POC: fixture corpus parsing (S14, D11)

The committed corpus under `backend/tests/fixtures/code_corpus/` contains
`python_project/` and `typescript_project/` (`.ts`, `.tsx`, `.js`, `.jsx`) with
hand-verified `expected.json` manifests and conventions documented in the corpus
`README.md`. `backend/tests/test_code_intel_corpus.py` validates each manifest
self-consistency (every referenced file exists, spans are inside the file, edges and
unresolved references use only valid kinds/confidences/reasons) and parses every
corpus file with the grammar adapter: the only files reporting syntax-error nodes are
the declared `PARSE_ERROR` and `PARTIAL` files (`app/broken.py`, `app/partial.py`,
`src/broken.ts`, `src/partial.ts`); every other file parses clean.

Secret-looking files (`.env`, `secrets/auth.json`) and the out-of-root symlink are
materialized inside temporary copies by the test fixture builder, never committed.

## T6 / D12 benchmark: code query services, explore and scale baseline

Date: 2026-12-18 (branch `feat/phase-3-code-intelligence`, base commit `981f1b2`
with the T6 working tree, updated after the sync retry-precision and explore
response-budget fixes). Scope: **S10, S11, S13, S15, D10, D12** — measured
baseline for indexing per 1k files, incremental sync of one changed file,
freshness check, search/callers/impact/explore latency, explore payload bytes,
peak RSS and DB size. No absolute latency target is asserted (19.5).

### Machine and environment

| Item        | Value                                                                               |
| ----------- | ----------------------------------------------------------------------------------- |
| CPU         | Intel(R) Core(TM) i5-4200M @ 2.50 GHz, 2 cores / 4 threads                          |
| RAM         | 12,445,396,992 bytes (~11.6 GiB total)                                              |
| OS / kernel | Linux 7.3.8-300.fc45.x86_64 (glibc 2.44)                                            |
| Python      | 3.12.16 (`backend/.venv`)                                                           |
| SQLite      | 3.55.0                                                                              |
| Tree-sitter | 0.27.0 runtime; grammars as pinned in the POC table above                           |
| Script      | `backend/benchmarks/run_code_intel_benchmark.py`                                    |
| Targets     | `showcase` = copy of this repo's `backend/src` + `apps/web/src`; `synthetic` = 1001 |

### Commands

Each target ran in its own foreground command with a hard `timeout 900`, so peak
RSS and DB size are attributable per target:

```bash
timeout 900 backend/.venv/bin/python backend/benchmarks/run_code_intel_benchmark.py --target showcase
timeout 900 backend/.venv/bin/python backend/benchmarks/run_code_intel_benchmark.py --target synthetic
```

`showcase` copies `backend/src` and `apps/web/src` into a temporary authorized root
(121 discovered files; 125 skipped entries). `synthetic` generates 500 Python files
plus one Python package `__init__.py` and 500 TypeScript files (1001 discovered
files, 0 skipped) in a temporary directory. Both runs used the real
`CodeIndexerService`, `FreshnessService`, `CodeQueryService` and
`CodeExploreService` over SQLite with migrations applied. Search/callers/impact/
explore timings include the per-query freshness check exactly as the HTTP path
does; freshness check was measured separately over 5 runs. Search used >= 50
(60) queries, and callers/impact/explore used 50 iterations each. Explore payload
bytes are compact JSON of the `CodeExploreResponse` dataclass (p50 = p95 because
the same index state returns the identical deterministic response). DB size is the
main SQLite file after `PRAGMA wal_checkpoint(TRUNCATE)`.

### Results

| Target    | Files | Index s | Index s / 1k | Sync 1 file s | Freshness p50/p95 ms | Search p50/p95 ms | Callers p50/p95 ms | Impact p50/p95 ms | Explore p50/p95 ms | Explore bytes | Peak RSS MiB | DB MiB |
| --------- | ----: | ------: | -----------: | ------------: | -------------------: | ----------------: | -----------------: | ----------------: | -----------------: | ------------: | -----------: | -----: |
| showcase  |   121 |   3.463 |       28.616 |         0.211 |        43.20 / 48.62 |     38.75 / 45.84 |      51.03 / 55.03 |     51.79 / 61.65 |    133.52 / 145.60 |        36,159 |         55.5 |   4.79 |
| synthetic |  1001 |  26.079 |       26.053 |         0.577 |      179.78 / 184.20 |   180.84 / 219.15 |    185.17 / 215.76 |   185.68 / 206.92 |    232.36 / 291.82 |        48,352 |         56.8 |   7.11 |

Index run totals (both `SUCCEEDED`, 0 errors): `showcase` 1333 symbols, 982 edges,
3313 unresolved refs, 1 duplicate dropped; `synthetic` 4001 symbols, 3500 edges,
1000 unresolved refs. After sync with one changed file, freshness reported
`SYNCED` for both targets.

### Observations

- Indexing measured ~26 s per 1k files at this baseline (pre-R4-005); peak RSS
  stays under 60 MiB and DB size under 8 MiB for ~1k files. The super-linear
  per-file SQL scans behind that cost were later removed in R4-005 (now ~4 s per
  1k files with s/1k flat to 5k files).
- Every query starts with the D8 freshness check. For the synthetic 1001-file root
  that check dominates query latency (~180 ms p50 discovery walk), so search,
  callers and impact p50 sit near the freshness cost; explore adds graph expansion,
  response-budget fitting and hash-verified snippet reads (~232 ms p50). Timings
  are baseline measurements, not targets.
- Incremental sync with one changed file now retries an unresolved reference only
  when its reason is retryable (`target_removed`, `module_not_found`, `no_definition`,
  `multiple_candidates`) and its name/specifier or candidate qualified names match
  a module name, exported symbol name or qualified name of a file created, modified
  with a changed symbol set, deleted or moved in that run; external-dependency and
  dynamic/tsconfig/unsupported references are not retried by sync (only a full
  `index` or a newly added project module matching the specifier can change them).
  Unchanged files whose unresolved refs do not match are neither re-extracted nor
  re-resolved: showcase sync dropped from 3.848 s to 0.211 s and synthetic sync
  from 33.791 s to 0.577 s despite `modified=1` and 1000 external unresolved refs
  remaining on synthetic.
- Explore payloads now obey an overall response budget of 64 KiB serialized JSON by
  default (configurable per request up to 256 KiB, hard max enforced) in addition to
  section caps (30 relevant symbols, 60 call paths, 60 dependency edges, 30 unresolved
  refs, 20 x 40-line snippets) and deterministic tail-first shrinking that never drops
  freshness, summary or `context_limits`. The measured payloads are 36,159 bytes for
  showcase (previously 497,315) and 48,352 bytes for synthetic (previously 48,108).

## R4-004 sync scaling measurement and scoped ProjectIndex decision

Date: 2026-12-18 (branch `feat/phase-3-code-intelligence`). Scope: measure a
synthetic ~5,000-file mixed Python/TypeScript project through full `index` and an
incremental `sync` of one changed file (`backend/benchmarks/run_code_intel_sync_scale_benchmark.py`),
using `resource.getrusage(RUSAGE_SELF).ru_maxrss` for peak RSS and wall time. The
sync phase prepares an indexed database in a child process so the parent's peak
RSS covers only the sync. Both commands ran in the foreground with a hard
`timeout 900`:

```bash
cd /home/j0mendo-d3v/Documentos/Pr0-D3v/Mnemora
timeout 900 backend/.venv/bin/python \
  backend/benchmarks/run_code_intel_sync_scale_benchmark.py --phase index --files 5000
timeout 900 backend/.venv/bin/python \
  backend/benchmarks/run_code_intel_sync_scale_benchmark.py --phase sync --files 5000
```

Machine on these runs: Intel(R) Core(TM) i5-4200M @ 2.50 GHz (4 logical CPUs),
11.6 GiB RAM, Linux 7.3.8-300.fc45.x86_64, Python 3.12.16, SQLite 3.55.0. The
synthetic project has 2,500 Python files + `py/__init__.py` and 2,500 TypeScript
files (5,001 discovered, 0 skipped): 20,001 symbols, 17,500 edges, 5,000
unresolved refs.

| Phase / build                      | Files | Wall s | Peak RSS MiB | Run counts                                                |
| ---------------------------------- | ----: | -----: | -----------: | --------------------------------------------------------- |
| `index` (after R4-005 SQL fix)     | 5,001 | 19.551 |        101.3 | created=5001, symbols=20001, edges=17500, unresolved=5000 |
| `sync` 1 file, full ProjectIndex   | 5,001 |  3.041 |         82.6 | modified=1, symbols=9, edges=4, unresolved=2              |
| `sync` 1 file, scoped ProjectIndex | 5,001 |   2.47 |         52.2 | modified=1, symbols=9, edges=4, unresolved=2              |

For scaling context, the same sync benchmark with 1,001 files measured 0.587 s
and 51.3 MiB peak RSS (pre-scoping), i.e. full-project resolution made both sync
time (~5.2x for 5x files) and peak RSS (51.3 -> 82.6 MiB) grow with unrelated
modules; extrapolating that symbol-index growth to the configured 100,000-file
cap (~0.8 GiB and minutes per one-file sync on this machine) made it unrealistic.
History note: the same `index` measurement on the pre-R4-005 code path was
771.411 s (101.5 MiB, 154.25 s/1k). It was previously attributed to per-file
SQLite WAL commits/fsync under this run's disk, but that explanation did not
account for the 6x per-file slowdown; R4-005 identifies the actual per-file SQL
scan hotspots and records the corrected 19.551 s measurement above. The two
`sync` rows were measured before the R4-005 schema index additions and remain as
the R4-004 history for the scoped `ProjectIndex` decision.

Decision: implemented the scoped incremental `ProjectIndex`. Sync resolution now
loads symbols only for the affected files plus their bounded import/export module
closure (depth 32) while still exposing the complete known-path set to resolvers
for module/path classification; old-state retry lookups query only changed/
deleted paths and candidate symbol ids. Post-change sync returns identical
counts and tables (the fixed-seed property test compares incremental sync with a
fresh full index), drops 5,000-file one-file sync peak RSS from 82.6 to 52.2 MiB
(back to the ~1k-file baseline) and wall time from 3.041 to 2.47 s. Remaining
sync cost is dominated by content-hash discovery over the project's files and
per-file transactions rather than resolver index memory.

Later review correction (R3-scoped-sync-equivalence): the depth-32 closure above
followed only direct import/export edges and did not supply dependency file
extractions, so cyclic base-class, `__init__.py`/barrel re-export chains and
merge-case member calls could differ from a full index. The closure was replaced
by a cycle-safe fixed-point over every resolver-reachable cross-file reference
(see `backend/src/mnemora/infra/sqlite/code_project_index.py` and
`docs/code-intelligence.md`), pinned by corpus (40-step), synthetic and
`backend/src` equivalence tests. The 5,000-file numbers in this historical table
were measured before that correction and were not re-run; dense cyclic graphs can
grow the closure toward the full project.

## R4-005 super-linear full `index` fix and scale re-measurement

Date: 2026-12-18 (branch `feat/phase-3-code-intelligence`, base `f6a6ef6`). Scope:
S9, S14, D7, D12, 19.5. The D12 synthetic generator exposed a per-file cost that
grew ~4x per doubling of project size (6x worse per file at 5k than at 1k);
the target was roughly constant s/1k within ~1.5x between 1k and 5k files.

### Root cause (measured, not fsync)

`backend/benchmarks/profile_code_intel_index.py --sql-profile` plus
`EXPLAIN QUERY PLAN` on the generated project attributed almost all of the cost
to three per-file SQL patterns (all linear in project size, executed per file or
per symbol, hence quadratic overall):

1. `SELECT id, rowid, qualified_name FROM code_symbols WHERE tenant_id = ?
AND project_id = ? AND file_path = ? ORDER BY id` — with `idx_code_symbols_file`
   lacking `id`, the planner preferred the `(tenant_id, project_id, id)` unique
   autoindex to satisfy `ORDER BY id` and scanned every symbol of the project for
   each file.
2. The `INSERT INTO code_symbols ... ON CONFLICT (id) DO UPDATE` upsert — with
   `PRAGMA foreign_keys = ON`, its UPDATE branch checks the child tables; the
   child indexes on `code_edges.source/target`, `code_unresolved_refs.source` and
   `code_symbols.parent` did not lead with `(tenant_id, project_id)`, so each
   symbol update scanned all project rows of those tables (`idx_code_edges_kind`,
   `idx_code_unresolved_name`, `idx_code_symbols_qualified_name`).
3. `SELECT rowid FROM code_symbol_fts WHERE symbol_id IN (...)` — `symbol_id` is
   an UNINDEXED FTS5 column, so every file's stale-row cleanup did a full virtual
   table scan (`SCAN code_symbol_fts VIRTUAL TABLE INDEX 0:`).

The WAL commit cost was measured separately and is linear/small: at 1,001 files
`COMMIT` took 0.503 s total (2,004 commits) before the fix, versus 14.198 s in
the symbol upserts, 3.082 s in the FTS scan and 2.764 s in the file-symbol select.
The fix therefore keeps one transaction per file (atomicity and the
`resolution_pending` crash-repair marker unchanged) and does not batch commits.

### Changes

- Migration 0009 (unreleased, amended in place): `idx_code_symbols_file` now
  includes `id`; `code_edges.source/target`, `code_unresolved_refs.source` and
  `code_symbols.parent` indexes are scoped with `(tenant_id, project_id)` so FK
  checks and cascades are point lookups; `idx_code_symbol_fts_content_symbol_id`
  indexes the FTS5 content shadow table's symbol_id column (`c0`) for the stale
  FTS row lookup (the public FTS schema and search queries are unchanged).
- `SqliteCodeSymbolRepository`: stale FTS rowids are looked up through the indexed
  content table (`code_symbol_fts_content.id`/`c0`), and the upsert no longer
  rewrites immutable `tenant_id`/`project_id` scope columns.
- `backend/tests/test_code_indexer_complexity.py`: deterministic guards (no
  wall clock): per-file `EXPLAIN QUERY PLAN` must have no full scan and no
  scope-only index lookup, and indexing N vs 2N files must use at most 2.2x SQL
  statements, SQLite progress-handler VM steps, extractor calls, resolver calls
  and resolved extractions; re-indexing unchanged content stays idempotent.

### Profiles (cProfile, 2,001 generated files)

Before (104.5 s profiled; 98.064 s unprofiled): `sqlite3.Connection.execute`
88.881 s in 101,130 calls, `_run` 96.744 s, `replace_file_derived` 96.696 s
(4,002 calls), `_resolve_and_store` 88.705 s, `_store_extracted_file` 10.877 s,
`fetchall` 7.135 s (12,012 calls), `resolve_source_path` 2.109 s, `_extract`
1.690 s, discovery 1.384 s. `INSERT INTO code_symbols` alone was 14.198 s for
8,002 calls at 1,001 files and the FTS scan 3.082 s for 2,000 calls.

After (12.980 s profiled; 11.191 s in `_run` at 2,001 files): `sqlite3.execute`
4.375 s in 101,131 calls (linear per-file work), `_resolve_and_store` 5.055 s,
`replace_file_derived` 4.789 s, `_store_extracted_file` 2.778 s,
`resolve_source_path` 2.145 s, `_extract` 1.791 s, discovery 1.384 s; the
per-file plan violations are zero and the VM-step ratio from 51 to 101 files is
~2.0 (was ~3.3 on the old schema).

### Measurements

Same command for each size, foreground with `timeout 900` (5k used `timeout
1800`), peak RSS from `ru_maxrss`:

```bash
for n in 500 1000 2000; do
  timeout 900 backend/.venv/bin/python \
    backend/benchmarks/run_code_intel_sync_scale_benchmark.py --phase index --files $n
done
timeout 1800 backend/.venv/bin/python \
  backend/benchmarks/run_code_intel_sync_scale_benchmark.py --phase index --files 5000
```

Machine: Intel(R) Core(TM) i5-4200M @ 2.50 GHz (4 logical CPUs), 11.6 GiB RAM,
Linux 7.3.8-300.fc45.x86_64, Python 3.12.16, SQLite 3.55.0.

| Files | Seconds |  s/1k | Peak RSS MiB |
| ----: | ------: | ----: | -----------: |
|   501 |   2.003 | 3.998 |         50.7 |
| 1,001 |   3.727 | 3.723 |         56.7 |
| 2,001 |   7.511 | 3.753 |         68.1 |
| 5,001 |  19.551 | 3.909 |        101.3 |

All runs `SUCCEEDED` with the same counts as before (5001: symbols=20001,
edges=17500, unresolved=5000). s/1k is flat from 1k to 5k (1.05x, inside the
~1.5x target). Pre-fix history for the same generator: 501 files 6.363 s
(12.701 s/1k), 1,001 files 24.203 s (24.179 s/1k), 2,001 files 98.064 s
(49.007 s/1k), 5,001 files 771.411 s (154.251 s/1k).

## R5 sync closure narrowing and retry-selection precision

Date: 2026-12-18 (branch `feat/phase-3-code-intelligence`, base commit `02aa200`).
Scope: **S9, S14, D7, 19.5**. The cycle-safe fixed point over every
resolver-reachable reference made one-file sync follow plain import chains
transitively across the whole synthetic project; a modified file's unchanged
member tokens also over-selected every owner with a matching unresolved member
name. The task-reported pre-fix measurement was 15.5 s and 101.9 MiB at 5,001
files.

### What changed

- `backend/src/mnemora/code_intel/indexer.py` (`_SyncClosureBuilder`): sync
  resolution now includes depth-1 direct import/export targets with their
  symbols/exports and expands transitively only along re-export chains
  (Python `from M import X` bindings consulted when M lacks X, package
  `__init__.py`/barrel re-exports, aliases; TypeScript `export * from` /
  `export { x } from`, barrel-of-barrels and cyclic re-exports) and base-class
  `EXTENDS` chains for inherited member lookup. Plain imports of an imported
  module are not followed. Cycles stop at the visited sets; a transitive depth
  over 32 or a closure over 25% of discovered project files falls back to the
  full project index, so correctness never depends on the bound. The exact
  cross-file facts are documented in `code_project_index.py` and pinned by
  `backend/tests/test_code_sync_closure.py`.
- Modified files contribute retry-selection tokens only from symbol identities
  actually added or removed (unchanged methods/functions no longer select
  unrelated unresolved-reference owners).
- `backend/benchmarks/run_code_intel_sync_scale_benchmark.py` now counts
  `extractor_calls`, `resolver_calls` and `resolved_extractions` for both
  phases.
- Equivalence tests were extended (unchanged files kept intact) with
  `test_code_sync_closure.py` (direct-import-only closure, retry precision,
  depth-bound and size-bound fallback) and
  `test_code_sync_equivalence.py::test_adversarial_closure_shapes_match_full_index`
  (5-deep re-export chain, barrel of barrels, base class 3 re-export modules away,
  cyclic re-exports, alias-only import, `src/` layout and moved file). All remain
  green alongside `test_code_sync_equivalence.py`, `test_code_indexer_property.py`,
  both corpora and `backend/src` equivalence.

### Measurements

Commands (each foreground with `timeout 900`):

```bash
cd /home/j0mendo-d3v/Documentos/Pr0-D3v/Mnemora
timeout 900 backend/.venv/bin/python \
  backend/benchmarks/run_code_intel_sync_scale_benchmark.py --phase sync --files 1000
timeout 900 backend/.venv/bin/python \
  backend/benchmarks/run_code_intel_sync_scale_benchmark.py --phase sync --files 5000
```

Machine: Intel(R) Core(TM) i5-4200M @ 2.50 GHz (4 logical CPUs), 11.6 GiB RAM,
Linux 7.3.8-300.fc45.x86_64, Python 3.12.16, SQLite 3.55.0. The pre-fix rows
were measured on the same branch with only the benchmark counters added before
the closure/retry changes.

| Build / files                       | Wall s | Peak RSS MiB | Extractor calls | Resolved extractions | Run counts                                              |
| ----------------------------------- | -----: | -----------: | --------------: | -------------------: | ------------------------------------------------------- |
| before (fixed-point closure), 1,001 |  2.360 |         56.7 |           1,001 |                1,001 | modified=1, symbols=2009, edges=2504, unresolved=502    |
| before (fixed-point closure), 5,001 | 11.417 |        102.4 |           5,001 |                5,001 | modified=1, symbols=10009, edges=12504, unresolved=2502 |
| after (narrow closure), 1,001       |  0.351 |         45.2 |               3 |                    3 | modified=1, symbols=9, edges=4, unresolved=2            |
| after (narrow closure), 5,001       |  1.721 |         53.1 |               3 |                    3 | modified=1, symbols=9, edges=4, unresolved=2            |

At 5,001 files one-file sync is now **1.721 s** (vs the 2.47 s narrower-closure
baseline and 15.5 s / 11.417 s fixed-point regression), within ~2x of the 2.47 s
target (actual ratio 0.70x), and peak RSS dropped from 102.4 to 53.1 MiB.
Extractor invocations for the one-file sync dropped from **5,001 to 3** (changed
`py/mod_0000.py`, its single edge owner `py/mod_4999.py`, and its depth-1 direct
import target `py/mod_0001.py`); the other 5,000 files and plain import chain are
no longer extracted. The same reduction at 1,001 files is 1,001 -> 3
(2.360 s -> 0.351 s). Counts match the pre-regression baseline
(`modified=1, symbols=9, edges=4, unresolved=2`), and equivalence is proven by
the unchanged plus extended sync equivalence/property tests above.
