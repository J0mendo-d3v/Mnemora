# Process auditor: data, lifecycle, pending register and measurement ledger

The process auditor is a Consultant-side watcher of the development process. It
warns the person, early and with evidence, when the process drifts: a written
specification is not fully covered, an architecture recommendation was due and
missing, something was assumed to work and never verified, or a pending item was
forgotten. It is advisory: it never blocks a write and never drives the
developer agent.

This unit (P1) delivers the deterministic data and rules foundation. It makes
**no model call** and **no network call**: every operation is a local SQLite
write or read over data Mnemora already holds.

## What is built in this unit

- Migration `0026_process_audit.sql` with the `process_audit_` prefixed tables
  (additive; earlier migrations are unchanged).
- The domain package `mnemora.process_audit`: closed enums, frozen models,
  declared bounds, the S19 lifecycle transition table and its typed errors.
- The service `ProcessAuditService`: idempotent finding recording, settled
  warnings, per-session warning budget, repeated-unresolved escalation, the
  pending register with exponential backoff and digest, and the S13 measurement
  counts.
- HTTP routes under `/v1/audit/process/...`, the `mnemora audit` CLI command
  group and exported contracts.

## What is NOT built yet

- No rule or detector is implemented here: coverage, claim against evidence,
  the operational checklist, the specification matrix, decision-class triggers
  and the bug-class catalog arrive in later units (P2 to P5, P8). Rules only
  record findings through this ledger.
- No delivery yet: the first-turn line, the activity line and the digest
  delivery are wired in a later unit. `select_findings_for_display` is the
  service entry point they will call.
- No Consultant model, no lens, no falsification pass and no autonomous
  correction: the model-backed specialist (P7, P9) does not exist yet. The
  auditor only warns and uses zero tokens (S15).
- No project setting `audit_mode` and no autonomous correction classes.
- No learned suppression and no calibration replay.

## Data model

Migration `0026_process_audit.sql` creates four tables, all scoped by
`tenant_id` (`default` by default) and `project_id`. Timestamps use the
canonical fixed-width UTC ISO text (`YYYY-MM-DDTHH:MM:SS.ffffff+00:00`) enforced
with `CHECK` constraints, like migrations 0023 and 0025. No table stores content
text.

### `process_audit_findings`

One row per finding: `id`, `tenant_id`, `project_id`, `rule_id`, `location`,
`stable_key` (unique per tenant and project; stable key = `rule_id#location`,
where `#` cannot occur in a rule id so the two parts stay unambiguous even when
either contains `:`),
`severity` (`blocker`, `major`, `minor`), `confidence` (`high`, `medium`,
`low`), `finding_class` (`security`, `unverified_claim`, `pending_item`,
`process`, `coverage`, `traceability`, `other`), `specification_ids` (JSON array,
at most 16), `evidence_refs` (JSON array of `{kind, ref}`, between 1 and 8,
never content text), `status`, `shown_count`, `repeat_count`, `reverted`,
`last_shown_at`, `created_at`, `updated_at`, `expires_at`.

`updated_at` is the last observation time (`last_seen`). A finding is never
stored without at least one bounded evidence reference; the reference identifier
matches `[A-Za-z0-9._:/#@-]{1,256}` so it can name a file, commit, task, test,
probe, review, migration, record or event but can never carry content text.

### `process_audit_events`

Append-only lifecycle history: `finding_id`, `from_status`, `to_status`,
`actor_kind` (`orchestrator`, `check`, `person` only), `reason`, `evidence_ref`,
`created_at`. `BEFORE UPDATE` and `BEFORE DELETE` triggers abort any mutation,
the same guard the advisor decisions table uses. Finding ids are plain text
snapshots without a foreign key so the append-only history survives the
eviction of an expired finding from the bounded working set.

### `process_audit_pending`

The pending register: `id`, `item_key` (unique per tenant and project), `title`,
`source` (`advisory`, `deferred_hardening`, `unapplied_migration`,
`needed_restart`, `open_question`), `opened_at`, `last_shown_at`,
`backoff_stage`, `closed_at`, `closure_ref`, `waived_by`, `waiver_reason`. A
closed item has `closed_at` plus a `closure_ref`; a waived item has `closed_at`,
`waived_by` and a non-empty `waiver_reason`; the two closures are mutually
exclusive.

### `process_audit_session_shown`

Per-session display history (`session_id`, `finding_id`, `shown_at`) backing the
per-session warning budget; rows cascade when their finding is evicted.

## Lifecycle of a finding (S19)

Statuses: `open`, `acknowledged`, `corrected`, `waived`, `disproven`, `expired`.
The transition table is enforced in code (`mnemora.process_audit.lifecycle`) and
every violation raises the typed `IllegalTransitionError`:

| From           | Allowed targets                                               |
| -------------- | ------------------------------------------------------------- |
| `open`         | `acknowledged`, `corrected`, `waived`, `disproven`, `expired` |
| `acknowledged` | `open`, `corrected`, `waived`, `disproven`, `expired`         |
| `corrected`    | `open`, `expired`                                             |
| `waived`       | `expired`                                                     |
| `disproven`    | `expired`                                                     |
| `expired`      | none                                                          |

Rules enforced on every transition:

- No transition can be made by an actor kind `model`. A model can never mark a
  finding resolved; only the orchestrator, a deterministic check or a person
  sets a lifecycle status.
- `corrected` needs an evidence reference supplied by the orchestrator or a
  deterministic check (`actor_kind` `check` or `orchestrator`; never a person or
  a model).
- `waived` needs actor kind `person` and a non-empty reason.
- `disproven` needs a reference to a contradicting record. A protected finding
  class (`security`, `unverified_claim`, `pending_item`) can only be disproven
  by a person.
- `acknowledged` and `expired` accept any non-model actor kind.

Every accepted transition appends one row to `process_audit_events`.

## Anti-noise rules of the service (S10)

- **Idempotent record.** `record_finding` is keyed by the stable key
  (`rule_id#location`) within the tenant and project. A repeat of an `open` or
  `acknowledged` finding updates `updated_at` (`last_seen`) and increments
  `repeat_count`, creates no duplicate row and never resets an acknowledgment.
- **Revert flagged once.** A repeat of a `corrected` finding reopens it once
  (`corrected` to `open`), sets `reverted` and appends one lifecycle event with
  actor kind `check` and reason `revert...`. Later repeats behave as an `open`
  finding; a `waived`, `disproven` or `expired` repeat is a settled no-op.
- **Settled warnings stay quiet.** `select_findings_for_display` never shows an
  acknowledged (or otherwise settled) finding again, in any session.
- **Per-session warning budget.** At most `MAX_WARNINGS_PER_SESSION` (5)
  warnings are shown per session; the display history makes the budget hold
  across calls. Findings beyond the budget go to the session's digest list, and
  findings beyond the page bound set `truncated`; nothing is dropped silently.
- **Repeated unresolved escalation.** The sixth repeat of an unresolved finding
  (`ESCALATION_REPEAT_THRESHOLD`, 6) creates exactly one escalation finding with
  rule id `<rule_id>.escalated` (or a deterministic bounded identifier when the
  readable form would exceed the bounds, encoded injectively over distinct rule
  ids at the same location), same location, class and evidence. If no distinct
  escalated rule id fits within `MAX_KEY_LENGTH`, the escalation is refused with
  `ProcessAuditLimitError`. Further repeats never create another escalation
  finding.
- **Findings per project cap.** A project holds at most
  `MAX_FINDINGS_PER_PROJECT` (200) findings. When the cap is reached, the
  oldest expired finding is evicted first (non-null `expires_at` before null,
  then `expires_at`, `created_at`, `id`); when no expired finding exists the
  record is refused with `ProcessAuditLimitError` and nothing is dropped.

## Pending register (S9)

- `add_pending_item` is idempotent by key within a project.
- `close_pending_item` closes an open item citing a bounded commit or record
  reference; `waive_pending_item` closes it as a person with a non-empty reason.
  Closing or waiving a settled item raises `ProcessAuditConflictError`.
- `due_pending` returns the items due for display plus the digest list of the
  lower-priority rest. The backoff schedule is a declared constant pinned by a
  test:

| `backoff_stage` after a display | Delay before the next display |
| ------------------------------- | ----------------------------- |
| 1                               | 3600 s                        |
| 2                               | 7200 s                        |
| 3                               | 14400 s                       |
| 4                               | 28800 s                       |
| 5                               | 57600 s                       |
| 6 (cap)                         | not shown again; digest only  |

`BACKOFF_SCHEDULE_SECONDS = (3600, 7200, 14400, 28800, 57600)` and
`MAX_PENDING_UNCHANGED_REPEATS = 6`: after six displays an unchanged item is
no longer due and stays in the digest list until a commit or record closes or
waives it. At most `MAX_PENDING_DISPLAY_ITEMS` (5) items are shown at once;
the rest go to the digest list.

## Measurement ledger (S13)

`rule_stats` reports, per rule and per project: `shown` (sum of `shown_count`),
`acknowledged`, `waived` (overridden) and `later_disproven`, derived from the
findings and the append-only lifecycle events. Counts are scoped to one project
and accept an optional `rule_id` filter. No learned suppression exists before
these rates do.

## Declared bounds

