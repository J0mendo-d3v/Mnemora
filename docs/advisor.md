# Mnemora - Advisor (Phase 4)

Phase 4 implements the assisted Advisor described by specs 3.4, 4.3, 7.3,
7.5, 13.1, 14, 17.2-F, 18.2-18.3 and 24.5 (S6-S11; decisions D1, D5-D8).

## What the Advisor does and does not do

The Advisor produces a deterministic, evidence-based structured dictamen from a
question, optional caller-supplied alternatives, the project Context Package and
the effective project profile. It persists the verdict, its evidence
traceability rows and append-only audit events.

- Assisted decision mode only: the user keeps the final decision and
  `authority_required` is always `USER`.
- No LLM and no network call: Phase 4 has no model or prompt contract and never
  transmits content outside the backend.
- No autonomous mode: `advisor_mode = autonomous_decision` is rejected with
  `422` and the exact detail `autonomous_decision is not available in this phase`.
- No external models: `external_models_allowed = true` is rejected with `422`
  and `external_models_allowed must be False in this phase`.
- No writes to memory or code: the Advisor only reads context and writes the
  `advisor_*` and `audit_events` tables. It never modifies memory state,
  content, embeddings or repositories.
- No private reasoning chain is stored, and no question, memory or reason text
  is written to audit events (only lengths and sha256 digests).

## Dictamen fields (S7)

Every `dictamen` object contains exactly these fields:

- `question`
- `context_and_constraints`
- `alternatives_considered` (per alternative: `alternative_id`,
  `supporting_evidence_refs`, `opposing_evidence_refs`, `score`, `risks`)
- `evidence_and_sources` (citation id, kind, score, weight and provenance line)
- `evaluation_and_risks`
- `recommendation`
- `confidence` (`LOW`, `MEDIUM` or `HIGH`; never `VERIFIED`)
- `authority_required` (always `USER`)
- `intervention_level` (`OBSERVATION`, `OBJECTION`, `BLOCK` or `ESCALATION`;
  the Advisor never emits `BLOCK`, it is only ever a recommendation note)
- `pip_version`
- `effective_config`
- `context_hash`
- `generator_id`
- `generator_version`

## Deterministic rules (from `advisor/rules.py`)

Weights and polarity:

- `state_weight`: ACTIVE evidence weighs 1.0; UNCERTAIN facts weigh 0.4 (D5).
- `memory_confidence_weight`: Derive the memory confidence weight from provenance
  completeness (high 1.0 with code symbol or sources plus evidence, medium 0.75
  with any single provenance anchor, low 0.5 otherwise).
- `evidence_weight`: Evidence weight = item score x state weight x memory
  confidence weight.
- `item_polarity`: Constraint items always oppose; other items oppose when the
  text carries a negation marker, else supporting.
- `EVIDENCE_SECTIONS` includes `CONSTRAINT`, so constraints in the constraint
  section participate in evaluation by their kind, never by keywords.
- Constraint scope veto: when a constraint has `applies_to` terms, a term hits
  an alternative when it matches, case- and accent-insensitively on whole words,
  the alternative id, title or description. A hit vetoes that alternative: it is
  reported as an objection risk naming the constraint memory id and text, it is
  included as opposing evidence, and it can never be the recommendation. A
  constraint without `applies_to` falls back to the existing term overlap and
  still counts as opposing evidence. When every alternative is vetoed, the
  recommendation is `insufficient evidence to recommend`; any veto raises the
  intervention level to `OBJECTION` unless escalation wins.

Recommendation and intervention:

- `rank_alternatives`: Rank eligible (non-vetoed) alternatives by descending
  score, keeping caller order on ties.
- `margin_satisfied`: Leader margin over the runner-up is at least 15% of the
  leader score.
- `objection_raised`: Objection when opposing weight reaches half of the leader
  support.
- `decide_intervention`: Escalation wins over objection; the Advisor never emits
  BLOCK. Escalation applies to `HIGH`, `IRREVERSIBLE`, `LEGAL`, `PRIVACY` and
  `SECURITY` impacts. Any constraint veto raises an objection.
- `build_recommendation`: Render the observable recommendation text of the
  dictamen. With no alternatives it emits `gather evidence before deciding;
missing evidence: ...`. With alternatives but no proven margin or supporting
  active evidence it emits `insufficient evidence to recommend; missing
evidence: ...`. Otherwise it emits `recommend <id> (score <score>)`, adding
  `; block recommended pending explicit user approval` for `IRREVERSIBLE` or
  `SECURITY` impacts when an objection is raised.

Confidence:

- `decide_confidence`: LOW by default; MEDIUM needs two active items, HIGH needs
  three plus checks.
- `high_confidence_supported`: HIGH also needs two distinct session origins
  (evidence counts by distinct session, not by repeated references or source
  rows of the same session), no heavy opponent and fresh context.
- `context_is_fresh`: Fresh when every packaged item is unmarked or SYNCED.

## Persistence and audit (S9, D6)

Migration 0010 owns the `advisor_*` tables:

- `advisor_project_profiles` stores one profile per tenant and project; each
  `PUT` increments `profile_version` atomically in the same transaction as its
  audit event.
