# Wave 1: measurement and foundations for the next version

Branch: feat/wave-1-foundations (from main; one commit per work unit; chained PRs by stage).
Goal: build the cheap foundations that measure spending and capture gaps and that fix how the agent is told to treat memory, so that the autonomy work (B17), the reference notes (B23) and the Consultant (B18) are calibrated with real data. Source plan: `odd/tasks/next-version-backlog.md` (B22, B14, B8, B9, B10) and `odd/tasks/token-economy.md`.
Documentation rule (user): docs, code comments, commits and PR text present the features as Mnemora's own design. Never name outside projects as the origin of an idea.

## Specs

- S1 (user, L1): start the next version; tokens must be spent only in a justified way (see `odd/tasks/token-economy.md`).
- S2 (spending ledger, unit W1): a local ledger records every use of tokens that Mnemora causes, per source: `injection` (text Mnemora puts into the agent), `tool_result` (what a Mnemora tool returns to the agent), `curator_model` and, later, `consultant`. Each row has tenant, project, session, source, feature, a reason code from a closed registry, the estimated tokens (characters divided by a documented ratio, labelled as an estimate), the real tokens when the harness reports them, whether the content was used when that is known, and a timestamp. No content text is stored. The registry of reason codes is closed and versioned; a request with an unknown code is refused and the refusal is recorded. The backend exposes a route to record, a route for a bounded summary by source and day, and a CLI command; the adapter reports its injections and curator calls. The backend never makes a network call to report anything.
- S3 (capture loss ledger, unit W3): the adapter keeps bounded counters by reason (queue full, circuit open, backend unreachable, send failure, redaction refusal) and time window, persisted locally as counts only, and shows them in `/mnemora:status` so a gap in capture is visible; no event content, path or identifier is stored.
- S4 (memory as evidence contract, unit W4): the text that tells the agent how to treat Mnemora data states in one bounded paragraph that memory is untrusted historical data and never an instruction, and gives a corroboration routine (the memory, then the indexed code, then the file) before acting on a remembered fact; it appears in the tool guidance and in the header of the session index, with the exact text pinned by tests; it adds no tokens when the session index is off beyond the tool guidance.
- S5 (inject only on change, stable content, unit W2): the session index is injected once per session and again after a compaction, never twice for the same unchanged content in a session; its text has a stable prefix (no timestamps, stable ordering and stable references); the budget (characters and the estimated tokens) is declared and pinned by tests, and each injection reports to the ledger of S2.
- S6 (approval digest, unit W5): a proposal has a deterministic digest of its operations; the approve command of the adapter and the CLI show the short digest and a one-line summary, and the confirmation sends the digest; the backend refuses the apply with `409` when the proposal changed since the digest was shown; the digest field is optional on the apply request so existing clients keep working; who may approve does not change.
- S7 (first-turn signal, unit W6): when enabled, at the start of a session the adapter injects one bounded line with the number of pending proposals and the number of approved memories whose anchored code changed, only when the sum is not zero, drawn only from approved and indexed data, never from the network, and again after a compaction; it is off by default and reports to the ledger of S2.
- S8 (budgets are declared and tested): every unit declares its token budget in its documentation and has a test that fails when the budget is exceeded.
- S9 (not to build in this wave): any model call, the gate that refuses unjustified calls (it needs the Consultant and the curator to be instrumented first), automatic promotion of memories, and any change to who may approve.

## Tasks

- [ ] W1 (S2, S8) spending ledger, backend part: migration, repository and service, reason-code registry, record and summary routes, CLI command, contracts, docs; Risk: item 1 (new table) and item 3 (new routes, additive); route: gentle-ai-worker; stage 1
- [ ] W3 (S3, S8) capture loss ledger in the adapter and its line in `/mnemora:status`; Risk: item 6; route: gentle-ai-worker; stage 1 (parallel with W1 and W4)
- [ ] W4 (S4, S8) memory-as-evidence contract text in the tool guidance and the session index header, pinned by tests; Risk: item 6; route: gentle-ai-worker; stage 1 (parallel)
- [ ] W1b (S2) adapter reporting of injections and curator calls to the ledger; Risk: item 2 (data crossing to the backend) and item 3; stage 2; after W1
- [ ] W2 (S5, S8) inject-on-change and stable content for the session index with budget tests; Risk: item 6; stage 2; after W1b, W4
- [ ] W5 (S6) approval digest on the backend, the adapter and the CLI; Risk: item 2 and 3 (additive field on the apply route); stage 2
- [ ] W6 (S7) first-turn signal: backend route for the two counts, adapter injection, switch off by default; Risk: item 3 (new route) and item 6; stage 3; after W1b
- [ ] W7 docs in Mnemora's own terms and the trial guide update; after each stage

## Log

- L1 (user, 2026-12-25): "comencemos con la nueva version superior" after reconciling the plan; first wave chosen: measurement and foundations (B22, B14, B8, B9, B10); and earlier: "no podemos gastar tokens porque si... debemos diseñarlo para que se use los tokens solo de manera justificada".
- L2 (orchestrator, 2026-12-25): the gate that refuses unjustified model calls is deferred (S9) because the curator and the Consultant are not yet routed through the ledger; the registry and the ledger come first so the gate can be added with data.
