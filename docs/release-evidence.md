# Release candidate evidence (T7, S7)

- **Date:** 2026-12-22
- **Branch / base:** `feat/mvp-closure` at
  `8a5de56262d314620f725a24b82dab5505bbb4d6` plus the uncommitted T7 changes
  described in this repository state (no commit or push was performed).
- **Evidence type:** all results below are **local runs** on the candidate
  working tree. No CI job was triggered for this record; the CI column in the
  comparison notes identifies results that existed previously in repository
  documentation and were **not** re-run remotely. Historical reports dated
  2026-12-18/20 remain untouched under `docs/benchmarks/`.
- **S7 rule:** nothing below is inferred from a historical report; every
  "local run" line is an executed command with its observed output.

## Environment

- **CPU:** Intel(R) Core(TM) i5-4200M CPU @ 2.50GHz (4 logical CPUs)
- **RAM:** 12,445,388,800 bytes (~11.6 GiB visible)
- **OS / kernel:** Fedora Linux 45, `Linux 7.3.8-300.fc45.x86_64`
  (`Linux-7.3.8-300.fc45.x86_64-x86_64-with-glibc2.44`)
- **Python:** 3.12.16, `uv` 0.14.0
- **SQLite:** 3.55.0
- **Node.js:** v22.23.5, `pnpm` 12.29.0
- **Embedding extras for model tests/benchmarks:** installed with
  `uv run --extra embeddings` (`onnxruntime` 1.32.0, `openvino` 2026.5.1,
  `tokenizers` 1.0.0, `huggingface_hub` 2.8.0); pinned Granite model revision
  `d0638e6c9b1f30388df3fd3187951b547c422883` present on disk.
- **Worktree:** all commands ran with temporary databases/outputs; no historical
  benchmark report or `docs/benchmarks/evaluation-baseline.json` was overwritten.

## Part A fixes

- `cd backend && uv run pytest tests/test_sqlite_connection.py tests/test_serve.py -q`
  — **22 passed**, exit `0` (chmod warning/continue behaviour and bind/config
  tests). RED was observed first: both chmod-rejection cases raised
  `PermissionError`/`OSError` from `connect()` before the fix.
- `cd backend && uv run pytest tests/test_memory_reappearance_migration.py -q`
  — **9 passed**, exit `0` (asserts latest version `>= 13` and migration 13
  applied instead of pinning exactly 13).
