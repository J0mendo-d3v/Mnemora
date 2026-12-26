# Code graph v2: make the symbol graph useful to the agent

Branch: one branch per unit, from main; one commit per work unit; chained PRs by stage.
Goal: the graph already holds more than the agent sees; make it answer in few calls, with complete evidence, honest confidence and bounded cost. Source of the gaps: the comparative analysis of 2026-12-26 (private notes; the repository never names its origin), verified against Mnemora code. Related finished work: `odd/tasks/code-graph-fixes.md` (G1-G4).

## Specs

- S1 (user, L1): build an execution plan with the 8 improvements.
- S2 (C1, tool surface): the Pi code tool renders every part of the backend answer that the agent needs (relations, call paths, snippets, impact, unresolved callers) within its byte budget, and every backend field is either rendered or reported as truncated; `guide` and evidence validation are reachable from the tool; the tool never registers or indexes a project.
- S3 (C2, search ranking): `search` splits identifiers into segments (camelCase, PascalCase, snake_case, acronyms, digits) and ranks exact name, then prefix, then segment matches before BM25, with a lower weight for generated, test and fixture paths; the segment index is rebuilt atomically per file on sync.
- S4 (C3, explore anchoring): `explore` extracts code-like names from the query, resolves exact names first (FTS only as fallback), and returns call paths among up to N anchored definitions ahead of snippets; exact-name seeds are never displaced by higher-scoring unrelated symbols.
- S5 (C4, complete evidence): `explore` and `guide` return whole function or class bodies, line-numbered and grouped by file, within the existing hard byte budget, with an explicit truncation note; ranges already returned in a session are not repeated; no secret text leaks (existing redaction).
- S6 (C5, type facts): the index stores declared type facts per symbol (parameter types, variable annotations, return type, decorator names) as additive data; resolution uses them for `const x: Foo = ...; x.m()`, `new Foo().m()`, chained return types and interface to implementation candidates; a call through an interface lists its implementations as candidates tagged with their own provenance and never as a definitive CALLS edge; no name-only edge (S11).
- S7 (C6, Python resolution): `from M import *` (respecting `__all__`), class-body attributes, and `self.field.method()` and parameter attribute calls through annotations resolve with the same honesty rules; the sync equivalence property still holds.
- S8 (C7, parse safety): each parse has a time limit with cancellation, extraction runs on a bounded worker pool with a deterministic merge, and a scaling test shows linear cost; output is byte-identical to sequential extraction.
- S9 (C8, constructs): TypeScript namespaces, decorators, class expressions, JSX component references, Python enum members and class attributes become symbols or references where deterministic; the unsupported-construct counter drops; each construct has a reviewed fixture in the corpus.
- S10: each unit has tests that fail before the change, declared budgets pinned by failing-when-exceeded tests, updated docs and golden queries; every change to extraction output bumps the extractor version so a sync re-extracts indexed files; every migration is additive; contracts are regenerated only with the repo commands.
- S11 (not to build): any name-only CALLS edge, a heuristic link presented as definitive, any model call, executing repository code, copying source, fixtures or long text from any outside project, naming an outside project in repository docs, commits or comments, writing to the workspace beyond the index.

## Stages and order

- Stage A (the agent sees what exists; cheap, adapter only): C1 then C2. Gate: measure agent calls and bytes before and after on the golden queries.
- Stage B (the agent asks better, answers complete): C3 then C4 (C4 needs C3's anchors). Gate: golden recall@1 and no recall@5 regression.
- Stage C (resolution depth): C5 then C6 (independent; C5 first because it feeds interface candidates to C3 and C4). Gate: sync equivalence and extractor-version re-extraction tests.
- Stage D (cost and coverage): C7 then C8. Gate: scaling benchmark on 1k and 5k files; corpus manifest.

## Tasks

- [x] C1 DONE 1f5fcb0 (adapter suite 596 green, compact explore 938 bytes on the rich fixture versus 3444 verbose and 155 symbol-only, 4096-byte budget; assess medium, review not due) (S2, S10) adapter: render the full explore payload, expose guide and evidence, field-parity test between backend response and rendering; Risk: item 6; route: gentle-ai-worker; stage A; size M
- [x] C2 DONE 3ed3afa (native review approved, lineage review-f47068d5ac47ec52, after one retry of a first-output timeout of the risk reviewer; independent verifier: S3, S10 and S11 met, all probes on isolated state; legacy recall@1 0.6889 kept, recall@5 non-regressing, 20-query recall@1 0.7667 and recall@5 1.0); advisories to benchmark at the stage D gate: the BM25 cap of 500 candidates is applied before tiering so a high-tier match could be cut in a very large project and paging past the cap returns empty, and the exact-name lookup uses lower() on columns joined with OR so it likely scans the project symbols on every search, explore, guide and related-tests call (unquantified); durable tests suggested by the verifier: full-table additivity of the migration, crash mid-file leaves the previous state, hostile-query matrix (S3, S10) backend: identifier-segment index (migration, additive), exact and prefix tiers, path weighting, golden recall metrics; Risk: item 1 (migration) and 6; native review; stage A; size M
- [x] C3 DONE b1e1e23 and adapter rendering C3b 7d35086 (assess medium, review not due; worker suites green, spot check on anchors, golden and contracts, adapter 615 green; independent verifier pending at the time of this note; golden 24 queries, symbols recall@1 0.8056 and recall@5 1.0) (S4, S10) backend: named-symbol anchoring and call paths among anchors in explore; Risk: item 6 and 3 (additive fields); stage B; size L; after C2
- [ ] C4 (S5, S10) backend and adapter: complete bodies, session de-duplication of returned ranges, truncation notes; Risk: item 6 and 2 (source text leaving the index: redaction must hold); native review; stage B; size L; after C3 and C1
- [ ] C5 (S6, S10, S11) backend: type facts per symbol (migration, additive), resolver use, interface to implementation candidates with distinct provenance; Risk: item 1 and 6; native review; stage C; size L
- [ ] C6 (S7, S10) backend: Python star imports, class attributes, `self.field.method()` and parameter attribute calls; Risk: item 6; stage C; size M
- [ ] C7 (S8, S10) backend: parse timeout and cancellation, bounded worker pool, scaling test; Risk: item 4 (concurrency) and 6; native review; stage D; size M
- [ ] C8 (S9, S10) backend: namespaces, decorators, class expressions, JSX references, enum members, class attributes, corpus fixtures; Risk: item 6; stage D; size M; after C5 and C6
- [ ] C9 close each stage: re-sync the live index after merge and repeat the probes (callers through an interface list implementation candidates; `search spend reporter` ranks `SpendReporter` first), then update the trial guide

## Verification per unit

Writer runs RED then GREEN and the backend, adapter and contract checks; the parent repeats one command, runs the assess, adds an independent verifier when a Risk line names a high-risk item, and the native review when it is due; one commit per unit; PR per stage, merged in order; after each merge the backend is restarted (kill the Python process, check its start time) and the index re-synced.

## Log

- L1 (user, 2026-12-26): "arma un plan de ejecucion con las 8"
- L2 (orchestrator, 2026-12-26): live check after G4: the two real calls `deps.spend.report(...)` resolve with exact confidence to `SpendRecorder.report`, the interface the field is declared with; reaching the implementing class `SpendReporter.report` needs the interface to implementation bridge of C5. Backend restarted on the right process and the index re-extracted to extractor version 3.
