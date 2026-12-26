# Process auditor: a Consultant-side watcher of the development process

Branch: one branch per unit from main; chained PRs by stage.
Goal: warn the person, early and with evidence, when the process drifts: a written specification is not fully covered, an architecture recommendation was due and missing, something was assumed to work and never verified, a unit that needed review skipped it, or a pending item was forgotten. The auditor is advisory: it never blocks a write and never drives the developer agent.

## Specs

- S1 (user, L1): the development showed gaps nobody warned about (specifications not followed, no architecture recommendations, graphs assumed operational and never checked, no review prompted, nothing reported as missing); build a Consultant-side agent that watches for these.
- S2 (deterministic core, zero tokens): the checks are rules over data Mnemora already holds or can hold (task documents, commits, review lineage records, the capture journal, test and probe events); each warning carries a rule id, the evidence references it rests on, a closed confidence enum (no numeric scores) and a stable key (rule and location).
- S3 (coverage invariant): every changed unit has a status (reviewed, skipped with a reason, waived by a person); a unit with no status is warned.
- S4 (claim against evidence, revision bound): a task or report marked done or operational must reference a passing check taken at the current revision of what it claims; an edit after the last matching passing check, or a stale revision, is warned. Detection uses structured fields of the task record, never keyword scanning as the core.
- S5 (specification matrix): each specification id maps to tasks, commits and tests with a status (covered, partial, none, unverified); every partial item carries an acceptance check with an observable pass condition; a task checked done without evidence is warned; an intentional departure from the specification needs a recorded reason or it is reported as unexplained.
- S6 (operational checklist): a component is not reported operational until a live probe against the real running instance, at the current revision, returned the expected result; the probe set per component is declared (for example, the code graph: search, callers through a call, a nested symbol, freshness).
- S7 (decision-class triggers): ordered path and pattern rules (migrations, dependency manifests, lockfiles, CI, public contracts, security paths, new modules) require a consultation or review record, or a waiver by a person; a preview lists the reason per changed path at zero cost.
- S8 (review-tier compliance): the risk tier derived from the rubric and the assessment must have its review lineage; the tier can never be lowered by the auditor.
- S9 (pending register): open items (advisories, deferred hardening, unapplied migrations, needed restarts, open questions) stay listed until a commit or a record closes or waives them; an unchanged item is not repeated inside its backoff; nothing is dropped, low-priority items go to a digest.
- S10 (anti-noise): acknowledged warnings stay quiet, a revert of an applied fix is flagged once, repeated unresolved warnings become one escalation, a per-session warning budget applies, every warning needs evidence; silence never means verified.
- S11 (Consultant only where judgment is needed): the architecture recommendation when a trigger fired without a record, and the verdict on ambiguous specification rows; fresh context, one reason-coded call per item, within the token economy gate; a second fresh call tries to disprove an architecture warning and only survivors are shown; a failed or silent reviewer is recorded as not run, never as clean.
- S12 (asymmetric verifier): a warning can be dropped only by citing a record that contradicts it; security, unverified-claim and pending-item warnings are protected and cannot be dropped by a model.
- S13 (measurement first): a ledger counts, per rule, warnings shown, acknowledged, overridden and later disproven; a rule is kept, tuned or removed from those rates; no learned suppression before the rates exist.
- S14 (delivery): warnings reach the person through the existing first-turn line and the activity layer, bounded and off by default until calibrated; untrusted text (diffs, agent output, memory) is wrapped in per-call random delimiters before any model sees it.
- S15 (not to build): any model call in the deterministic core, a per-turn review, a judge that tells the agent to keep working, blocking writes, learned suppressions, posting outside the machine, keyword scanning as the core of a check, numeric confidence, skipping tests by default, copying code, prompts or text from any outside project, naming an outside project in repository docs, commits or comments.

## Stages and order

- Stage A (data and the cheapest checks): P1 ledger and pending register (S9, S13), P2 coverage invariant and tier compliance (S3, S8). Gate: seeded fixtures flag the planted gaps and nothing else.
- Stage B (the failures we lived): P3 claim against evidence and the operational checklist (S4, S6), P4 specification matrix and declared deviations (S5). Gate: replaying this project's closed units flags the known gaps (W5 CLI order, W9 refusal on error, graphs assumed operational).
- Stage C (decisions): P5 triggers and preview (S7), P6 anti-noise and delivery (S10, S14). Gate: warning rates from the ledger within the agreed threshold.
- Stage D (judgment): P7 Consultant lens for architecture and ambiguous rows (S11, S12); after the Consultant exists (B18).

## Tasks

- [ ] P1 (S2, S9, S13) backend: audit ledger, warning model, pending register with backoff and dedupe; Risk: item 1 (migration) and 6; stage A
- [ ] P2 (S3, S8) backend: coverage invariant and review-tier compliance over task documents, commits and lineage records; Risk: item 6; stage A
- [ ] P3 (S4, S6) backend and adapter: claim against evidence at the current revision, operational probes per component; Risk: item 6; stage B
- [ ] P4 (S5) backend: specification matrix with ids, acceptance checks and declared deviations; Risk: item 6; stage B
- [ ] P5 (S7) backend: ordered trigger rules, preview, waivers; Risk: item 6; stage C
- [ ] P6 (S10, S14) backend and adapter: noise controls, budget, delivery through the first-turn and activity lines; Risk: item 3 and 6; stage C
- [ ] P7 (S11, S12) Consultant: architecture lens and falsification pass; Risk: item 2; stage D; after B18

## Immediate practice (no code): the orchestrator applies S4, S5 and S6 by hand from now on

At every unit close: list each specification id with the observed example that covers it, run the operational probe of the component against the live instance, and list the open items; record them in the tracker.

## Log

- L1 (user, 2026-12-26): the gaps seen in this development (specifications not followed, no architecture recommendations, graphs assumed operational, nothing flagged or sent to review) can be learned from; asked for a Consultant-side agent watching for them, and for an analysis of four outside code-review projects.
- L2 (orchestrator, 2026-12-26): analyses converge: nearly all checks are deterministic and cost no tokens; the judgment cases are architecture and ambiguous specification rows.
