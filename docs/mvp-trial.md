# One-week trial on a real project

This checklist walks through trying the current build for one week on a real
project: install, start the backend, register and index the project, enable the
session index, connect the Pi adapter, create and approve a first memory and a
reuse rule, run `reflect`, record what you measure, and delete the data again
when the trial ends. Every command is checked against `--help` output and the
reference docs; the memory side is in
[`memory-lifecycle.md`](memory-lifecycle.md), the code side in
[`code-intelligence.md`](code-intelligence.md) and the adapter in
[`pi-adapter.md`](pi-adapter.md).

Keep a scratch project id for the trial (for example `trial`) so everything you
create can be deleted at the end.

## 1. Install

Prerequisites: `uv` with Python 3.12 and Pi (`pi`) on `PATH`.

```bash
uv tool install "git+https://github.com/J0mendo-d3v/Mnemora#subdirectory=backend"
mnemora setup pi
mnemora doctor
```

`mnemora setup pi` registers the Pi adapter and, when `MNEMORA_API_TOKEN` and
`MNEMORA_HUMAN_TOKEN` are unset, creates the `0600` files
`~/.local/share/mnemora/api-token` and `~/.local/share/mnemora/human-token`
without printing them. `mnemora doctor` prints the version and runs read-only
checks (Pi on `PATH`, adapter registration, the port, a writable data
directory). Export the tokens for the CLI and the console without printing them:

```bash
export MNEMORA_URL="http://127.0.0.1:8000"
export MNEMORA_API_TOKEN="$(cat ~/.local/share/mnemora/api-token)"
export MNEMORA_HUMAN_TOKEN="$(cat ~/.local/share/mnemora/human-token)"
```

The CLI and the web console read the human credential for human-only actions
(proposal apply and reject, memory promote, delete and delete by origin); the Pi
adapter never reads or sends it.

## 2. Start the backend

Start it manually so you control when it runs and whether the session index is
on:

```bash
MNEMORA_SESSION_INDEX=1 mnemora serve --host 127.0.0.1 --port 8000
```

`mnemora serve` binds loopback by default; leave the process running for the
week (or start it per session). With `MNEMORA_SESSION_INDEX=1` the session index
route is enabled and the Pi adapter injects it at session start; without the
variable `GET /v1/memory/session-index` answers `404 session index disabled`.
When you start the backend yourself, set `MNEMORA_AUTOSTART=0` in the Pi
environment so the adapter does not spawn a second backend.

## 3. Register and index the project

Use an absolute path to the project root you want to try:

```bash
mnemora code register /abs/path/to/project --project trial --language python
mnemora code index --project trial
mnemora code status --project trial
```

`--language` is repeatable (`python`, `typescript`, `tsx`, `javascript`, `jsx`)
and defaults to all discovered languages. `status` shows freshness
(`SYNCED`/`PENDING`/`DEGRADED`), counts and the last run. Repeat
`mnemora code sync --project trial` after you edit code during the week so the
index, the anchors and the reuse rules are compared with current files. With
the Pi adapter connected (next step), the first session inside a Git repository
asks once, showing the root path, before registering it, and then keeps the
index fresh in the background after your edits (default 20 s of quiet, at most
one sync per 60 s). Authorizing a root is always a person's decision;
`MNEMORA_AUTO_INDEX=0` turns the automatic part off.

## 4. Connect the Pi adapter

Inside Pi, check the connection first:

```text
/mnemora:status
```

It reports mode, backend reachability, queue counters and `token: set|unset`.
Then work normally for a few sessions with `MNEMORA_SESSION_INDEX=1` set: the
adapter injects the approved-only session index at session start as project
data (never as instructions), once per session and again after a compaction when
its rendered text changed, and it is off when the route answers `404`. With
`MNEMORA_FIRST_TURN=1` in the Pi environment, the adapter also injects one
bounded first-turn line with the pending-proposal and changed-anchored-memory
counts, only when their sum is not zero; it is off by default and the
read-only route `GET /v1/memory/first-turn` needs no backend flag.

Mnemora also shows what it does on screen without spending tokens: one compact
line per Mnemora tool call and result, one line for the injected session index
and one for the code index freshness state
(`índice inyectado · N memorias · ~T tokens (estimado)`), and a notification
when a candidate is saved (`guardado · <kind> · «<fragment of at most 60
characters>» · candidata`). These lines are display-only and never enter the
model context. `MNEMORA_ACTIVITY=quiet` keeps errors and decisions only,
`MNEMORA_ACTIVITY=verbose` adds detail, `MNEMORA_ACTIVITY=off` turns the layer
off, and `MNEMORA_ACTIVITY_FRAGMENT=0` shows only the id and the kind in the
save notification.

