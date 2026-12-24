# Mnemora — Curation evaluation and model selection

The curator model is optional and only drafts reviewable proposals; the
deterministic rules stay the fallback (see `docs/curator-model.md`). Choosing a
model for the curator role is a measured decision, not a preference: the curation
evaluation set scores candidate models on the relation judgement they perform
(`same`, `replaces`, `different`), on the kinds and topic keys they propose, and
above all on the errors that would destroy a valid fact. This document describes
the committed corpus, the deterministic scorer, the model selection report and
the recorded baseline of this environment.

## Committed corpus

The set lives in `evaluation/curation/corpus.json` (schema version `1`) and is
loaded by `mnemora.evaluation.curation.load_corpus()`. Every case is a bounded
request built with the public `CuratorModelRequest` schema:

- the memory under review (id, content, type, kind, topic key);
- one to two candidate memories to compare it with;
- at most five short evidence excerpts.

Each case declares its language (`es` or `en`), the expected relation for every
candidate, the expected kind, the expected topic key, and whether it is a
`dangerous` probe. The corpus covers both languages for all three relations, and
includes the MySQL to PostgreSQL decision in Spanish and English, timeouts that
changed, negations that flipped, wording that returns to an earlier fact, and
reworded duplicates.

### Dangerous probes

A dangerous probe is a pair whose expected relation is `different` for every
candidate but which the deterministic trigram similarity reaches at or above its
`0.55` near-duplicate threshold. Those are the cases where a wrong `replaces`
would close a valid fact (or a wrong `same` would merge two valid facts):
templated log wording, two services sharing a cache, two queues with different
retry limits, two database timeouts, and two servers on different ports. The
corpus loader rejects a probe that declares anything other than `different`, so
the dangerous-error metric can never be gamed by relabelling a probe.

## Deterministic scorer

`mnemora.evaluation.curation` scores any implementation of the public
`CuratorModel` port, in process and without any network call:

- `score_curation(model, corpus=None, cost_estimator=None)` calls `get_profile()`
  once, sends every case through `draft(request)` exactly once, and returns the
  profile identity, the aggregated metrics and the per-case evidence.
- `DeterministicRulesCuratorModel` is the baseline: it reuses the shipped S7
  rules (`trigram_similarity`, the `0.55` threshold, `suggest_relation`) behind
  the same port. It proposes no kind and no topic key, so those metrics stay at
  zero for it by construction.

Measured metrics:

| Metric                         | Meaning                                                                                                  |
| ------------------------------ | -------------------------------------------------------------------------------------------------------- |
| `accuracy`                     | correct relations over all expected candidate relations                                                  |
| `case_accuracy`                | share of cases where every relation is correct and the answer is schema-valid                            |
| `kind_accuracy`                | share of cases whose proposed kind matches the expected kind                                             |
| `topic_key_accuracy`           | share of cases whose proposed topic key matches the expected one                                         |
| `schema_valid_rate`            | share of cases whose response is a `CuratorModelResponse` naming only sent candidates, each at most once |
| `model_errors`                 | calls that raised instead of answering; counted, never raised to the caller                              |
| `dangerous_errors`             | dangerous probes answered with `replaces` or `same`                                                      |
| `dangerous_error_rate`         | dangerous errors over dangerous probes                                                                   |
| `wrong_replaces`, `wrong_same` | relation errors by kind across all cases                                                                 |
| `by_language`                  | the same counts split into `es` and `en`                                                                 |
| `latency`                      | `p50_ms`, `p95_ms`, `max_ms` and `total_ms` over the in-process calls                                    |
| `usage`                        | `requests`, `outbound_chars` and `response_chars`                                                        |
| `cost`                         | `estimated_cost_usd` and its `basis`                                                                     |

A response that names an unknown candidate or repeats one is rejected as
schema-invalid: the case contributes no observed relation (so every candidate
counts as `different`), and its error column stays empty because the call itself
succeeded. `cost.estimated_cost_usd` is `null` unless a price estimator is
supplied; the harness never invents a price.

## Pass threshold

A model is selectable only when all three bounds hold:

| Bound                      |  Value | Meaning                                                                                    |
| -------------------------- | -----: | ------------------------------------------------------------------------------------------ |
| `max_dangerous_error_rate` | `0.05` | no dangerous probe may be closed or merged, with a documented bound of one probe in twenty |
| `min_accuracy`             | `0.85` | relation accuracy over the whole set                                                       |
| `min_schema_valid_rate`    | `1.00` | every answer must validate against the fixed schema                                        |

`passes_threshold(metrics)` and `threshold_failures(metrics)` are the single
source of truth for this decision; the report reads them and never applies a
different rule.

## Model selection report

`mnemora.evaluation.curation_report` turns scored models into a deterministic
report in JSON and Markdown:

- `build_selection_report(scored, generated_at=...)` builds the document with the
  pass threshold, one entry per model (label, synthetic flag, provider, model id,
  profile id, prompt version, reasoning effort, pass flag, threshold failures and
  the full metrics), the selected label and the reason for that selection.
- `render_selection_report_json` writes sorted-key JSON without `NaN`/`Infinity`;
  `render_selection_report_markdown` renders the human-readable companion with
  the threshold table, the model table, the threshold failures, the selection and
  the notes.
