# Mnemora — Code golden-query evaluation and ablation

A change to code retrieval ranking is a measurable claim, not a preference. This
document describes the committed golden-query set for code retrieval, the
deterministic scorer, the counterfactual ablation runner and the baseline
numbers measured on this environment. It reuses the same evaluation harness
(`mnemora.evaluation`), the same isolated database and the same
`mnemora.retrieval.quality` metrics as the rest of the evaluation commands, and
it never uses the network or an external model.

## Committed golden set

The set lives in `evaluation/code_golden/` (schema version `1`):

| Path            | Content                                                               |
| --------------- | --------------------------------------------------------------------- |
| `fixture/`      | Pinned fixture project tree: Python and TypeScript sources plus tests |
| `manifest.json` | `sha256` of every fixture file, by repository-relative path           |
| `queries.json`  | Golden queries with their expected files and symbols                  |

The fixture is a small project with a known entry point and callers:

- Python: `app/models.py` (`User`, `build_user`, `DEFAULT_LIMIT`),
  `app/orders.py` (`OrderService.place_order`, `place_order`),
  `app/invoices.py` (`render_invoice`, `InvoiceService.issue`) and
  `app/main.py` (`main`, the entry point), with `tests/test_orders.py` and
  `tests/test_invoices.py` calling into them;
- TypeScript: `src/models.ts` (`Customer`, `buildCustomer`, `DEFAULT_LIMIT`),
  `src/billing.ts` (`BillingService.charge`, `chargeCustomer`),
  `src/reports.ts` (`formatReport`, `ReportService.publish`),
  `src/spend.ts` (`SpendReporter.report`, `SpendDeps`, `recordSpend`, whose
  `deps.spend?.report()` call goes through an optional interface field) and
  `src/index.ts` (`runBilling`), with `tests/billing.test.ts` and
  `tests/reports.test.ts` calling into them.

Every committed file is listed in `manifest.json` with its `sha256`. The loader
(`mnemora.evaluation.code_golden.load_golden_set`) verifies the manifest before a
single query runs and refuses, with exit code `1`, a fixture file whose digest
differs, a missing fixture file, an unlisted file, a symlink inside the fixture,
a manifest path that leaves the fixture, a query naming a file that is not in
the manifest, and duplicated query ids. Nothing in the fixture is executed.

The 24 retrieval queries cover both languages and three kinds of intent: a
symbol name (`place_order`, `formatReport`, `charge`), a natural-language phrase
(`place order`, `render invoice`, `entry point`, `order test`), a module
(`orders`, `billing`, `customer`), the C2 identifier-segment cases
(`spend reporter`, `spend_reporter`, `spendReporter`, `record spend`,
`record_spend`), which pin that `SpendReporter` and `recordSpend` rank first
under multi-word and separator/case variants, and four C3 queries that name a
symbol directly (`SpendReporter` backticked, `OrderService.place_order` dotted,
`build_user` snake_case and `src/index.runBilling` module-qualified) to pin
exact-name anchoring in `explore`. Each query declares its
`expected_files` and `expected_symbols`; the scorer never rewrites them.

Alongside retrieval, the evaluation module (`mnemora.evaluation.code_golden`)
pins nine relation golden queries for callers and callees over fixture symbols
for both languages (`RELATION_QUERIES`), including `callers-spend-report` and
`callees-record-spend` for the `parameter.field?.method()` call through an
optional interface field. Each relation query names the relation
(`callers` or `callees`), the fixture symbol's `qualified_name` and the exact set
of expected related qualified names; it passes only when the observed related
set matches the expected set exactly, so a relation regression is reported as a
failed query.

## Deterministic scorer

`python -m mnemora.evaluation code-golden --out DIR` answers every query through
three shipped surfaces over one isolated migrated database seeded from a
temporary copy of the verified fixture:

| Surface   | Service                      | What is scored                                 |
| --------- | ---------------------------- | ---------------------------------------------- |
| `search`  | `CodeQueryService.search`    | Ranked qualified names and relative paths      |
| `explore` | `CodeExploreService.explore` | Ranked qualified names and relative paths      |
| `guide`   | `CodeGuideService.guide`     | Rendered items (primary first, then secondary) |

Relation golden queries are answered through the shipped
`CodeQueryService.callers`/`callees` over the same isolated fixture index and
reported with `expected_symbols`, `observed_symbols` and `passed`; they are not
affected by retrieval ablation variants.

For each surface both units are scored with the shared
`mnemora.retrieval.quality` implementation after deduplication, so a repeated
file or symbol never counts twice:

- `recall@1`, `recall@3` and `recall@5`: the fraction of the query's expected
  labels present in the top `k` ranking;
- `hit@1` and `hit@3`: `1.0` when at least one expected label is in the top `k`,
  otherwise `0.0`.

