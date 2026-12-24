# Mnemora - Integral Evaluation Harness (Phase 6)

The evaluation harness (`mnemora.evaluation`) measures quality, time, consumption
and failure behaviour of the real local Mnemora services (S1, D3, D4). It runs
against its own temporary data directory and SQLite database, uses a fixed
seeded clock, and never opens the user's database or config. It also refuses to
run when an external-model setting is enabled.

## Commands

Run from the `backend/` directory with the backend virtual environment:

```bash
timeout 900 .venv/bin/python -m mnemora.evaluation run --out /tmp/mnemora-evaluation
timeout 900 .venv/bin/python -m mnemora.evaluation run --out docs/benchmarks --update-baseline
timeout 900 .venv/bin/python -m mnemora.evaluation run --check
timeout 900 .venv/bin/python -m mnemora.evaluation run --quick
```

- `--out DIR` selects the output directory. Without it the harness writes to
  `<data dir>/evaluation`, honouring `MNEMORA_EVALUATION_DIR` (otherwise the
  parent of `MNEMORA_DATABASE_PATH` or the default `~/.local/share/mnemora` data
  directory layout, matching the console evaluation loader).
- `--quick` keeps the full quality evaluation but uses a small latency sample
  count for tests and CI. The end-to-end quick run stays well under 60 seconds.
- `--update-baseline` writes `docs/benchmarks/evaluation-baseline.json` from the
  run's quality, latency and failure summary, including `embedding_mode` and
  `quick`. The write is atomic (temporary file in the same directory followed by
  `os.replace`). It refuses to write, exiting `2`, when the run had any
  `crashed` failure, was `--quick`, or its `embedding_mode` differs from an
  existing baseline unless `--force-baseline` is given. It exits `1` when an
  existing baseline is invalid unless `--force-baseline` is given.
  `--update-baseline` never compares against the baseline it just wrote.
- `--force-baseline` is only valid together with `--update-baseline`; passing it
  alone or with `--check` is an argparse usage error (exit `2`).
- `--update-baseline` and `--check` are mutually exclusive; passing both is an
  argparse usage error (exit `2`).
- `--check` validates the full baseline schema (`summary.quality`,
  `summary.time`, `summary.failures`, `embedding_mode` and `quick`, with the
  expected keys and numeric types). A missing baseline exits `1` with a missing
  message; a corrupt or incomplete baseline exits `1` with an invalid message.
  A baseline whose `embedding_mode` or `quick` flag differs from the current run
  fails with `baseline mode mismatch` (exit `1`) before any comparison. Then it
  compares the current summary and exits `1` on any regression:
  - every quality metric may not fall more than `0.02` absolute below the
    baseline value;
  - every operation's p95 latency may not exceed
    `max(baseline_p95 * 3, baseline_p95 + 5 ms)`; the 5 ms floor avoids
    flaky failures on sub-millisecond baseline values;
  - any `crashed` failure scenario is a regression (expected `0`).

  Comparison never silently skips an absent section or required key.

- Running with `--out docs/benchmarks` also writes the Markdown companion
  `docs/benchmarks/evaluation-phase6.md`. Every run writes a JSON report named
  `evaluation-<UTC timestamp>.json`. Reports are created exclusively (open mode
  `x`) and never overwritten; when the name already exists, a monotonically
  increasing numeric suffix is appended (`evaluation-<timestamp>-2.json`, then
  `-3.json` and so on) up to 100 attempts, keeping every filename within the
  console loader's `evaluation-*.json` pattern.
- Exit codes: `2` for refusal (external-model settings or a refused
  `--update-baseline`), `1` for an evaluation failure, regression, or
  missing/invalid baseline, and `0` on success.

## Isolation and external models

Each run creates an owned `mkdtemp` workspace, opens a migrated SQLite database
inside it, and removes only that workspace at the end. Memory timestamps come
from an injected deterministic clock and synthetic inputs come from a fixed
seed. The user's `MNEMORA_DATABASE_PATH` and application profile files are never
opened.

The local ONNX embedding provider is loaded only when the pinned model files are
present under `~/.local/share/mnemora/models`. When they are missing or cannot
be loaded, the run continues with lexical retrieval only and records
`"embedding_mode": "lexical_only"` in the report and details; a missing model
never fails the harness. Any enabled `MNEMORA_*` external-model setting (a
truthy allow/external-model flag or a non-empty external model URL/endpoint/
provider) makes the CLI refuse before creating or writing any output.

