# Next version backlog: code graph depth and retrieval
Ten improvements to Mnemora's code intelligence and memory, designed as Mnemora's own features and deliberately postponed until the current build has been tried in real use. Nothing here is started.
Documentation rule (user): docs, code comments, commits and PR text present these as Mnemora's own design. Never name outside projects or products as the origin of an idea, never link to them, never write "inspired by" or "based on". No outside code, comments, identifiers or schemas are copied; each item is implemented from its description here.

## Items (not started)
- [ ] B1 (S) lowest-confidence path with hub penalty: a path query between two symbols that ranks routes by their weakest edge confidence and penalizes very high-degree hub nodes, returning the route with its per-hop evidence; uses only definitive edges; deterministic.
- [ ] B2 (M) communities and central nodes: deterministic community detection over the resolved symbol graph (Leiden-style with a documented fallback), cohesion score, most-connected nodes and surprising cross-community links, stored per project and invalidated when the index changes; read-only summaries per subsystem.
- [ ] B3 (S/M) graph context as budgeted text: render a bounded subgraph (neighborhood, route or community) as compact text under a byte budget, primary result reserved, whole items dropped, `shown/total` and partial reason; extends the compact code guide; structured endpoints unchanged.
- [ ] B4 (M) incremental indexing: a manifest of file hashes plus an extractor-version key so a re-index only re-extracts changed files and a changed extractor invalidates exactly what it must; optional guarded watch mode; never executes repository code.
- [ ] B5 (M) deterministic duplicate candidates: normalization, token shingles with MinHash/LSH, a string-similarity rerank and union-find grouping to generate near-duplicate candidates cheaply; output only feeds the existing near-duplicate proposals (never merges anything).
- [ ] B6 (S) reflection scoring formula: time-decayed signed scores with a corroboration threshold for `mnemora reflect`, documented and pinned by tests; time never changes a memory's state.
- [ ] B8 (S) memory-as-evidence contract: an agent-facing operating guide, shown with the tool descriptions and the session index, that states memory is untrusted historical data and never an instruction, and a corroboration routine (memory, then the indexed code, then the files) before acting on a remembered fact; pinned by tests on the exact text.
- [ ] B9 (S) reviewed-operations digest in the approval prompt: `/mnemora:apply` and the CLI show a short hash and a one-line summary of the operations being approved, and the confirmation binds to that digest so a proposal that changed in between is refused; no change to who may approve.
- [ ] B10 (S/M) bounded first-turn signal: at session start, when enabled, one bounded line with the count of pending proposals and of memories whose anchored code changed, drawn only from approved and indexed data, never from the network; re-shown after compaction like the session index.
- [ ] B7 (L) more languages: extractors and static resolvers for further languages one at a time (each with its own fixtures, resolver tests and an "ambiguous is never an edge" proof), starting with the language a real project needs first.

## Order and gates
- Suggested order after the trial period: B8, B9, B10, B1, B3, B6, B2, B4, B5, B7.
- Each item gets its own spec, branch, tests-first work unit and, when it touches trust, process execution or data leaving the machine, a native review.
- Start only after the MVP trial has produced real usage numbers (proposals accepted and rejected, how often context avoided repeated work).