Values are averaged over the 24 queries and rounded to four decimals. Ranking
order is the shipped deterministic order, so identical code produces identical
numbers. The report records `generated_at`, but every compared field (golden set
summary, scoring parameters, baseline metrics, variant deltas, per-query
rankings and relation query results) is sorted and timestamp-free; two runs on
the same code differ only in that one field.

## Counterfactual ablation

Ablation re-scores the same queries with one ranking input or one public budget
switched off at a time and reports each variant's delta against the baseline
(`variant - baseline`, so a negative delta is a regression on this fixture):

| Variant                  | What changes                                                    | How it is switched                    |
| ------------------------ | --------------------------------------------------------------- | ------------------------------------- |
| `full`                   | Nothing (baseline; zero deltas by construction)                 | —                                     |
| `without_cochange`       | Co-change evidence not attached to guide items                  | Public `CodeGuideService` constructor |
| `without_verified_tests` | Verified test proof hidden from guide items                     | Evaluation-only read-port wrapper     |
| `name_order_only`        | BM25 score flattened, only the deterministic name order remains | Evaluation-only read-port wrapper     |
| `tight_budget`           | Guide byte budget lowered to 600                                | Public `GuideQuery.max_bytes`         |

The evaluation-only wrappers implement the same `CodeQueryReadPort` protocol as
the SQLite read port and change no production code path. `without_cochange` and
`without_verified_tests` run against a pinned git history built in the temporary
copy of the fixture only (each pair of files changes together twice, never in
the committed tree); without that history the co-change variant would prove
nothing.

Each variant reports its per-query `metrics`, its per-surface `deltas` and the
`changed_queries`. Per query the report also records the baseline ranked symbols
and files for each surface, so a delta can always be traced back to a ranking.

## Running it

Run from the `backend/` directory with the backend virtual environment:

```bash
timeout 300 .venv/bin/python -m mnemora.evaluation code-golden --out /tmp/mnemora-code-golden
```

- `--out DIR` selects the output directory. Without it the report goes to the
  same resolved evaluation directory as `run` (`MNEMORA_EVALUATION_DIR`, else the
  parent of `MNEMORA_DATABASE_PATH`, else the default data directory layout).
- The two files written are `code-golden-report.json` and
  `code-golden-report.md`; both are written atomically. The JSON report is the
  deterministic sorted-key document.
- The command prints a bounded JSON summary (baseline metrics, golden set
  summary, each variant's deltas and changed queries, the relation golden query
  results and the two written paths). The report includes a `relations` section
  and a Markdown table with each relation query's expected/observed symbols and
  pass flag.
- Exit codes: `1` when the golden set or its manifest cannot be verified, `0` on
  success. An unverified golden set writes no report.

## Measured baseline

Run on this environment (segment-tiered lexical retrieval plus C3 exact-name
anchoring, 24 queries over 15 fixture files, manifest sha256
`e46714b11349b9fc9c5b9209c4963ae722ef54fe1398cd3c6ec7b10a9ff1b121`):

| Surface   | Unit      | `recall@1` | `recall@3` | `recall@5` | `hit@1` | `hit@3` |
| --------- | --------- | ---------: | ---------: | ---------: | ------: | ------: |
| `search`  | `symbols` |     0.8056 |     0.9583 |     1.0000 |  0.9167 |  1.0000 |
| `search`  | `files`   |     0.9375 |     1.0000 |     1.0000 |  1.0000 |  1.0000 |
| `explore` | `symbols` |     0.8056 |     0.9583 |     1.0000 |  0.9167 |  1.0000 |
| `explore` | `files`   |     0.9375 |     1.0000 |     1.0000 |  1.0000 |  1.0000 |
| `guide`   | `symbols` |     0.8056 |     0.9583 |     0.9583 |  0.9167 |  1.0000 |
| `guide`   | `files`   |     0.9375 |     1.0000 |     1.0000 |  1.0000 |  1.0000 |

The five C2 segment queries (`spend reporter`, `spend_reporter`,
`spendReporter`, `record spend`, `record_spend`) score `recall@1 = 1.0` and
`recall@5 = 1.0` on symbols and files on `search`, `explore` and `guide`.
On the 15 pre-C2 queries, `recall@1` on symbols is `0.6889` (equal to the
pre-C2 gate value) and `recall@5` is `1.0` on `search` and `explore`
(previously `0.9333`) and `0.9333` on `guide` (previously `0.9000`), so
`recall@5` does not regress on any existing query. The four C3 exact-name
queries score `recall@1 = 1.0` and `recall@5 = 1.0` on every surface, and the
20 pre-C3 queries keep their previous per-query rankings and metrics exactly
(`explore` symbols `recall@1 = 0.7667`, `recall@5 = 1.0`), so recall does not
regress on existing queries; the mean rises because the new queries are perfect. The `const` query ranks its
signature match (`src/models.DEFAULT_LIMIT`) first because segment-prefix
matching requires whole leading segments, and `order test` ranks the test
function first because leading query segments match whole tokens rather than
incidental module/path tokens. The compact guide matches search and explore on
`recall@3`/`recall@5` here. It renders at most three items, and the evidence
token is optional detail: when the byte budget fits an item head but not its
`evidence: <token>` line, the item is kept and only the token is omitted.
Before that rule the token line was part of the reserved unit, so a budget cut
could drop a whole further result; dropping only the token is what closed the
gap. The guide still adds no ranking of its own.

