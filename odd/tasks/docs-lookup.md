# Documentation lookup: verified consultation of external documentation

STATUS: planned for a later version, scheduled right after the reference notes (B23) and before the memory autonomy work (B17). Nothing in this document is started. It is the owner of a capability that three other plans use: the corroboration of failure-born memories (`odd/tasks/memory-autonomy.md`, S6 and S11), the specialists of the Consultant (`odd/tasks/consultant.md`, S4) and the reference notes (B23).

Documentation rule (user): docs, code comments, commits and PR text present these features as Mnemora's own design. Never name outside projects as the origin of an idea. Integrations may be named as integrations: the documentation lookup server context7 is named here as an integration.

## Specs

- S1 (user, L1): context7 is important for Mnemora; the brain must be able to consult it, and the consultation is part of how the Consultant and the memory verify what they know.
- S2 (who calls it): the agent calls the documentation server through the host (in Pi it is an MCP server whose tools reach the model as `mcp__<server>__<tool>`); Mnemora does not call it and its backend never has network access. The person enables the server with the host's own command; Mnemora never installs or enables it, and `mnemora doctor` reports whether a documentation lookup server is configured.
- S3 (verified observation): the adapter observes the result events of the documentation server tools and records only metadata: the library identifier, the version when the result states it, the digest of the question, the digest of the result, the size in bytes, the tool call id, the session and the time. It never records the question text or the documentation text. The names of the tools are verified when the unit is built.
- S4 (lookup record): the backend stores the record in a scoped table through a route used by the adapter (bounded, idempotent per tool call id, tenant and project scoped, purged by delete by origin as every session-derived row). The record is what makes a documentation citation real.
- S5 (citations must be verified): a reference note (B23), a memory evidence entry or a specialist finding that cites documentation must cite a lookup record id that exists in the same tenant and project; a citation without a matching record is refused as unverified; the claim of a model about having consulted documentation is never accepted by itself.
- S6 (use as evidence): a note states a verdict (`supports`, `contradicts`, `inconclusive`) and a distilled summary of at most 400 characters. `supports` adds the documentation points of the memory autonomy score; `contradicts` demotes the memory to uncertain and shows it to a person; `inconclusive` adds nothing. A failed, timed-out or empty lookup is recorded as `not_run` and never counts as corroboration.
- S7 (reuse and cost): lookups are reused by library, version and question digest within a time limit: before a new lookup, the adapter guidance tells the agent to search the reference notes of that library first, and a repeated lookup with the same digest is reported as a repeat in the activity line. Every lookup is a row of the spending ledger with the reason code `docs_lookup` and the estimated tokens of the result, which entered the agent context.
- S8 (privacy): what leaves the machine is the library identifier and the question written by the agent; the adapter filters the question for sensitive data with the shared catalog and, in `confirm` mode or for the hard limits, may block a lookup whose question contains filtered patterns or text copied from a memory; a one-time confirmation per project tells the person what is sent and where; nothing from a memory is sent.
- S9 (not to build): calls from the backend, sending memory text, installing or enabling the server, storing documentation text wholesale, accepting a citation by the model's word, and treating a lookup result as an instruction.

## Tasks (all pending, later version)

- [ ] DL1 (S3, S4) lookup record: migration, repository, service, route, registry of the observed fields, purge by origin, contracts; Risk: item 1 and 3; stage 1; after W1 (ledger)
- [ ] DL2 (S2, S3, S8) adapter observation of the documentation server tool results, the one-time confirmation, the sensitive-data check of the question, the doctor check; Risk: item 2; stage 1; after DL1
- [ ] DL3 (S5, S6) citation validation for reference notes, memory evidence and specialist findings, with the verdicts and the `not_run` rule; Risk: item 2; stage 2; after DL1 and B23
- [ ] DL4 (S7) reuse by digest, the guidance to search the notes first, and the ledger reason code; stage 2; after DL1
- [ ] DL5 evaluation: fabricated citation refused, contradicting documentation demotes, failed lookup is not corroboration, repeated lookup reported, sensitive question blocked; stage 3
- [ ] DL6 docs in Mnemora's own terms and the setup guide for enabling the server; after each stage

## Log

- L1 (user, 2026-12-25): "context7 es importante"; asked how many specification notes are not developed.
- L2 (user, 2026-12-25): chose to give context7 its own unit and to schedule it right after W1 and B23; chose not to enable the server in the host yet.
- L3 (orchestrator, 2026-12-25): the design was changed from "the adapter calls the documentation tool" to "the agent calls it and the adapter observes and verifies", because it is not verified that an extension can call another tool and because the observed record also stops invented citations.