- `advisor_verdicts` stores status `PROPOSED` through `ACCEPTED`, `REJECTED` or
  `SUPERSEDED`, the full dictamen JSON, `context_hash`, `pip_version`,
  effective configuration, generator id/version and the sha256 `output_hash`
  over the canonical dictamen JSON.
- `advisor_verdict_evidence` stores ordered traceability rows to memory items,
  memory versions, code symbols or events with a deterministic position.
- `advisor_decisions` is append-only: who, ACCEPT or REJECT, reason, timestamp.
  A second decision on a non-`PROPOSED` verdict returns `409`.

Audit events are appended for `advisor.evaluate`, `advisor.decision` and
`advisor.profile_updated`. Payloads carry identifiers, counts and digests only;
question text, memory content, decision reason text and secrets are never
stored in audit payloads. Advisor evidence comes from the project context
package, so it includes ACTIVE currently valid global memories
(`project_id = "*"`) of the same tenant alongside the project memories.

### Timestamps

Advisor timestamp columns store canonical fixed-width UTC text
`YYYY-MM-DDTHH:MM:SS.ffffff+00:00` (naive input is treated as UTC and other
offsets are converted to UTC before writing). Migration 0010 enforces this
invariant with a length and GLOB CHECK on `advisor_verdicts.created_at`,
`advisor_decisions.created_at` and `advisor_project_profiles.updated_at`; a raw
write with any other form fails with `IntegrityError`. `audit_events.created_at`
is owned by migration 0001 (not amended) and is canonicalized by the audit
writer. Migration 0010 was amended in place before its first release to add
these CHECK constraints, so the pinned checksum in the migration test tracks
the amended file and no legacy-row backfill is needed (the branch and 0010 were
never published).

## Threat model

- Access control: every `/v1` route requires `Authorization: Bearer <token>`
  when `MNEMORA_API_TOKEN` is configured (`401` with `WWW-Authenticate: Bearer`
  otherwise).
- Tenant authority: the server tenant (`MNEMORA_TENANT_ID`) is authoritative; a
  foreign `tenant_id` query parameter returns `403` `{"detail": "tenant
not allowed"}` and never reaches business logic. Request bodies reject
  unknown fields, including `tenant_id`.
- Verdict scope: verdict lookup and decisions are scoped by server tenant and
  the required `project_id` query parameter; a verdict of another tenant or
  project behaves as not found (`404`).
- Actor identity: decisions record the server constant `api-user`; a
  caller-supplied `decided_by` field is rejected with `422`.
- Read-only guarantee: evaluation, context building and decisions never write
  memory, embedding or code tables.
- Error boundary: invalid input and domain guard failures return `422` with a
  sanitized `{"detail": ...}` message; SQLite lock/busy returns `503` with
  `Retry-After: 1`; unexpected failures return `500` `{"detail": "internal
error"}` and log a traceback with sanitized route, method, project and tenant
  ids only (never bodies, headers or question text).
- No external transmission: Phase 4 opens no network connection and reads no
  provider secret on the request path.

## Pluggable dictamen generator (D1)

The Advisor depends on the `DictamenGenerator` port:

```python
def generate(
    self,
    request: AdvisorRequest,
    context_package: ContextPackage,
    profile: ProjectProfile,
) -> Dictamen: ...
```

A future external-model adapter would implement this port, be wired behind an
server configuration and require the profile flag `external_models_allowed` to
be explicitly enabled. In Phase 4 that flag is rejected by the profile guard and
the only production implementation is `RuleBasedDictamenGenerator`
(`generator_id = rule-based`, `generator_version = 1`).

## Endpoints

| Method | Path                                         | Purpose                                                                                   |
| ------ | -------------------------------------------- | ----------------------------------------------------------------------------------------- |
| `POST` | `/v1/advisor/evaluate`                       | Build context, generate and persist a `PROPOSED` verdict                                  |
| `GET`  | `/v1/advisor/verdicts/{verdict_id}`          | Read one verdict (requires `project_id`)                                                  |
| `GET`  | `/v1/advisor/verdicts`                       | List project verdicts with optional `status`, `limit`, `offset` (max `10000`) and `total` |
| `POST` | `/v1/advisor/verdicts/{verdict_id}/decision` | Record `ACCEPT` or `REJECT` on a `PROPOSED` verdict                                       |
| `GET`  | `/v1/projects/{project_id}/profile`          | Effective project profile plus `stored`                                                   |
| `PUT`  | `/v1/projects/{project_id}/profile`          | Validate and persist profile, incrementing version                                        |
| `POST` | `/v1/context/build`                          | Provisional Context Engine package and diagnostics                                        |

Evaluate request limits: `question` 1 to 4000 characters, 0 to 10 alternatives
(each id and title at most 200 characters, description at most 2000),
`context_budget_bytes` between 2048 and 131072. Decision requests accept
`outcome` `ACCEPT` or `REJECT` and `reason` up to 1000 characters.

The evaluate response derives `citations` from the persisted verdict evidence
rows. Build diagnostics are optional enrichment: when the captured build result
is unavailable, `diagnostics` is `null` and `context_diagnostics_unavailable`
is `true` instead of failing after the verdict was persisted.

Verdict listing is filtered by status in SQL, ordered by `created_at DESC, id
DESC`, reports the filtered `total`, and rejects `offset` above `10000` with
`422`. Verdict lookup, listing and decisions are always scoped by the server
tenant and the required `project_id`.