- Part A.4 live HTTP verification is recorded in
  [`security-review.md`](security-review.md#mutation-body-limit-verification-t7-update-to-f3).
  Result: legitimate payloads up to 832,381 bytes were accepted on unlisted
  mutation routes; a 1,048,577-byte body returned `413`.

## Backend tests (local run)

| Scope              | Exact command                                                | Observed result                                                                   |
| ------------------ | ------------------------------------------------------------ | --------------------------------------------------------------------------------- |
| Full backend suite | `cd backend && uv run pytest`                                | **1349 passed** in 180.25s, exit `0`                                              |
| Real-model tests   | `cd backend && uv run --extra embeddings pytest -m model -q` | **11 passed**, exit `0` (`Installed 14 packages in 219ms`; model present offline) |
| Migration suites   | `cd backend && uv run pytest tests/test_*migration*.py`      | **66 passed** in 2.97s, exit `0`                                                  |

Earlier, before the optional `embeddings` extra was installed, the full suite
was `1339 passed, 10 skipped, 1 warning in 166.58s` (exit `0`). After installing
the extras, `tests/test_context_api.py::test_context_build_keeps_semantic_unavailable_without_provider`
failed because the default provider loaded the now-available model instead of
being unavailable. The test was fixed to inject
`embedding_provider_factory=lambda: None`; the focused rerun
`cd backend && uv run pytest tests/test_context_api.py -q` was **22 passed** and
the final full rerun above is **1349 passed**.

### Migrations: clean install and upgrade from the last released set

An inline `cd backend && uv run python - <<'PY'` script (using
`TemporaryDirectory`) applied `apply_migrations` to a fresh SQLite database and
then to a second database first migrated with the 11 migration files extracted
from `main` (`git -C .. show main:backend/src/mnemora/infra/sqlite/migrations/...`):

```text
clean_install: MigrationState(applied_count=13, latest_version=13, latest_name='memory_deletion') fk_violations= 0 versions= [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13]
released_base_files= ['0001_initial.sql', '0002_memory.sql', '0003_memory_idempotency.sql', '0004_memory_fts.sql', '0005_memory_idempotency_state.sql', '0006_embedding_cache.sql', '0007_embedding_vectors.sql', '0008_memory_version_embedding_hash.sql', '0009_code_graph.sql', '0010_advisor.sql', '0011_capture.sql']
upgrade_from_main: MigrationState(applied_count=11, latest_version=11, latest_name='capture') -> MigrationState(applied_count=13, latest_version=13, latest_name='memory_deletion') fk_violations= 0 versions= [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13]
```

Exit `0`; both paths report zero foreign-key violations.

## Evaluation harness (local run vs historical 2026-12-20)

Local command (output kept in `/tmp`, historical baseline/report not modified):

```bash
cd backend
timeout 900 uv run python -m mnemora.evaluation run --out /tmp/mnemora-evaluation-t7
```

Observed: exit `0`; report
`/tmp/mnemora-evaluation-t7/evaluation-20261222T130739Z.json`,
`embedding_mode: local_onnx`, machine CPU `Intel(R) Core(TM) i5-4200M CPU @
2.50GHz`, Python `3.12.16`. Quality metrics were identical to the historical
2026-12-20 baseline (`docs/benchmarks/evaluation-phase6.md` /
`docs/benchmarks/evaluation-baseline.json`):

| Metric                                                 |                  Local 2026-12-22 |             Historical 2026-12-20 |
| ------------------------------------------------------ | --------------------------------: | --------------------------------: |
| `code_recall_at_5` / `at_10` / `mrr`                   |          1.0000 / 1.0000 / 1.0000 |          1.0000 / 1.0000 / 1.0000 |
| `context_recall_at_5` / `at_10` / `mrr` / `ndcg_at_10` | 0.8500 / 0.9700 / 0.9467 / 0.8987 | 0.8500 / 0.9700 / 0.9467 / 0.8987 |
| `memory_recall_at_5` / `at_10` / `mrr`                 |          0.9643 / 0.9821 / 1.0000 |          0.9643 / 0.9821 / 1.0000 |
| Failures `total` / `degraded` / `rejected` / `crashed` |                     5 / 2 / 3 / 0 |                     5 / 2 / 3 / 0 |
| `peak_rss_mb` / `embedding_model_rss_delta_mb`         |                  452.0 / 320.1445 |               451.2109 / 320.1992 |
| `database_mb`                                          |                            0.7422 |                            0.7070 |

Latency on that first local run was higher than historical on a loaded shared
machine (`memory_ingest` p95 29.3288 ms vs 11.9824 ms, `code_explore` p95
22.9589 ms vs 16.1691 ms, still inside the `--check` tolerance).

Baseline comparison command (`--check`, historical baseline read-only):

```bash
cd backend
uv run python -m mnemora.evaluation run --check --out /tmp/mnemora-evaluation-t7-check
```

- Attempt 1 (`/tmp/mnemora-evaluation-t7-check`): exit `1`, regression
  `time.memory_ingest.p95_ms` 36.6054 > 35.9472 ms.
- Attempt 2 (`/tmp/mnemora-evaluation-t7-check2`): exit `1`, regressions
  `time.context_build.p95_ms` 13.1849 > 12.8385 ms and
  `time.memory_ingest.p95_ms` 40.0167 > 35.9472 ms.
- Diagnosis: concurrent desktop/background load on the shared machine (p50
  `memory_ingest` rose from historical 10.805 ms to 13.768 ms in attempt 1 and
  15.252 ms in the first evaluation run). No code, test or baseline tolerance was changed.
- Attempt 3 (`/tmp/mnemora-evaluation-t7-check3`): exit `0`; quality and
  failure counts identical to baseline, p95 latencies `capture_ingest`
  0.4034 ms, `code_explore` 10.0503 ms, `context_build` 4.3434 ms,
  `memory_ingest` 13.2522 ms, `memory_search` 0.4724 ms — all within the
  existing baseline tolerances.

## Backend benchmarks (local run vs historical 2026-12-18/20)

All commands ran from the repository root in the foreground with `timeout 900`
and exited `0`. Historical reports under `docs/benchmarks/` were not written to
(the context-relevance script was redirected to `/tmp` with `--output`).

### Embedding quality and runtime

```bash
timeout 900 uv run --project backend --extra embeddings python backend/benchmarks/run_quality_benchmark.py
timeout 900 uv run --project backend --extra embeddings python backend/benchmarks/run_runtime_benchmark.py
```

- Quality metrics matched the historical `docs/benchmarks/embedding-phase2.md`
  table exactly for ONNX FP32, ONNX INT8 and OpenVINO INT8: Recall@5 `0.9524`,
  Recall@10 `0.9762`, MRR `1.0000`; nDCG@10 `0.9797` / `0.9788` / `0.9797`.
  Cross-runtime agreement values also matched (FP32↔INT8 mean cosine `0.9586`,
  FP32↔OpenVINO `0.99985`, INT8↔OpenVINO `0.95875`).
- Runtime measurements (local vs historical):

| Runtime       | Load s local / hist | Peak RSS MiB local / hist | Short p50 ms local / hist | 512-tok p50 ms local / hist | Short batch texts/s local / hist |
| ------------- | ------------------- | ------------------------- | ------------------------- | --------------------------- | -------------------------------- |
| ONNX FP32     | 0.904 / 0.807       | 946.2 / 946.0             | 19.131 / 12.58            | 426.777 / 382.55            | 120.31 / 127.06                  |
| ONNX INT8     | 0.331 / 0.303       | 629.4 / 640.1             | 10.169 / 9.85             | 435.415 / 400.59            | 116.91 / 121.31                  |
| OpenVINO INT8 | 0.613 / 0.594       | 833.9 / 837.4             | 14.621 / 14.24            | 426.492 / 412.17            | 88.43 / 96.35                    |

The D1 recommendation is unchanged: ONNX INT8 has the lowest short-query p50,
lowest model load time and lowest peak RSS on this machine.

### Vector-store scale (`docs/benchmarks/vector-store-phase2.md`)

```bash
timeout 900 backend/.venv/bin/python backend/benchmarks/run_vector_scale_benchmark.py --size 10000
timeout 900 backend/.venv/bin/python backend/benchmarks/run_vector_scale_benchmark.py --size 100000
timeout 900 backend/.venv/bin/python backend/benchmarks/run_vector_scale_benchmark.py --size 500000
```

| Vectors | Insert s local / hist | Search p50 ms local / hist | Search p95 ms local / hist | Peak RSS MiB local / hist | DB MiB local / hist | Exact top-10 |
| ------: | --------------------- | -------------------------- | -------------------------- | ------------------------- | ------------------- | ------------ |
|  10,000 | 2.049 / 2.009         | 25.633 / 25.654            | 28.775 / 29.300            | 92.9 / 89.5               | 27.42 / 27.02       | match        |
| 100,000 | 20.328 / 20.361       | 278.893 / 281.217          | 286.367 / 290.686          | 489.1 / 485.6             | 270.9 / 269.26      | match        |
| 500,000 | 104.051 / 104.217     | 1442.733 / 1413.148        | 1456.93 / 1434.367         | 2250.2 / 2246.4           | 1354.29 / 1348.72   | match        |

### Context Engine relevance (`docs/benchmarks/context-engine-phase4.md`)

```bash
timeout 900 backend/.venv/bin/python backend/benchmarks/run_context_relevance_benchmark.py \
  --output /tmp/mnemora-bench-t7/context-engine-phase4.md
```

Observed: exit `0`; both fake and real ONNX INT8 providers ran. Main tables and
decision match historical: fake default RRF nDCG@10 `0.7295` (best `rrf-k-60`)
and real ONNX INT8 default RRF nDCG@10 `0.8987` (best `rrf-k-60`, semantic best
single channel `0.8946`), with the D9 acceptance rule met. The 4 KiB budget rows
differ slightly from the 2026-12-20 report (fake Recall@5 `0.4900` vs `0.5000`;
real Recall@5 `0.8000` vs `0.7800`); the generated temporary report is
`/tmp/mnemora-bench-t7/context-engine-phase4.md` and the historical file was not
overwritten.

### Code Intelligence (`docs/benchmarks/code-intel-phase3.md`)

```bash
timeout 900 backend/.venv/bin/python backend/benchmarks/run_code_intel_benchmark.py --target showcase
timeout 900 backend/.venv/bin/python backend/benchmarks/run_code_intel_benchmark.py --target synthetic
```

| Target    |                Files | Index s local / hist | s/1k local / hist | Sync 1 file s local / hist | Explore bytes local / hist | Peak RSS MiB local / hist |
| --------- | -------------------: | -------------------- | ----------------- | -------------------------- | -------------------------- | ------------------------- |
| showcase  | 218 local / 121 hist | 3.543 / 3.463        | 16.254 / 28.616   | 0.286 / 0.211              | 64,677 / 36,159            | 64.5 / 55.5               |
| synthetic |                 1001 | 4.349 / 26.079       | 4.345 / 26.053    | 0.338 / 0.577              | 48,588 / 48,352            | 57.3 / 56.8               |

The synthetic speedup is consistent with the later historical R4-005
re-measurement (`1001` files `3.727 s`, `3.723 s/1k`) after the super-linear
index fix. The showcase target now copies 218 discovered source files instead of
121, and its index reported `PARTIAL` with 6 parse-partial files
(`apps/web/src/**/page.test.tsx`), making post-sync freshness `DEGRADED`
(`parse_errors:6`, `last_run_partial`); this is recorded as an observed
candidate result, not hidden. Synthetic reported `SUCCEEDED` and `SYNCED` with
0 errors.

#### T8 diagnosis and re-run of the showcase partial parse observation

Re-run on 2026-12-22 on the same candidate (T8 working tree on `77b1b86`) with
the documented command:

```bash
timeout 900 backend/.venv/bin/python backend/benchmarks/run_code_intel_benchmark.py --target showcase
```

Observed exit `0`; `index_run_status: PARTIAL`, `freshness_status_after_sync:
DEGRADED`, `files_discovered: 218`, `index_seconds: 3.359`, `index_seconds_per_1k_files:
15.41`, `sync_changed_file_seconds: 0.271`, `explore.response_bytes_p50: 64677`,
`peak_rss_mib: 64.7`, `db_file_mib: 11.93`, `index_counts.errors: 6`,
`symbols: 2901`, `edges: 2052`, `unresolved: 7549`, `skipped: 206`.

Root cause: all six partial parses are the six
`apps/web/src/**/*.test.tsx` files using valid TypeScript
`await importOriginal<typeof import('@/server/backend')>()`. This is a pinned
`tree-sitter-typescript` 0.23.2 grammar ambiguity, not an extractor logic
defect: at expression position the grammar parses `<` as a relational operator
(`binary_expression`) and emits an `ERROR (formal_parameters)` node for the
remaining `>()` instead of a generic `call_expression` with `type_arguments`.
The same construct parses cleanly in a type annotation or `type` alias, both the
TypeScript and TSX grammars are affected, and the extractor still salvages the
top-level symbols of those files. No extractor change was made; the limitation
is documented in [`code-intelligence.md`](code-intelligence.md#known-limitations-measuredobserved)
and the partial result is reported as-is.

Sync scale commands:

```bash
for n in 500 1000 2000 5000; do
  timeout 900 backend/.venv/bin/python backend/benchmarks/run_code_intel_sync_scale_benchmark.py --phase index --files "$n"
done
timeout 900 backend/.venv/bin/python backend/benchmarks/run_code_intel_sync_scale_benchmark.py --phase sync --files 1000
timeout 900 backend/.venv/bin/python backend/benchmarks/run_code_intel_sync_scale_benchmark.py --phase sync --files 5000
```

Observed index (`SUCCEEDED`, `seconds` / `seconds_per_1k_files` / `peak_rss_mib`):
`501` = `2.078 / 4.147 / 51.3`; `1001` = `4.188 / 4.184 / 57.4`;
`2001` = `8.795 / 4.395 / 68.9`; `5001` = `22.946 / 4.588 / 102.1`
(historical R4-005: `2.003 / 3.998 / 50.7`, `3.727 / 3.723 / 56.7`,
`7.511 / 3.753 / 68.1`, `19.551 / 3.909 / 101.3`). One-file sync:
`1001` = `0.349 s`, `45.6 MiB`, `extractor_calls=3`,
`resolved_extractions=3` (historical R5 after narrow closure: `0.351 s`,
`45.2 MiB`, `3`, `3`); `5001` = `1.776 s`, `53.0 MiB`, `3`, `3`
(historical: `1.721 s`, `53.1 MiB`, `3`, `3`).

## End-to-end suites (local run)

```bash
MNEMORA_E2E_REQUIRE_BACKEND=1 pnpm --filter @mnemora/pi-adapter test:e2e
MNEMORA_E2E_REQUIRE_BACKEND=1 pnpm --filter @mnemora/web test:e2e
```

- Pi adapter e2e: **1 file passed, 2 tests passed**, exit `0`, duration 6.45s.
- Web console e2e: **1 file passed, 2 tests passed**, exit `0`, duration 15.79s.

## Lint, type, format and contracts checks (local run)

| Command                                                           | Observed result                                                                                                                                                     |
| ----------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `cd backend && uv run ruff check`                                 | `All checks passed!`, exit `0`                                                                                                                                      |
| `cd backend && uv run ruff format --check`                        | `351 files already formatted`, exit `0`                                                                                                                             |
| `cd backend && uv run mypy`                                       | `Success: no issues found in 187 source files`, exit `0`                                                                                                            |
| `cd backend && uv run python -m mnemora.contracts.export --check` | `Contracts up to date`, exit `0`                                                                                                                                    |
| `pnpm lint`                                                       | exit `0`                                                                                                                                                            |
| `pnpm format:check`                                               | initially failed only on pre-existing `docs/embeddings.md`; formatted that document with `pnpm exec prettier --write docs/embeddings.md`, then final check exit `0` |
| `pnpm typecheck`                                                  | exit `0`                                                                                                                                                            |
| `pnpm test`                                                       | web **63 passed** (10 files), pi-adapter **281 passed** (43 files), exit `0`                                                                                        |
| `pnpm build`                                                      | Next.js build compiled and generated pages, exit `0`                                                                                                                |
| `pnpm contracts:check`                                            | `Contract types up to date.`, exit `0`                                                                                                                              |

No check or tolerance was weakened.

## NOT RUN

- **T6 / S6 real Pi session validation** — not part of T7; requires an
  interactive real Pi session and is user-run by decision D4. The simulated
  adapter suite and real-backend adapter e2e ran, but they are not a substitute
  for T6 evidence.
- **Remote CI execution** — no push/commit was allowed in this task, so GitHub
  Actions was not triggered. All results in this document are local; historical
  CI-only mentions in earlier docs remain historical and are not claimed as
  current.
