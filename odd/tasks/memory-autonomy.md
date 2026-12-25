# Memory autonomy: rule-based promotion without a person in the loop

STATUS: planned for a later version. Nothing in this document is started. It starts after the MVP trial has produced real usage numbers (see `odd/tasks/next-version-backlog.md`, B17).

Mnemora promotes candidate memories by deterministic, auditable evidence rules, so daily work does not depend on a person approving each memory. A person keeps the destructive and authority-changing actions and can undo everything the system does.
Branch: feat/memory-autonomy (from main; one commit per work unit; chained PRs per stage).
Documentation rule (user): docs, code comments, commits and PR text present these features as Mnemora's own design. Never name outside projects as the origin of an idea. Integrations may be named as integrations.

## Specs

- S1 (user, L1): memories must not need a person approving each one; the brain must work autonomously and safely for daily work, and the person intervenes in destructive things.
- S2 (three questions): every candidate is judged on whether it is true, useful and safe; each has its own evidence. Safe is a gate (a failure blocks promotion); true and useful add up as points.
- S3 (evidence score): a deterministic, versioned rule table turns evidence into integer points per candidate, stored with the reasons and the rule-table version, recomputed when evidence changes. Initial points (to calibrate with real use): source USER +3, AGENT +1, UNTRUSTED blocks; each additional distinct session with the same evidence +1; fail-to-success proof +2; useful outcome +1; corrected or dead_end outcome -2; current code anchor +1, stale anchor -1; a documentation corroboration +1 (phase 2); contradiction with a confirmed memory or with the code blocks. The source trust is assigned by the server, never by the client.
- S4 (promotion): thresholds by authority, versioned with the table. Low-authority kinds (fact, note, gotcha, dead_end, convention) become provisional at 2 points and confirmed at 5. High-authority kinds (decision, constraint, preference) become provisional only when at least one evidence comes from a USER source and the score is at least 4, and confirmed at 7 or by a person. A provisional memory is ACTIVE with trust class `provisional`, shown in context as "sin confirmar", limited to a small count per query, and it can never veto an alternative in the Advisor; only a confirmed constraint vetoes.
- S5 (autonomous by default, user decision L2): the autonomy level is per project: `strict` (today's behavior), `assisted` (shadow mode: compute and record what would be promoted, apply nothing, show it in the digest) and `autonomous` (promote by rules). The default for a new project is `autonomous`; the other two are one switch away; a global kill switch returns every project to `strict`.
- S6 (failure-born memories, user decision L3): a memory whose evidence is a failure enters UNCERTAIN with the label "posible causa, sin verificar", is shown with a low cap, never as a rule, and never vetoes. It leaves UNCERTAIN only by (a) a fail-to-success proof: the same tool and command signature failed and later succeeded after file changes in the same session, matched deterministically from the capture journal; (b) a linked reason with evidence (a code anchor, a symbol or a test result); (c) the same finding in two distinct sessions; (d) a person; or (e) later a documentation corroboration. Contradicted evidence demotes to UNCERTAIN and never deletes.
- S7 (safety rails): a per-session and per-project cap on automatic promotions; UNTRUSTED origin and imperative or command-like text are never promoted automatically; sensitive-data filtering as today; every automatic promotion has an audit event with the score, the reasons and the rule-table version, and a one-step human undo restoring the previous state; automatic demotion on contradiction or stale anchor evidence; time lowers priority and never changes state.
- S8 (always human): delete and purge; deprecating or superseding a memory a person confirmed; changing configuration and the autonomy level; sending anything out of the machine; promoting anything from an UNTRUSTED source.
- S9 (digest): a bounded human-readable digest of what was promoted, demoted, left unverified and blocked since the last look, with one-step confirm, undo and reject per item and "confirm all low risk"; nothing waits for it.
- S10 (measurement): the corpus and metrics for promotion quality: share of promoted memories later corrected or undone, false promotions on adversarial cases (injected instructions, repeated wrong errors, contradicting facts), blocked-correctly rate, and the points distribution; reported in the evaluation harness and in the digest.
- S11 (phase 2, optional): documentation corroboration through the harness documentation-lookup tool (context7) from the adapter, with a one-time confirmation, sending only a library identifier and a short question, never memory text; the result is stored as evidence with source, version and date and only adds points or flags a contradiction.
- S12 (not to build): an LLM judging memories, promotion of UNTRUSTED text, silent deletion, a score that grants authority by itself, and any network call from the backend.

## Tasks (all pending, later version)

- [ ] T1 (S3, S4) trust class and evidence score: migration (trust class, score, reasons, rule-table version), deterministic scoring engine and rule table, pure and unit-testable; Risk: item 1 and 2; route: gentle-ai-worker; stage 1
- [ ] T2 (S5, S7) autonomy level per project with shadow mode, kill switch and caps; Risk: item 2; stage 1; after T1
- [ ] T3 (S4, S7) automatic promotion, automatic demotion, audit events and human undo; Risk: item 1 and 2; stage 2; after T2
- [ ] T4 (S6) failure-born memories: fail-to-success proof from the capture journal, UNCERTAIN entry and exits; Risk: item 6; stage 2; after T1
- [ ] T5 (S4) context and session index: provisional label, caps, Advisor veto only for confirmed; Risk: item 3; stage 3; after T3
- [ ] T6 (S9) digest and review surfaces on CLI, HTTP and Pi: confirm, undo, reject, confirm all low risk; Risk: item 2; stage 3; after T3
- [ ] T7 (S10) evaluation: adversarial and calibration corpus, promotion metrics, baseline report; stage 4; after T3, T4
- [ ] T8 docs in Mnemora's own terms and the MVP trial guide update; after each stage
- [ ] T9 (S11) phase 2 documentation corroboration through the adapter; Risk: item 2; after T7

## Log

- L1 (user, 2026-12-25): the memory saving needs a person approving each memory; the brain must work autonomously and safely for daily work and the person intervenes in destructive things.
- L2 (user choices, 2026-12-25): autonomy active from the start (not shadow first); every kind eligible for automatic promotion including decisions, constraints and preferences; provisional memories appear in context labeled and capped; failure-born memories are uncertain until demonstrated.
- L3 (user, 2026-12-25): information born from an error must be flagged as not trustworthy until it is demonstrated or its cause is explained; the brain should be able to consult a documentation-lookup tool (context7) for that.
- L4 (orchestrator decision on L2, to be confirmed by the user): high-authority kinds require a USER-sourced evidence and a higher score before they become provisional, and only confirmed constraints veto, so an agent cannot write its own binding rules; this limits the L2 choice without removing it.
- L5 (user, 2026-12-25): all of this belongs to a later version; finish the MVP and try what exists first.