The agent can propose a memory with the `mnemora_memory submit_observation`
tool; the result reports the new candidate id. It has no apply, reject, delete
or undo action.

## 5. Create and approve a first memory

A memory is created either by the agent tool above or over HTTP with the
required observation fields:

```bash
curl -X POST "$MNEMORA_URL/v1/memory/ingest" \
  -H "Authorization: Bearer $MNEMORA_API_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "project_id": "trial",
    "memory_type": "PROJECT_MEMORY",
    "content": "Reuse the shared loader for all imports",
    "kind": "convention",
    "actor": "trial-user",
    "session_id": "trial-session-1",
    "harness": "manual",
    "timestamp": "2026-12-25T10:00:00Z",
    "event_type": "LEARNING_CANDIDATE",
    "idempotency_key": "trial-1",
    "evidence_refs": ["docs/notes.md"]
  }'
```

Ingest returns `201` with `memory_id` and `state: "CANDIDATE"` for a new memory,
or `200` with `duplicate: true` for duplicate content or a replayed
`idempotency_key`. A candidate is not visible as approved memory until a person
decides; review and decide:

```bash
mnemora memory list --project trial --state CANDIDATE
mnemora memory promote <memory-id> --project trial --reason "reviewed in the trial"
mnemora memory search "loader" --project trial
```

`mnemora memory promote` is human-only and sends the human credential from
`MNEMORA_HUMAN_TOKEN` or `<data dir>/human-token`. Proposals work the same way:

```bash
mnemora proposals list --project trial --status PENDING
mnemora proposals show <proposal-id>
mnemora proposals apply <proposal-id>
mnemora proposals reject <proposal-id> --reason "not enough evidence"
```

With a human credential configured, the Pi commands `/mnemora:apply` and
`/mnemora:reject` return `403` because the adapter never sends it; use the CLI or
the web console for those decisions.

## 6. Create and approve a first reuse rule

A reuse rule names the helper or loader another part of the project should reuse.
It is created only as a proposal, anchored to an indexed entry file and an
optional symbol:

```bash
mnemora proposals reuse-rule src/loader.py \
  --project trial \
  --domain imports \
  --symbol load_module \
  --guidance "Use this for every module import instead of ad-hoc file reads"
mnemora proposals list --project trial --status PENDING
mnemora proposals apply <proposal-id>
mnemora memory promote <memory-id> --project trial --reason "reuse rule approved"
```

The command drafts a Tier 3 `create` proposal; it never writes a memory or
applies anything, and Tier 2 auto-apply never touches it. The response carries
the proposal id, the summary `Reuse rule for <domain>: <symbol> in <entry_path>`
and the convention text. `422 entry file is not indexed in this project` means
the path is not indexed yet (run `mnemora code index`); `422 symbol not found in
the indexed entry file` means the symbol does not exist in that file. Applying
creates the `CANDIDATE` memory and its anchor in one transaction; promoting makes
it `ACTIVE`, after which the code guide and context builds show it.

Watch it during the week: when the anchored file changes, the rule keeps
`ACTIVE` and is marked `revisar: el código cambió`; when its symbol disappears
from the index, it carries `symbol_missing`. Neither marker deactivates it.

## 7. Check the compact code guide

There is no CLI command for the guide; call it over HTTP:

```bash
curl -X POST "$MNEMORA_URL/v1/projects/trial/code/guide" \
  -H "Authorization: Bearer $MNEMORA_API_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"intent": "where is a user built", "max_bytes": 1200}'
```

The `text` field fits `max_bytes`; `shown`/`total` and `partial_reason`
(`null`, `item_limit` or `budget_exhausted`) tell you when the answer is
partial. Each item carries its `read_hint` (`<path>:<start>-<end>`), an
`evidence_token` and, when present, verified `tests`, `callers`, `reuse_rules`,
weak `co_changed` and weak `duplicate_helpers`. A token can be revalidated before
a child agent reads the location:

```bash
curl -X POST "$MNEMORA_URL/v1/projects/trial/code/evidence/validate" \
  -H "Authorization: Bearer $MNEMORA_API_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"token": "<token>"}'
```

