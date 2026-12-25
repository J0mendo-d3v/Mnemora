# Mnemora Documentation

- [`release-notes.md`](release-notes.md) — `0.1.0` MVP release notes: included
  spec 17.2 A–H scope, explicit out-of-scope items, known limitations, upgrade
  and migration notes, security summary and evidence links; the top section
  covers the `0.2.0` release.
- [`mvp-closure-matrix.md`](mvp-closure-matrix.md) — requirement-by-requirement
  MVP closure state against spec V1.1 section 17.2 with evidence pointers,
  remaining gaps and accepted-scope notes.
- [`release-evidence.md`](release-evidence.md) — release-candidate local runs:
  environment, exact commands, observed results, historical comparisons and
  recorded limitations.
- [`security-review.md`](security-review.md) — dependency audits, secrets scan,
  secure defaults review, findings and accepted risks.
- [`memory.md`](memory.md) — memory states, reappearance after `DELETED`, the
  Curator-only write capability, maintenance routes with idempotency keys,
  consent-gated delete and audit.
- [`memory-lifecycle.md`](memory-lifecycle.md) — task-oriented guide to the memory
  lifecycle: kinds, validity and `as_of`, supersede, global preferences, search
  ranking, proposals and human-only decisions, risk-tiered approval with the
  Tier 2 digest and undo, evidence excerpts, delete by origin, near-duplicate
  proposals, anchors, the opt-in session index, outcome feedback, the `reflect`
  command, the command table, the memory and proposal API reference,
  configuration variables, privacy notes and troubleshooting.
- [`curator-model.md`](curator-model.md) — optional curator model: port, profile,
  bounded request, safeguards, HTTP transport and the Pi model selection flow.
- [`retention.md`](retention.md) — deletion and backup retention policy: what a
  destructive delete purges, what metadata and audit remain, and backup/WAL
  retention windows.
- [`phase-6-report.md`](phase-6-report.md) — Phase 6 minimal UI and integral
  evaluation report: deliverables, run commands, measured numbers, security
  model, limits and next steps.
- [`pi-adapter.md`](pi-adapter.md) — Pi extension: install, configuration,
  threat model, troubleshooting and manual real-session checklist (T6 pending
  user validation).
- [`console.md`](console.md) — read-only console API: overview, projects,
  index state, bounded memory list and latest evaluation report.
- [`evaluation.md`](evaluation.md) — integral evaluation harness: isolation,
  quality, latency, consumption, failures and baseline checks.
- [`code-golden-evaluation.md`](code-golden-evaluation.md) — committed code
  golden-query set, deterministic scorer, counterfactual ablation runner and the
  measured baseline for code search, explore and the compact guide.
- [`curator-evaluation.md`](curator-evaluation.md) — committed curation
  evaluation set, deterministic scorer, dangerous probes and the model
  selection report for the optional curator model.
- [`mvp-trial.md`](mvp-trial.md) — one-week trial checklist on a real project:
  install, start, register and index, enable the session index, connect the Pi
  adapter, create and approve a first memory and a reuse rule, run `reflect`,
  what to measure and how to delete data again.
- [`web-console.md`](web-console.md) — minimal read-only web console: run,
  pages, environment variables and security model.
- [`capture.md`](capture.md) — capture journal event model, limits, redaction,
  idempotency, snapshots, HTTP API and readiness.
- [`code-intelligence.md`](code-intelligence.md) — code index, graph queries,
  explore API and known limitations (including the pinned Tree-sitter grammar
  limitation).
- [`context-engine.md`](context-engine.md) — provisional context engine,
  channels, filters, RRF calibration, budget and semantic degradation.
- [`advisor.md`](advisor.md) — Advisor evaluation, verdicts and decisions.
- [`embeddings.md`](embeddings.md) — embedding profiles, cache and retrieval
  quality harness.
- [`benchmarks/`](benchmarks/) — historical benchmark and evaluation reports
  (dated 2026-12-18/20; superseded for this release by
  [`release-evidence.md`](release-evidence.md)).
- [`progress-report-2026-12-19.md`](progress-report-2026-12-19.md) — historical
  phase progress snapshot (predates MVP closure T3–T8).