| Constant                          | Value | Meaning                                       |
| --------------------------------- | ----- | --------------------------------------------- |
| `MAX_EVIDENCE_REFS`               | 8     | evidence references per finding (at least 1)  |
| `MAX_KEY_LENGTH`                  | 210   | stable key length (`rule_id#location`)        |
| `MAX_RULE_ID_LENGTH`              | 48    | rule id length                                |
| `MAX_LOCATION_LENGTH`             | 240   | location length                               |
| `MAX_SPEC_IDS`                    | 16    | specification ids per finding                 |
| `MAX_FINDINGS_PER_PROJECT`        | 200   | findings per project, oldest-expired eviction |
| `MAX_PAGE_SIZE`                   | 50    | maximum page size of the findings list        |
| `DEFAULT_PAGE_SIZE`               | 20    | default findings page size                    |
| `MAX_WARNINGS_PER_SESSION`        | 5     | per-session warning budget                    |
| `ESCALATION_REPEAT_THRESHOLD`     | 6     | repeats before one escalation finding         |
| `MAX_PENDING_UNCHANGED_REPEATS`   | 6     | display repeats of an unchanged pending item  |
| `MAX_PENDING_DISPLAY_ITEMS`       | 5     | pending items shown at once before the digest |
| `MAX_PROCESS_AUDIT_REQUEST_BYTES` | 8192  | mutation request body bound                   |

Every bound has a failing-when-exceeded test. Exceeding a bound raises
`ProcessAuditLimitError` (a typed validation error); invalid input raises
`ProcessAuditValidationError`.

## HTTP API

All routes live under `/v1/audit/process` and use the existing access model:
`Authorization: Bearer <token>` when `MNEMORA_API_TOKEN` is configured, and a
server-authoritative `tenant_id` (a different value returns `403`
`{"detail": "tenant not allowed"}`). SQLite busy returns `503` with
`Retry-After: 1`; unexpected failures return the generic `500` body.

Routes that waive or disprove a finding or waive a pending item require the
human credential (`X-Mnemora-Human`) with the same dependency the proposal
approval routes use; the transition route carries it because it applies waive
and disprove transitions.

| Method | Path                                         | Purpose                         |
| ------ | -------------------------------------------- | ------------------------------- |
| `GET`  | `/v1/audit/process/findings`                 | list findings with filters      |
| `POST` | `/v1/audit/process/findings`                 | record a finding (idempotent)   |
| `POST` | `/v1/audit/process/findings/{id}/transition` | apply one lifecycle transition  |
| `GET`  | `/v1/audit/process/pending`                  | list pending items due          |
| `POST` | `/v1/audit/process/pending`                  | add a pending item (idempotent) |
| `POST` | `/v1/audit/process/pending/{id}/close`       | close a pending item            |
| `POST` | `/v1/audit/process/pending/{id}/waive`       | waive a pending item (person)   |
| `GET`  | `/v1/audit/process/stats`                    | per-rule measurement counts     |

`GET /v1/audit/process/findings` accepts `project_id` (required), `status`,
`rule_id`, `severity`, `finding_class`, `finding_id` and `limit` (1 to 50,
default 20). `GET /v1/audit/process/stats` accepts `project_id` (required) and
an optional `rule_id`.

Example record request:

```json
{
  "project_id": "proj-example",
  "rule_id": "coverage.missing_status",
  "location": "odd/tasks/process-auditor.md",
  "severity": "major",
  "confidence": "high",
  "finding_class": "coverage",
  "specification_ids": ["S3", "S19"],
  "evidence_refs": [{ "kind": "task", "ref": "odd/tasks/process-auditor.md" }]
}
```

Response: the finding with `created`, `duplicate`, `reverted` and an optional
`escalation` finding. Error mapping: `404` missing finding or pending item,
`409` illegal transition or already-settled item, `422` invalid input or bound
exceeded, `413` oversized mutation body on the fixed-path routes.

## CLI

`mnemora audit` talks to a running backend over HTTP with the same conventions
as the other command groups (`--project`, `MNEMORA_PROJECT_ID`, `--json`,
`--url` or `MNEMORA_URL`, loopback by default):

| Command                                          | Purpose                               |
| ------------------------------------------------ | ------------------------------------- |
| `mnemora audit list`                             | list findings with filters            |
| `mnemora audit show <finding_id>`                | show one finding                      |
| `mnemora audit ack <finding_id>`                 | acknowledge a finding                 |
| `mnemora audit waive <finding_id> --reason TEXT` | waive a finding as a person           |
| `mnemora audit close <pending_id> --ref REF`     | close a pending item                  |
| `mnemora audit pending`                          | list pending items due and the digest |
| `mnemora audit stats`                            | per-rule measurement counts           |

`ack`, `waive` and `close` use the configured human credential
(`MNEMORA_HUMAN_TOKEN` or `human-token` in the local data directory) when one
exists. Exit codes follow the other commands: `0` success, `1` configuration or
HTTP error, `2` connection failure.

## Contracts

The request and response models are exported to `contracts/openapi.json` and
`contracts/schemas/process-audit-*.json`; `apps/web/src/contracts/api.d.ts` is
regenerated from the OpenAPI document.
