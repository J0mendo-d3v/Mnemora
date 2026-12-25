# Code intelligence and memory improvements
Six additions to Mnemora's code intelligence, memory and evaluation, designed as Mnemora's own features. Starts after `odd/tasks/memory-lifecycle.md` (T21) closes.
Branch: feat/code-intel-improvements (from main; one commit per work unit; chained PRs per stage).
Documentation rule (user): docs, code comments, commits and PR text present these features as Mnemora's own design. Never name outside projects or products as the origin of an idea, never link to them, never write "inspired by" or "based on". No code or text is copied from any outside source.

## Specs
- S1 (user, L1): the user asked to take improvements for the brain from an outside project "segun nos convenga", "no tomemos el nombre del proyecto, hagamoslo como si fuera nuestros propios aportes".
- S2 (co-change evidence): an optional, read-only signal derived from git history: files that changed together with a given file in at least two of the last 30 commits, skipping commits that touch more than 64 paths. Shown at most once per impact or context answer, labelled as weak evidence. Off when git is unavailable or the history is shallow; never run repository code; git invoked without a shell with a bounded timeout; paths stay inside the authorized root.
- S3 (verified symbol-to-test mapping): code impact and context report, for a symbol, the test blocks that statically call it, with the line range of the block, labelled `verified` (static call proof) or `path-only` (name or path heuristic). Ambiguous, dynamic or unresolved calls are never `verified`. Covers the languages Mnemora already extracts (Python, TypeScript/JavaScript).
- S4 (compact guide): a code guide answer for agents that fits a stated byte budget, reserves room for the primary result and its read coordinates, reports `shown/total` and the reason when partial, and keeps the full structured endpoint unchanged.
- S5 (reuse rules as proposals): a reuse rule ("reuse this loader for X") is a memory of kind `convention` anchored to a file and symbol, created only through the proposals path (Tier 3, human approval), with a staleness check against the anchor file hash and a duplicate-helper hint. No writable guide file is added to the worktree.
- S6 (portable evidence token): a bounded token carrying relative path, line range and file hash that a child agent revalidates before using; a stale hash or malformed token is rejected and reported, never silently used. Contains no file contents.
- S7 (golden-query benchmark with ablation): committed golden queries over a pinned fixture tree with recall and hit@k, plus a counterfactual comparison of ranking variants so a ranking change is measurable; deterministic, no network.
- S8 (not to build): loading a workspace compiler, executing repository code, a writable guide file in the worktree, telemetry that stores query text, wall-clock deadlines that break determinism, framework route extraction, manifest-based architecture labels (not now), call-cohesion ranking boost (not now), diff guard (not now).

## Tasks
- [x] T1 (S2) co-change signal; done 2c95b82 + c985bb9, native review approved after one critical fix (lazy fetch); T1 (S2) co-change signal; Risk: item 6 unless pinned by tests; route: gentle-ai-worker; stage 1
- [x] T2 (S3) verified symbol-to-test mapping; done d0d2dc3; T2 (S3) verified symbol-to-test mapping; Risk: item 6; route: gentle-ai-worker; stage 1
- [x] T3 (S4) compact guide; done 273be6f; T3 (S4) compact guide with budget and coordinates; Risk: item 3 (new response consumed by agents; additive); route: gentle-ai-worker; stage 2; after T1, T2
- [x] T4 (S5) reuse rules; done 83e45ba, native review approved; T4 (S5) reuse rules as anchored proposals; Risk: item 2 (writes memory, trust path); route: gentle-ai-worker; stage 3
- [x] T5 (S6) evidence token; done d3046ff, native review approved, advisories closed in 10e3c8b; T5 (S6) evidence token; Risk: item 2 (validated input crossing agents); route: gentle-ai-worker; stage 3
- [x] T6 (S7) golden-query benchmark; done d8d79d1; T6 (S7) golden-query benchmark with ablation; route: gentle-ai-worker; stage 4; after T1-T3
- [x] T7 docs; done 576beee (+ docs/mvp-trial.md); T7 docs in Mnemora's own terms; route: gentle-ai-worker; after each stage

## Log
- L1 (user, 2026-12-24): "realiza una revicion de este proyecto [outside project, name omitted per the documentation rule] ademas te paso su codigo fuente, tomemos las mejoras que podamos hacer a nuestro cerebro segun nos convenga, adicional, no tomemos el nombre del proyecto, hagamoslo como si fuera nuestros propios aportes"
- L2 (user choice after the review): take S2, S3, S4 (code intelligence) and S5, S6, S7 (memory, quality); not taken: post-edit diff guard, local telemetry, manifest architecture, route evidence, deadlines, call-cohesion.
