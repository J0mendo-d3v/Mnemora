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

- Indexing is linear per 1k files on this machine (~26 s per 1k files for both the
  repository source mix and the synthetic Python+TS mix); peak RSS stays under
  60 MiB and DB size under 8 MiB for ~1k files.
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