- `write_selection_report` writes `curation-selection.json` and
  `curation-selection.md` atomically into the output directory.
- `default_model_entries()` returns the in-process models scored by default:

  | Label                 | Implementation                                     | Synthetic |
  | --------------------- | -------------------------------------------------- | --------- |
  | `deterministic-rules` | `DeterministicRulesCuratorModel` (the S7 baseline) | `true`    |
  | `fake-curator`        | `FakeCuratorModel` (the in-process fake)           | `true`    |

Any other `CuratorModel` implementation can be scored in the same call: a
harness-provided model through the adapter, or the OpenAI-compatible HTTP
transport configured by `MNEMORA_CURATOR_MODEL_ENDPOINT` and
`MNEMORA_CURATOR_MODEL` after its one-time confirmation. A scored model is
marked `synthetic: false` when it is a real transport or model, which is what
sets `real_model_evaluated` in the report.

Selection order among passing models: the lowest estimated cost when every
passing model carries one, otherwise the lowest p95 latency, then the highest
accuracy, then the label as a deterministic tie-break. When no model passes, the
report selects `none` and states why.

## Command

Run from `backend/` with the backend virtual environment:

```bash
uv run python -m mnemora.evaluation curation --out /tmp/mnemora-curation
uv run python -m mnemora.evaluation curation --model rules --model fake --out /tmp/mnemora-curation
MNEMORA_CURATOR_MODEL_ENDPOINT=http://127.0.0.1:11434/v1/chat/completions \
MNEMORA_CURATOR_MODEL=local-cpu-model \
  uv run python -m mnemora.evaluation curation --model http --out /tmp/mnemora-curation
```

- `--out DIR` selects the output directory; without it the report goes to the
  evaluation directory (`MNEMORA_EVALUATION_DIR`, otherwise `<data dir>/evaluation`).
- `--model` is repeatable and accepts `rules`, `fake` and `http`; the default is
  `rules` plus `fake`.
- `--cost-per-request PRICE` supplies an estimated USD price per request for the
  cost field; without it cost is `null` and its basis says so.
- Exit codes: `0` on success, `2` when the requested model cannot be used (the
  HTTP transport with no endpoint and model configured, or without its one-time
  confirmation naming the provider, model and confirmation file).

The command never calls an external service on its own: `rules` and `fake` are in
process, and `http` only talks to the endpoint the user configured and confirmed.
It prints a small JSON summary with the selected label, whether a real model was
evaluated, each model's pass flag, accuracy and dangerous-error rate, and the
paths of the written files.

## Recorded baseline of this environment

No external service was called and no real language model was evaluated here.
The recorded run scores the two in-process models only:

| Model                 | Synthetic | Passes  | Accuracy | Case accuracy |   Kind | Topic key | Schema valid | Dangerous errors | Dangerous rate | p50 ms | p95 ms |
| --------------------- | --------- | ------- | -------: | ------------: | -----: | --------: | -----------: | ---------------: | -------------: | -----: | -----: |
| `deterministic-rules` | `true`    | `false` |   0.5143 |        0.4848 | 0.0000 |    0.0000 |       1.0000 |            10/10 |         1.0000 | 0.1339 | 0.1767 |
| `fake-curator`        | `true`    | `false` |   0.4000 |        0.3636 | 0.0000 |    0.0000 |       1.0000 |             0/10 |         0.0000 | 0.0003 | 0.0007 |

What this baseline says:

- The deterministic rules answer input hygiene correctly (a trailing comma, an
  accent, a duplicate sentence) and several real replacements (database engine,
  timeouts, retries, a flipped negation), but they reach a dangerous probe in
  ten out of ten probes: every probe crosses their `0.55` near-duplicate
  threshold, and on four of them they suggest `replaces`, which is exactly the
  error that would close a valid fact. They also miss reworded duplicates and
  propose no kind and no topic key.
- `fake-curator` answers an empty response, so no proposal is dangerous, but its
  accuracy is the share of candidates that really are `different`; it fails the
  accuracy bound.
- Neither in-process model passes the threshold, so the selection stays `none`
  and `real_model_evaluated` is `false`. Selecting a curator model requires
  scoring a real model over the same set; the report names the fastest or
  cheapest model that passes and keeps the dangerous-error bound explicit.

The numbers above are from one run on the development machine (4 cores, 11 GB
RAM, no GPU) and vary with CPU load; only the relation and dangerous-error counts
are deterministic. A local CPU model, when scored through `--model http`, is
recorded in the same table with the time it actually took on this machine.

## Interpretation and limits

- The set is a small synthetic Spanish and English corpus, regression evidence
  for the curator role, not a universal quality claim; it never contains
  secrets or user data.
- Scoring runs in process through the public `CuratorModel` port; a model never
  applies, merges, supersedes or deletes anything, and no proposal is stored.
- The deterministic rules are a baseline and a fallback, not a candidate for a
  model role; their `kind` and `topic_key` rates are zero because those rules
  cannot propose them.
- Cost is only as good as the price list you supply; the harness reports the
  basis next to the number and never invents one.
