# Phase 2 — Embedding Foundation: T3 Vector Store Scale Benchmark

Date: 2026-12-18 (branch `feat/phase-2-embedding-foundation`)

Scope covered by this report: **S8** (SQLite-Vector adapter over the `VectorStore` port, exact
search alongside FTS5 in the same SQLite database), **S9** (persistence and deletion of vectors
and cache inside the Curator transaction), **S10** (384 dimensions, exact top-k search, storage
load/search/update/delete correctness, scale benchmark at 10k/100k and feasible 500k vectors,
RAM/latency/DB-size baseline). D9 fixes the scale sizes and metrics; this first run establishes
the latency/size baseline without inventing absolute latency targets (19.5).

## Machine and environment

| Item              | Value                                                                                |
| ----------------- | ------------------------------------------------------------------------------------ |
| CPU               | Intel Core i5-4200M @ 2.50 GHz (Haswell, AVX2, no AVX-512/VNNI), 2 cores / 4 threads |
| RAM               | ~11.6 GiB total (12,445,396,992 bytes)                                               |
| GPU/NPU           | none used (CPU-only)                                                                 |
| OS / kernel       | Linux 7.3.8-300.fc45.x86_64 (glibc 2.44)                                             |
| Python            | 3.12.16 (backend `.venv`)                                                            |
| SQLite            | 3.55.0                                                                               |
| SQLite-Vector     | 1.2.0 (`vector_full_scan`, `distance=COSINE`, `type=FLOAT32`)                        |
| NumPy             | 2.5.5                                                                                |
| Benchmark profile | `FAKE_PROFILE` (`fake-hash-embedding`, 384 dimensions, L2-normalized, float32)       |
| Seed              | `20260203` (fixed-seed random float32 384-d unit vectors)                            |
| Queries           | 60 exact top-10 queries per size (>= 50); 10 sample queries checked against NumPy    |

## Commands

Each size ran as its own foreground command with a hard `timeout 900`:

```bash
timeout 900 backend/.venv/bin/python backend/benchmarks/run_vector_scale_benchmark.py --size 10000
timeout 900 backend/.venv/bin/python backend/benchmarks/run_vector_scale_benchmark.py --size 100000
timeout 900 backend/.venv/bin/python backend/benchmarks/run_vector_scale_benchmark.py --size 500000
```

All inserts go through the real `SqliteEmbeddingVectorStore.upsert` in one transaction after
seeding `memory_items`/`memory_versions` rows. `insert_seconds` is the vector upsert time only;
`seed_seconds` is reported apart in the script output. `peak_rss_mib` is the process
`ru_maxrss`. `db_file_mib` is the main SQLite file after `PRAGMA wal_checkpoint(TRUNCATE)`
(WAL file 0 bytes at measurement).

## Results

| Vectors | Seed s | Insert s | Insert vectors/s | Search p50 ms | Search p95 ms | Search mean ms | Peak RSS MiB | DB file MiB | Total s |
| ------: | -----: | -------: | ---------------: | ------------: | ------------: | -------------: | -----------: | ----------: | ------: |
|  10,000 |  0.250 |    2.009 |         4,978.05 |        25.654 |        29.300 |         26.462 |         89.5 |       27.02 |   4.379 |
| 100,000 |  2.649 |   20.361 |         4,911.26 |       281.217 |       290.686 |        281.652 |        485.6 |      269.26 |  44.386 |
| 500,000 | 13.493 |  104.217 |         4,797.67 |     1,413.148 |     1,434.367 |      1,415.420 |      2,246.4 |    1,348.72 | 224.362 |

Exact top-10 query latency is measured per query in-process over 60 queries after 3 warmups.
The 500k run was attempted because the 100k run finished in 44.386 s (under 10 minutes) and
available RAM immediately before the 500k command was 7,728,944 kB (~7.37 GiB > 6 GiB;
`free -b` reported `available` 7,914,696,704 bytes, while `MemFree` was 1,715,088 kB because
the rest was reclaimable page cache). The 500k run completed within its 900 s timeout.

### Exactness verification

For 10 sample queries per size, the store's exact top-10 was compared with a NumPy brute-force
cosine reference (`vectors @ query`, `lexsort` by descending score then version id):

| Vectors | Sample queries | Top-10 order match | Max abs score difference |
| ------: | -------------: | ------------------ | -----------------------: |
|  10,000 |             10 | exact              |                    6e-08 |
| 100,000 |             10 | exact              |                    9e-08 |
| 500,000 |             10 | exact              |                    6e-08 |

## Notes and baseline interpretation

- Insert throughput stays ~4.8–5.0k vectors/s through the port API, dominated by the validated
  `EmbeddingVector` round-trip and per-row SQL; the exact-search table grows linearly (~269 MiB
  per 100k 384-d vectors including memory/FTS seed rows; ~2.7 KiB per vector including the
  memory/version index rows).
- Exact top-10 search is a linear `vector_full_scan` over the profile: p50 grows linearly with
  vector count (~26 ms at 10k, ~282 ms at 100k, ~1.41 s at 500k on this CPU). This is the
  expected first-version exact-search baseline; no ANN index is assumed (S8).
- 500k fits comfortably in the machine budget (peak RSS 2.25 GiB, DB 1.35 GiB) and remains
  exact against the NumPy reference.