Measured ablation deltas against that baseline (only non-zero entries shown):

| Variant           | Surface.unit      | Deltas                                                                      | Changed queries                                                                       |
| ----------------- | ----------------- | --------------------------------------------------------------------------- | ------------------------------------------------------------------------------------- |
| `name_order_only` | `search.symbols`  | `recall@1` -0.1042, `recall@3` -0.0208, `hit@1` -0.1250                     | `order-module`, `customer-model`, `spend-reporter-camel`, `spend-reporter-backticked` |
| `name_order_only` | `search.files`    | `recall@1` -0.0417, `hit@1` -0.0417                                         | `order-module`, `customer-model`, `spend-reporter-camel`, `spend-reporter-backticked` |
| `name_order_only` | `explore.symbols` | `recall@1` -0.0209, `recall@3` -0.0208, `hit@1` -0.0417                     | `order-module`, `customer-model`, `spend-reporter-camel`, `spend-reporter-backticked` |
| `name_order_only` | `explore.files`   | `recall@1` -0.0417, `hit@1` -0.0417                                         | `order-module`, `customer-model`, `spend-reporter-camel`, `spend-reporter-backticked` |
| `name_order_only` | `guide.symbols`   | `recall@1` -0.1042, `recall@3` -0.0208, `recall@5` -0.0208, `hit@1` -0.1250 | `order-module`, `customer-model`, `spend-reporter-camel`, `spend-reporter-backticked` |
| `name_order_only` | `guide.files`     | `recall@1` -0.0417, `hit@1` -0.0417                                         | `order-module`, `customer-model`, `spend-reporter-camel`, `spend-reporter-backticked` |
| `tight_budget`    | `guide.symbols`   | `recall@3` -0.0486, `recall@5` -0.0486                                      | `place-order-flow`, `render-invoice`                                                  |
| `tight_budget`    | `guide.files`     | `recall@3` -0.0417, `recall@5` -0.0417                                      | `place-order-flow`, `render-invoice`                                                  |

`without_cochange` and `without_verified_tests` have no non-zero delta and no
changed query on this fixture: the guide's baseline rows are already the same
with either signal switched off.

Readings:

- The segment tiers are measurable: flattening the shipped composite score to
  qualified-name order (`name_order_only`) costs recall on `order-module`,
  `customer-model`, the `spend-reporter-camel` case-variant query and the
  backticked `spend-reporter-backticked` query (where `src/spend.SpendDeps.spend`
  sorts before `src/spend.SpendReporter` by qualified name) on search, explore
  and guide, including `recall@5` on guide symbols. The variant reports that
  signal instead of asserting the shipped order is optimal.
- `without_cochange` and `without_verified_tests` measure no change on this
  fixture at the default 1200-byte budget. That is a limit of this fixture, not
  proof that the co-change hint or the verified-test mapping is useless: the
  fixture does build a pinned history where file pairs change together twice, and
  the guide items do carry co-change and verified-test lines, but at 1200 bytes
  those lines still fit alongside all three ranked items, so switching either off
  leaves the ranked list identical. Their budget cost only shows under the tight
  600-byte variant: at that budget the co-change and verified-test lines fill the
  space that further results need, so the `recall@3`/`recall@5` drops in the table
  above are what those lines cost once the budget is tight. A fixture that values
  the two signals at the default budget would need more items or tighter default
  budgets; the variants stay in the report so the measurement exists the moment
  such a fixture is added.
- The tight budget shows the expected shape of a budget regression: the primary
  result survives (`recall@1` and `hit@1` unchanged, so `hit@3` is unchanged too)
  while further results are dropped, which is what the `recall@3`/`recall@5` drops
  measure on `place-order-flow` and `render-invoice`.

## Interpretation and limits

- The fixture is a small synthetic project committed for regression evidence; the
  numbers say whether a ranking change moves this set, not what retrieval quality
  is in general.
- Only the lexical code retrieval path is measured; the embedding channel is not
  part of code symbol search, so no embedding model is loaded.
- The committed fixture never contains a `.git` directory: the co-change history
  is built inside the temporary workspace copy and discarded with it. A host
  without a usable `git` executable exits `1` with `git executable not found`
  instead of scoring the co-change variant against empty evidence.
- The harness never executes repository code, never writes to the worktree except
  the report under `--out`, and never stores query text outside the report.