## Report schema

The JSON report has schema version `1` and deterministic sorted-key order:

```json
{
  "schema_version": 1,
  "generated_at": "<UTC ISO timestamp>",
  "machine": { "cpu": "...", "mem": 0, "python": "3.12.x" },
  "embedding_mode": "local_onnx | lexical_only",
  "summary": { "quality": {}, "time": {}, "consumption": {}, "failures": {} },
  "details": {}
}
```

The committed baseline projection contains `schema_version`, `generated_at`,
`embedding_mode`, `quick` and `summary`.

`summary` stays compatible with the console endpoint
`GET /v1/console/evaluation/latest`, which reads `evaluation-*.json` files and
bounds the report at 256 KiB and the summary at 64 KiB. The report contains no
absolute home paths or secrets; only error class names and bounded counters are
recorded.

## Quality metrics

Quality uses the committed evaluation corpora without changing their data:

- **Memory retrieval** over `backend/benchmarks/data/documents_{es,en}.json` and
  `queries_{es,en}.json`: documents are ingested as ACTIVE memories through the
  Curator, then queried with the local ONNX semantic search path when the model
  is available (lexical FTS5 `RetrievalService` otherwise). Recall@5, Recall@10
  and MRR are averaged over judged queries with the shared
  `mnemora.retrieval.quality` implementation.
- **Code retrieval** over the code subset `documents_code.json` and
  `queries_code.json` with the same retrieval path, reporting Recall@5,
  Recall@10 and MRR.
- **Context engine relevance** over the Phase 4 corpus (`context_eval/`):
  120 memories and 50 judged queries are seeded through the Curator, PIP
  profiles use lexical + semantic RRF (`k=60`, equal weights, code channel
  disabled, 128 KiB budget) when the embedding model is present and lexical-only
  otherwise. Overall Recall@5, Recall@10, MRR and nDCG@10 plus per-language
  values, scope leaks and `scope_violations_dropped` are recorded in details.

Recall@k is the fraction of relevant documents in the top `k`; MRR is the
reciprocal rank of the first relevant document; nDCG@10 uses graded gain
`2^grade - 1`. The quality details also record `empty_results`, the number of
judged queries for which the retrieval path or context package returned no
ranked document. No metric is tuned by the harness.

## Memory lifecycle cases

The memory lifecycle corpus lives in `evaluation/memory_lifecycle/corpus.json`
and is seeded through the public Curator, retrieval, context and code services
into the same isolated database. Each run reports six additional quality
metrics and the per-case evidence under `details.memory_lifecycle`:

- **Replaced facts** (`replaced_fact_current_share`): each case seeds one fact,
  supersedes it over time and answers its question. The metric is the share of
  answers that return only the current fact, both in search and in the built
  context; the goal is `100%`. Closed versions must never appear as answers, and
  the corpus includes a fact that returns to an earlier value.
- **Dated questions** (`as_of_accuracy`): the same questions asked with `as_of`
  before, at and after each change must return the fact true at that date.
- **Conflicts** (`conflict_detection_recall`, `conflict_specificity`): every
  judged pair is seeded as two memories and detected through relation
  detection. Recall is the share of related pairs that produce a proposal;
  specificity is one minus the share of unrelated pairs that raise an alert. The
  pairs the deterministic rules miss or falsely alert on carry
  `calibration_gap` in the corpus so the numbers are read as they are, never
  tuned.
- **Anchors** (`anchor_focus_recall`): each corpus file is indexed and its
  memories are anchored; with the file in focus, the share of anchored memories
  the context surfaces. `details.memory_lifecycle.anchors.per_file` records the
  memories per anchored file and how many were surfaced.
- **Session index cost**: `characters_injected` is the measured character count
  of the rendered index against the configured limit, and `times_used` counts
  each injection once per session start and compaction plus the detail lookups
  that resolved to the intended memory. Candidates appear only as a count.
- **Feedback ranking sanity** (`feedback_ranking_accuracy`): the share of
  memories whose `preferred` flag matches the expected value, plus the order of
  the results, the constraint staying first and the saturated ranking shift.

## Defaults baseline

The harness records the shipped lifecycle defaults next to their measured
values in `details.memory_lifecycle.defaults_baseline` and renders them in the
Markdown companion. Values measured on the current corpus:

| Setting                       | Configured | Measured                                                                                                                                    |
| ----------------------------- | ---------: | ------------------------------------------------------------------------------------------------------------------------------------------- |
| `s7_near_duplicate_threshold` |       0.55 | lowest detected related `0.6579`, highest missed related `0.4783`, highest unrelated `0.7385`, 7 related detected, 3 missed, 4 false alerts |
| `s8_session_index_char_limit` |       1500 | `1237` characters injected, 7 of 9 items rendered, 2 dropped, 4 injections and `times_used` 8                                               |
| `t16_feedback_cap`            |        2.0 | saturated shift `2.0`                                                                                                                       |
| `t16_feedback_half_life_days` |       30.0 | weight `1.0` after 30 days, `0.25` after 90 days                                                                                            |

The 0.55 threshold sits above the highest missed related pair and below the
lowest detected one; unrelated pairs reaching `0.7385` are the measured false
alerts of the deterministic rules and stay visible as a calibration gap.

## Time metrics

Latency is measured with `time.perf_counter()` over N runs after discarding the
warm-up runs (default 20 runs, 2 warm-up; `--quick` uses 3 runs, 1 warm-up).
Each operation runs through its public local service interface on the seeded
temporary database:

- `memory_ingest` (Ingestion Gateway + Curator),
- `memory_search` (FTS5 `RetrievalService`),
- `context_build` (`ContextEngineService.build_detailed`),
- `code_explore` (`CodeExploreService.explore` on a synthetic indexed project),
- `capture_ingest` (`CaptureService.ingest_batch`).

Each operation reports p50, p95 and max milliseconds using linear-interpolated
percentiles. These are measured values on the target machine, not invented SLO
targets; only `--check` compares them with the committed baseline.

## Consumption metrics

- `peak_rss_mb`: `resource.getrusage(RUSAGE_SELF).ru_maxrss` peak RSS in MiB.
- `vm_hwm_mb`: `/proc/self/status` `VmHWM` in MiB.
- `database_mb`: main SQLite file size of the timing database after
  `PRAGMA wal_checkpoint(TRUNCATE)`.
- `embedding_model_rss_delta_mb`: in-process `VmRSS` delta measured before
  loading and after warming the local ONNX provider. When the model is absent
  the value is `null` and details record that it was skipped honestly.

## Failure classification

Fault injection goes through public service interfaces inside the isolated
workspace:

- `embedding_provider_unavailable`: a query provider raises
  `EmbeddingProviderUnavailableError` during context build; the semantic channel
  degrades and lexical context is still returned (`degraded_gracefully`).
- `database_busy_locked`: a write through the Ingestion Gateway while another
  connection holds a SQLite write lock ends in the typed retryable
  `MemoryStorageUnavailableError` (`degraded_gracefully`). A raw
  `sqlite3.OperationalError` reporting a busy/locked database is mapped to
  `degraded_gracefully` only in this gateway scenario; unknown exceptions are
  never blanket-mapped. Busy/locked classification uses the public
  `mnemora.infra.sqlite.error_translation.is_busy_or_locked_error` helper
  (SQLite busy/locked error codes or locked/table-locked/busy messages), shared
  with the storage error translator and fault-injection helpers.
- `oversized_input`: `CodeExploreService.explore` rejects a query beyond the
  documented bound with `CodeQueryValidationError` (`rejected_cleanly`).
- `malformed_input`: the Ingestion Gateway rejects whitespace-only content with
  `MemoryValidationError` (`rejected_cleanly`). Observation and query inputs are
  constructed inside the guarded block so validation errors classify as
  `rejected_cleanly`.
- `missing_code_project`: the public code explore endpoint is called for an
  unregistered project and its typed 404 `project not found` result is asserted
  as `rejected_cleanly`.

Any other unhandled error is classified `crashed`; the expected count is zero.
The report summary counts `total`, `degraded_gracefully`, `rejected_cleanly`
and `crashed`.

## Interpretation and limits

- The corpora are small synthetic fixtures intended for regression evidence, not
  a claim of universal retrieval quality.
- Timings and RSS are single-host measurements and vary with CPU load, disk and
  whether the optional ONNX embedding model is installed. Lexical-only runs are
  expected to have lower quality metrics than runs with the local model.
- The harness measures public services and the local database directly; it does
  not start HTTP servers, use the network, call external models, or mutate the
  user's data.
- No SLO is inferred from one run. Compare runs on the same machine and use
  `--check` only against the committed baseline for the same embedding mode.
