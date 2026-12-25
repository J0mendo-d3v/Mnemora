# Token economy: spend tokens only when it is justified

STATUS: planned for a later version. Nothing in this document is started. It is a cross-cutting requirement for every feature that injects text into an agent or calls a model (the session index, the continuity block, the first-turn signal, the compact guide, the curator model, the Consultant and its specialists). It is measured during and after the MVP trial (see `odd/tasks/next-version-backlog.md`, B22).

Documentation rule (user): docs, code comments, commits and PR text present these features as Mnemora's own design. Never name outside projects as the origin of an idea.

## Specs

- S1 (user, L1): tokens must not be spent for no reason; the system is designed so that tokens are used only in a justified way.
- S2 (spending ladder): every capability climbs a ladder and moves up one step only with a reason: (1) deterministic and free; (2) already computed (a stored verdict, a cached report, a deduplicated answer); (3) a cheaper model or a lower effort; (4) the frontier model at high effort. The reasons that justify climbing are a closed list: impact medium or high, evidence insufficient at the lower step, a contradiction that the lower step cannot resolve, a hard limit that requires analysis, or an explicit request from a person.
- S3 (declare before spending): every model call and every injection of text into an agent declares a reason code from that list, the feature that requests it and a token budget before it happens. A request without a valid reason is refused and the refusal is recorded. The record keeps the reason, the estimate, the real usage when the harness reports it, and whether the result changed what happened next.
- S4 (inject only on change): passive injections are sent only when they change: the session index once per session and again after compaction; the continuity block only after compaction; the first-turn signal only when it is not zero; memory before a file read only when anchored memories exist and not twice for the same file in a session.
- S5 (stable content): injected blocks have a stable prefix: no timestamps, stable ordering and stable references, so that the provider cache can reuse them; a change in an injected block must be a change in meaning.
- S6 (progressive disclosure): a cheap index first and detail on demand, always with `shown/total` and a pointer; no feature returns full content when a bounded answer is enough.
- S7 (reuse before repeat): identical questions return the stored verdict; specialist reports are reused for the same context hash and task digest while the evidence has not changed; the same file is not analyzed twice in one consultation.
- S8 (effort by task, user decision L2): the effort of a model call depends on the task. Synthesis, hard decisions and relevant contradictions use `high`. Auxiliary specialist work (verification, lookup, formatting of evidence) may use a lower effort that the model supports, chosen by the routing table of the Consultant; the effort used is recorded. This refines the earlier rule that both consultant models always run at `high`: the models are configured at `high` as their ceiling and the effort is lowered only for auxiliary work.
- S9 (budgets are tested): every new feature ships with a declared token budget and a test that fails when the budget is exceeded, as the byte budgets are tested today; budgets are per call, per session and per day and project.
- S10 (everything has a switch and starts conservative): each injection and each model use has a switch; the defaults are off or low until the measured value justifies more.
- S11 (spending ledger): a per-source ledger (injection, tool results, curator model, Consultant, specialists) with estimated and real tokens, the reason code and the result, readable by the person; it feeds the daily cap of the Consultant and the digest.
- S12 (value measures): injected tokens per session against how often the injected content was used or marked useful (the share of injections never used); consultations that changed a decision against those that did not; cost per accepted decision; savings estimates are always labelled as estimates and are never presented as a measured saving of tokens or of answer quality.
- S13 (honesty about estimates): until the harness reports real usage per call, sizes are estimated from characters with a documented ratio; the documentation says so and the reports show which figures are estimated.
- S14 (not to build): spending without a reason code, a feature whose cost is unknown, silent escalation to a higher step, injection of content the agent has already received unchanged, and any claim of savings without a measurement method.

## Tasks (all pending, later version)

- [ ] TE1 (S2, S3, S11) reason-code registry, the gate that refuses unjustified calls and injections, and the spending ledger; Risk: item 6; stage 1
- [ ] TE2 (S4, S5) inject-on-change and stable-content rules applied to the session index, the continuity block, the first-turn signal and memory before a file read, with tests on exact bytes; stage 1; after TE1
- [ ] TE3 (S7) verdict and report reuse by digest and context hash; stage 2; after TE1
- [ ] TE4 (S8, S2) the effort routing table in the Consultant and the ladder in the consultation lifecycle; Risk: item 2; stage 2; after TE1 and the Consultant tasks C4, C5
- [ ] TE5 (S9, S10) budget tests for every injected block and every model call, and the switches; stage 2
- [ ] TE6 (S12, S13) value measures and the digest report; stage 3; after TE1
- [ ] TE7 docs in Mnemora's own terms; after each stage

## Log

- L1 (user, 2026-12-25): "debemos tener en cuenta que no podemos gastar tokens porque si... debemos diseñarlo para que se use los tokens solo de manera justificada".
- L2 (user, 2026-12-25): chooses to allow a lower effort for auxiliary tasks, with the highest effort kept for synthesis and hard decisions; chooses to measure injected tokens against use only in the later version, not in the current trial guide.
- L3 (orchestrator, 2026-12-25): the passive injections that were recommended as the way to reach the agent are the ones that spend tokens whether or not they are used, so S4 and S12 are the first things to implement and measure.