`valid: true` returns the coordinates and `current_sha256`; a rejection carries
`valid: false` and a reason (`malformed`, `unknown_project`, `path_outside_root`,
`stale_hash` or `range_out_of_bounds`). A rejected token is reported, never
silently used.

## 8. Run reflect

```bash
mnemora reflect --project trial
mnemora proposals list --project trial --status PENDING
```

`reflect` drafts confidence, conflict and unused-memory review proposals only:
origin `reflect`, Tier 3, never applied automatically. Review them like any other
proposal.

## What to measure

Record one line per day in the table below and summarize the week at the end.

| Metric                   | How to obtain it                                                                                                                                                      | Mon | Tue | Wed | Thu | Fri | Sat | Sun |
| ------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --- | --- | --- | --- | --- | --- | --- |
| Proposals created        | `mnemora proposals list --project trial` count                                                                                                                        |     |     |     |     |     |     |     |
| Proposals accepted       | proposals you applied that week                                                                                                                                       |     |     |     |     |     |     |     |
| Proposals rejected       | proposals you rejected that week (`--reason` recorded)                                                                                                                |     |     |     |     |     |     |     |
| Repeated work avoided    | times you reused a documented helper, loader or convention instead of writing it again                                                                                |     |     |     |     |     |     |     |
| Stale markers seen       | memories showing `revisar: el código cambió` in context; rules showing `symbol_missing` in the guide                                                                  |     |     |     |     |     |     |     |
| Guide usefulness         | guide answers you used divided by guide answers you requested; note `partial_reason` when partial                                                                     |     |     |     |     |     |     |     |
| Session index available  | `curl "$MNEMORA_URL/v1/memory/session-index?project_id=trial" -H "Authorization: Bearer $MNEMORA_API_TOKEN"` answers the index instead of `404`                       |     |     |     |     |     |     |     |
| First-turn counts read   | `curl "$MNEMORA_URL/v1/memory/first-turn?project_id=trial" -H "Authorization: Bearer $MNEMORA_API_TOKEN"` returns `pending_proposals` and `changed_anchored_memories` |     |     |     |     |     |     |     |
| Memory feedback recorded | `useful`, `dead_end` and `corrected` outcomes you posted or an agent posted                                                                                           |     |     |     |     |     |     |     |

Guide usefulness is a judgement for the week: count the answers whose primary
result you actually opened at the `read_hint`, and note whether a partial answer
(`item_limit` or `budget_exhausted`) was still enough. Stale markers are the
signal that the code moved under an approved memory; list them and decide
whether to update or deprecate the memory.

## Roll back or delete the data

Everything the trial created belongs to the trial project id. Delete by origin
removes everything one session contributed:

```bash
mnemora memory delete-origin trial-session-1 --project trial --reason "trial cleanup"
```

It keeps memories another session also supports, deletes memories whose only
origin is that session with the same physical purge as a single delete, scrubs
removed text from proposals and stored verdicts, and writes one audit row. It
asks you to type the session id unless `--yes` is passed, and requires the human
credential.

Delete one memory with consent (record the approval and delete in one command):

```bash
mnemora memory delete <memory-id> --project trial --reason "trial cleanup"
```

It asks you to type the memory id unless `--yes` is passed, and requires the
human credential. The delete is logical plus physical in one transaction:
content, all versions, sources, evidence, embedding vectors, unshared cache
entries, anchors, feedback and FTS rows are purged; the `DELETED` tombstone,
approval, audit and lineage metadata remain. Re-ingesting the same content after
a delete creates a new memory with new lineage. The full purge list and the
retained metadata are in [`retention.md`](retention.md).

To stop using the trial:

- Stop the backend process you started; nothing else runs in the background.
- To remove the whole data directory (database, token files and evaluation
  output), remove `~/.local/share/mnemora` after the backend is stopped; keep the
  token files if you plan to continue using the installation.
- Backups and WAL: Mnemora does not create backups itself. Any copy you took
  during the trial still holds deleted content until you destroy it (the default
  retention policy is 30 days); after a delete, running
  `PRAGMA wal_checkpoint(TRUNCATE)` and `VACUUM` on the SQLite file removes the
  old page images from `-wal` and free pages. See [`retention.md`](retention.md).
- Uninstall the tools when the trial is over:

```bash
pi remove git:github.com/J0mendo-d3v/Mnemora
uv tool uninstall mnemora-backend
```
