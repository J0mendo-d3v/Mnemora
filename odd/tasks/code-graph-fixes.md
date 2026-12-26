# Code graph fixes: make the symbol graph answer callers, callees and impact

Branch: feat/code-graph-fixes (from main after W6; one commit per work unit).
Goal: the symbol graph must be reliable; today `callers` of a method returns no relations although its call sites exist, and the other graphs must stay green.

## Specs

- S1 (user, L1): the symbol graph has to work; find the problem and check that the other graphs work.
- S2 (diagnosis, G1): a static call to a method of a class defined in the same file (`LocalClass.method()`) must produce a CALLS edge, not an unresolved reference.
- S3 (diagnosis, G1): `callers` and `impact` must report, for a method with no resolved edge, the caller-side unresolved references that end in `.<method>`, so an empty result is never silent.
- S4 (diagnosis, G1): nested function declarations are symbols, so `search` finds them (for example `registerRoot` inside `createCodeIndexController`).
- S5 (diagnosis, G1): the adapter code tool resolves a bare name (no dotted qualification) through a search first, auto-selecting a unique hit and returning candidates otherwise.
- S6 (diagnosis, G1): `this.<field>.<method>()` resolves through the declared type of the field when it is known; when it is not known the reference stays unresolved and visible (S3).
- S7: golden queries for callers and callees pin the relation behavior; each fix has a test that fails before it.
- S8 (not to build): any name-only CALLS edge (no guessing), any model call, any change to who may register a root.

## Tasks

- [x] G1 DONE 02900db (assess medium, review not due; spot check on 47 tests, formats and contracts, worker suite 416 green) (S2, S3, S4, S6, S7) backend: fix the fallthrough in `_resolve_member_call` (`backend/src/mnemora/infra/codeintel/typescript_resolver.py`), surface caller-side unresolved references in `callers` and `impact` (`code_intel/queries.py`, `infra/sqlite/code_queries.py`), extract nested function declarations (`typescript_extractor.py`), resolve `this.field.method()` through the field's declared type, golden queries for callers and callees; Risk: item 6 (and item 3 for the additive fields of the callers response); route: gentle-ai-worker
- [x] G2 DONE (assess medium, review not due; adapter suite 570 green) (S5, S7) adapter: search-first fallback for a bare name in the code tool; Risk: item 6; route: gentle-ai-worker; after G1
- [ ] G3 verify on a real index: re-index the repository after the fixes and repeat the diagnosis probes (callers of `SpendReporter.report` show the two call sites)

## Log

- L1 (user, 2026-12-26): "me refiero al grapho de simbolos, tienen que funcionar, identifiquemos el problema, y si los demas graphos estan funcionales"
- L2 (orchestrator, 2026-12-26): diagnosis by an isolated verifier run. Root causes: (1) control-flow bug in `_resolve_member_call` drops the edge of a resolvable local static call; (2) caller-side unresolved references are not shown by `callers`; (3) nested functions are not extracted; (4) the Pi code tool sends a bare name as qualified name. Other graphs work: co-change, near-duplicates and relations, memory anchors, context engine. Staleness: a sync only happens after FILE_CHANGED events of a registered root or by hand; a new session does not sync an already registered root.
