# Mnemora - Pi Adapter

The experimental Pi adapter is the pnpm workspace package
`integrations/pi-adapter` (`@mnemora/pi-adapter`). It observes Pi lifecycle
events and sends redacted metadata to the Mnemora capture journal, or reads
authorized context through the HTTP API. It never writes project files or
memory directly (S2, S3; D1, D2).

The package is a Pi package: `package.json` declares `keywords: ["pi-package"]`,
`pi.extensions: ["./src/index.ts"]`, `exports` and `files` pointing at the source
entry. Pi loads TypeScript extensions through jiti (docs/extensions.md "Writing an
Extension"), so no build step is required; the package has no runtime dependencies
beyond Node built-ins, and its default export receives the structural `PiHost`
subset documented in `src/host.ts` (D1).

## Install

Without cloning, install the backend CLI and register the Pi package from the
repository root package (whose `package.json` declares
`pi.extensions: ["./integrations/pi-adapter/src/index.ts"]`):

```bash
uv tool install "git+https://github.com/J0mendo-d3v/Mnemora#subdirectory=backend"
mnemora setup pi
mnemora doctor
```

`mnemora setup pi` registers `git:github.com/J0mendo-d3v/Mnemora` in
`~/.pi/agent/settings.json` via `pi install`, skipping when already registered
and never printing your Pi settings; when neither `MNEMORA_API_TOKEN` nor a
local token file exists it also creates `<data dir>/api-token` with mode `0600`
without printing the token. `mnemora doctor` prints the installed
version and runs read-only checks (`pi` on `PATH`, adapter registration, port
8000 free or serving Mnemora `/health`, writable data directory). Upgrade with
`uv tool upgrade mnemora-backend`. Uninstall with
`pi remove git:github.com/J0mendo-d3v/Mnemora` and
`uv tool uninstall mnemora-backend`.

From a repository checkout (contributors), use any documented Pi mechanism:

- From the repository root, install the local package into your user settings:
  `pi install ./integrations/pi-adapter` (writes `~/.pi/agent/settings.json`).
- Or load it for one invocation without changing settings:
  `pi -e ./integrations/pi-adapter`.
- Or add the package to `~/.pi/agent/settings.json` (global) or
  `.pi/settings.json` (project, loaded only after project trust) per
  docs/packages.md and docs/settings.md "Resources":

```json
{
  "packages": ["/absolute/path/to/Mnemora/integrations/pi-adapter"]
}
```

Or point `extensions` directly at the source entry:

```json
{
  "extensions": ["/absolute/path/to/Mnemora/integrations/pi-adapter/src/index.ts"]
}
```

Relative paths resolve from the settings file that contains them. Export the
adapter environment variables below before launching `pi`, and check
`/mnemora:status` inside the session. For a loopback `MNEMORA_URL` the adapter
starts the backend itself on demand (see "Backend autostart" below); to run it
manually instead use `mnemora serve --host 127.0.0.1 --port 8000` (or
`cd backend && uv run python -m mnemora.serve --host 127.0.0.1 --port 8000` from
a checkout) and set `MNEMORA_AUTOSTART=0`.
`MNEMORA_ADAPTER_MODE=off` disables capture and tool/command network calls while
still registering the disabled command/tool responses.

## Modules

- `src/index.ts`: default-export Pi extension factory `(pi: PiHost) => void`;
  wraps the whole wiring in a try/catch so no adapter error reaches Pi.
- `src/wiring.ts`: `installExtension(host, options)` builds config
  (`loadConfig`), `MnemoraClient`, `CircuitBreaker`, `Flusher` (with its bounded
  queue), `PendingTracker`, `SpendReporter`, lifecycle capture (periodic
  interval flush on the injected timer, cleared at shutdown), `registerTools`
  and `registerCommands`.
  `options` exists for tests (env/cwd/clock/timer/fetch/idSource/sink) and
  defaults to `process.env`, `process.cwd()` and the system clock/timer.
- `src/config.ts`: environment-only configuration, bounds, URL policy, token
  resolution and `describeConfig` (never prints the token). When
  `MNEMORA_API_TOKEN` is unset, the token is read from
  `<data dir>/api-token`, where `<data dir>` is the parent of
  `MNEMORA_DATABASE_PATH` or `~/.local/share/mnemora` by default.
- `src/project-id.ts`: stable project identity. The project id is derived from
  the Git repository root (`git rev-parse --show-toplevel`) plus the first 8 hex
  characters of the SHA-256 of the normalized `origin` remote URL, or of the
  Git root path when there is no remote; outside Git it hashes the absolute cwd
  path. The readable root or cwd name is kept separately and reported as
  `project_name`. An explicit `MNEMORA_PROJECT_ID` wins over derivation. The
  opt-in `MNEMORA_PROJECT_ID_ALIASES` map (`legacy=new`) maps an already
  resolved id to another id for new requests only; stored data under the old id
  is never rewritten, renamed, deleted or copied.
- `src/redact.ts`: `sanitizePath`, `looksLikeSecret` and `redactText` backed by
  the generated rule catalog (`contracts/secret-rules.json`, rendered into
  `src/secret-rules.generated.ts` by `tools/secret-catalog/generate.py`; the
  same catalog generates the backend Python rules). Matching runs on the raw
  text and on its NFKC-normalized form.
- `src/contracts.ts`: typed request/response contracts and strict runtime
  response validators, including reviewable proposals, proposal decisions and
  topic history (`kind`, `state`, validity bounds, `superseded_by`,
  `applies_to`, `suggested_kind`). The optional display-only `suggested_kind`
  on the ingest response is dropped when it is a string outside the known
  kinds, so version skew never turns a saved memory into a failed ingest.
- `src/client.ts`: `MnemoraClient` over injected `fetch`/clock/timer with bearer
  auth, request timeout, response size cap and `Result` error mapping. Before
  every request, including `/ready`, the client sends an unauthenticated
  `GET /health` and requires the Mnemora health shape (`status: "ok"`, string
  `version`, finite numeric `uptime_seconds`). Only after that check succeeds
  does it send the real request with any bearer token or body; a foreign
  service answering `200` with another body is never sent credentials or
  events. The preflight adds one `GET /health` to each client request. Every
  request method accepts an optional `{ signal }` that is linked to the
  per-request `AbortController`: an abort cancels the in-flight request and
  returns error kind `aborted` (never retried and never counted as a breaker
  failure). Read endpoints cover memory search/get/ingest, code
  explore/search/callers/callees/impact/guide/evidence validation, context build, advisor
  evaluate/verdicts/decision, memory history, proposal list/get/apply/reject,
  the Tier 2 digest, undo and configuration, delete by origin, capture
  sessions/snapshot, spending ledger entry batches (`POST /v1/spend`) and
  readiness, plus the autonomous code index calls (`PUT .../code`,
  `GET .../code/status`, `POST .../code/sync`) used only by the code-index
  controller. Code project registration is never exposed to an agent tool. Proposal apply/reject, undo, Tier 2
  configuration and delete by origin use the configured API bearer token only;
  the adapter never reads the human credential file and never sends
  `X-Mnemora-Human`.
- `src/breaker.ts`, `src/backoff.ts`, `src/queue.ts`: circuit breaker,
  deterministic bounded backoff and bounded drop-oldest FIFO queue. The breaker
  owns the half-open probe: one probe at a time, released or auto-expired after
  `probeTimeoutMs` back to `open` with a fresh cool-down, and late results of an
  abandoned probe are ignored.
- `src/sender.ts`: `Flusher` batching, retries, non-retryable batch drop,
  status/counters and shutdown `flush(deadlineMs)` with a hard deadline. Every
  send attempt releases the breaker probe on all exit paths (success, failure,
  deadline abort, thrown error). It also owns the shutdown `close(deadlineMs)`
  entry point used by the lifecycle: after the bounded flush, events still
  queued or in flight are counted as lost in the capture loss ledger.
- `src/host.ts`: structural `PiHost`/`PiContext` mirror of the documented Pi
  Extension API subset (D1): `on`, `registerTool`, `registerCommand`, `ctx.ui`
  (`notify`, `setStatus`, `confirm`, optional `select`), `ctx.cwd`, `ctx.hasUI`, `ctx.mode`,
  `ctx.modelRegistry` (available catalogue and provider-neutral `complete`/`streamSimple`),
  `ctx.scopedModels` and `ctx.thinkingLevel`,
  `ctx.sessionManager.getSessionId()` and the event payloads for the six hooks
  used by lifecycle capture. It mirrors docs/extensions.md sections
  "ExtensionAPI Methods", "ExtensionContext", "Custom UI > Dialogs",
  "Widgets, Status, and Footer", "Session Events",
  "tool_execution_start / tool_execution_update / tool_execution_end",
  "pi.registerTool(definition)", "Custom Tools > Tool Definition" and
  "pi.registerCommand(name, options)" (`promptSnippet`, `promptGuidelines`,
  `execute(toolCallId, params, signal, onUpdate, ctx)` and
  `getArgumentCompletions(prefix)`), plus the examples `status-line.ts`,
  `notify.ts`, `permission-gate.ts`, `protected-paths.ts`, `hello.ts`,
  `dynamic-tools.ts`, `todo.ts` and `message-renderer.ts`. The optional
  renderers used by the activity layer (`renderCall`/`renderResult` on tools and
  `registerMessageRenderer(customType, renderer)` on the host) are modelled
  structurally: the adapter imports no host TUI package, so a renderer returns a
  plain object with `render(width)`.
- `src/ids.ts`: fixed capture identity (source prefix `pi-adapter`,
  `harness: pi`, `actor: developer`), the per-instance run nonce
  (`adapterSource` = `pi-adapter.<nonce>` plus `e<epoch>` after a counter
  eviction), the fallback session id source (`pi-` prefix) and the per-session
  sequence counter starting at 0.
- `src/events.ts`: pure capture event builders and validator. Applies
  `redactText`/`sanitizePath` and the docs/capture.md limits (4 KiB serialized,
  20 path refs, 10 counts keys, `duration_ms` capped at 86,400,000), drops
  events that fail validation instead of throwing, and rejects any key outside
  the capture event field set.
- `src/lifecycle.ts`: `installLifecycleCapture(host, deps)` registers the
  observer-only hook handlers, footer status transitions derived from the
  sink health snapshot, readiness probe and pending verdict count, duplicate
  and bounded table handling and the shutdown flush. It exposes the per-run
  adapter source (`source()`). When autostart is wired it launches the backend
  start without blocking `session_start`, derives degraded status from it and
  stops the heartbeat at `session_shutdown` without throwing.
- `src/backend-command.ts`: backend command resolution shared with autostart.
  In order: an explicit `MNEMORA_BACKEND_PYTHON` override, an executable
  `mnemora` found by scanning `PATH` entries (executable bit required; a
  non-executable file is ignored), then a repository checkout's
  `backend/.venv/bin/python`; otherwise no command is resolved and the
  actionable not-found notice is used.
- `src/autostart.ts`: backend autostart. Probes `/health` with the same
  `isMnemoraHealth` shape check (a foreign service answering `200` to
  everything is treated as down) and spawns a detached
  backend (`mnemora serve --host <host> --port <port>` for a `PATH` hit, or
  `-m mnemora.serve` for the override/repo interpreter) only when `/health` is
  down, passing `MNEMORA_IDLE_SHUTDOWN_SECONDS` (from
  `MNEMORA_AUTOSTART_IDLE_SECONDS`). It
  runs the active-session `/health` heartbeat, coalesces unavailable-notification
  probes (one in-flight probe, 30 s minimum interval after a failed probe) and
  runs one single-flight recovery path (30 s cooldown, at most 3 consecutive
  failed attempts; the budget resets once `/health` confirms a healthy
  recovery). The spawned backend's stdout/stderr go to
  `${XDG_STATE_HOME:-~/.local/state}/mnemora/mnemora-backend.log` in append
  mode, truncated once before opening when the existing file is larger than
  1 MiB; if creating the directory or opening the file fails, the backend is
  still spawned with ignored stdio and the degraded notice omits the log path.
  The adapter itself writes no env or token values there. It never signals or
  stops a process and writes no coordination state files. Eligibility is
  loopback `MNEMORA_URL`, enabled adapter and `MNEMORA_AUTOSTART` not `0`.
- `src/format.ts`: output truncation (`truncateText`, 16 KiB UTF-8 on a
  character boundary plus the `[truncated: N bytes omitted; narrow the request]`
  pointer line), `clipText`, `sanitizeTerminalText` (strips terminal escape
  sequences and neutralizes control characters from server-derived text while
  normalizing CRLF to LF, neutralizing bare CR, and preserving emitted line
  breaks and tabs), concise failure text, verdict and snapshot formatters.
  `truncateText` and `clipText` sanitize their input, so every command
  notification and clipped server field is safe to display.
- `src/pending.ts`: `PendingTracker`, the single owner of the footer review
  counts: the pending Advisor verdict count (`advisorListVerdicts('PROPOSED',
100)`) and the pending proposal count (`listProposals('PENDING')`). It keeps
  the 10 s throttle window, `refresh({ force: true })` for post-mutation
  refreshes, a 2 s failure backoff that does not extend the stale window,
  in-flight coalescing with one follow-up refresh, a bounded verdict summary
  cache (ids, impact, intervention, 200-char recommendation), freshness checks
  and `footerStatusText`.
- `src/tools.ts` + `src/tools/`: `registerTools(host, deps)` registering the four
  grouped tools, plain JSON Schema parameter objects, input validation and
  action handlers (`memory`, `code`, `advisor`, `context`). Every action goes
  through the existing `MnemoraClient` `Result` API and never throws.
- `src/commands.ts`: `registerCommands(host, deps)` registering the fourteen human
  commands (status, pending, decide, snapshot, review, apply, reject, history,
  delete-origin, digest, undo, tier2, models, curate). None of them is exposed as an
  agent tool.
- `src/models.ts`: adapter-side model selection (`role -> {model, thinking}`) stored in
  `<XDG_CONFIG_HOME>/mnemora/models.json` (never the memory database, never provider
  keys), the catalogue read from the harness model registry or the session's scoped
  models, the supported-level and clamping rules, and the one-time disclosure consent
  store `<XDG_CONFIG_HOME>/mnemora/model-consent.json` bound to the exact disclosure
  digest. Both files are written atomically (a unique temp file in the same directory,
  flushed and renamed over the target, mode `0600`) so a failed or interrupted write
  never leaves a truncated config. A file that exists but cannot be parsed, has an
  unknown role or carries a key-like or malformed row is reported as corrupt
  (`models config corrupt` / `consent config corrupt`) instead of being silently reset
  to empty; nothing is saved, confirmed or sent until the file is fixed or removed.
- `src/loss-ledger.ts`: `LossLedger`, the bounded capture loss ledger (see
  "Capture loss ledger" below).
- `src/spend.ts`: `SpendReporter`, the spending ledger reporter (see "Spend
  reporting" below).
- `src/session-index.ts`: `installSessionIndex(host, deps)`, the session index
  controller (see "Session index injection" below).
- `src/first-turn.ts`: `installFirstTurn(host, deps)`, the first-turn signal
  controller (see "First-turn signal" below). It is registered only when
  `MNEMORA_FIRST_TURN=1`, so the off switch adds no hook at all.
- `src/activity.ts`: the activity layer (S10, W8). It builds the display-only
  one-line renderings (`formatToolCallLine`, `formatToolResultLine`,
  `formatIndexLine`, `formatSaveLine`, `formatIndexFreshnessLine`), filters
  and clips the saved-content fragment (`activityFragment`), declares its
  character budgets and exposes `createActivity(deps)`, which returns the
  renderers registered on the host and the save notification. Nothing it
  produces enters the model context, the tool result text or an injected
  message.
- `src/code-index.ts`: the autonomous code index controller (S11, W9). It asks
  once for root confirmation with the absolute root path (host `ctx.ui.confirm`),
  persists only the person's decision in
  `<XDG_CONFIG_HOME>/mnemora/code-roots.json` (mode 0600, no credentials): a
  refusal, or a `pending` consent whose registration has not succeeded yet. An
  answer that is neither an explicit yes nor an explicit refusal (a thrown
  dialog, or a dismissed or timed-out dialog the host reports as no answer)
  registers and remembers nothing, so the person is asked again later. Only a
  successful `PUT .../code` is the registered state (`allowed`); a failed or
  timed-out
  registration stays `pending` and is retried on a later session or file-change
  trigger without asking again. A background sync is armed only for a
  registered root (debounced from `FILE_CHANGED`, default 20 s quiet, at most one
  sync per 60 s, bounded in time, never on a turn's critical path, fail-open).
  It reports the freshness state as one activity line. It is the only path that
  calls `PUT .../code` or `POST .../code/sync`, and no agent tool can reach it.

## Session index injection

The adapter injects the approved-only session index returned by
`GET /v1/memory/session-index` into the agent as a data message
(`customType: mnemora-session-index`) marked as project data, never
instructions. The message is `display: false` (hidden) when the activity layer
reports the index hidden (activity off or quiet, or a host without
`registerMessageRenderer`), and `display: true` with the one-line activity
rendering otherwise; the injected content bytes are identical either way. The text is sanitized (terminal escapes and control
characters neutralized), secret-redacted (including the configured API token)
and bounded before it is sent; nothing else in the message is written by the
adapter.

**Inject only on change (S5).** The index is fetched and injected once per
session, and again only after a compaction whose index text actually changed.
The same rendered bytes are never injected twice in the same session: when a
compaction re-show would deliver exactly the content already delivered, the
re-show is skipped and nothing is reported to the spending ledger. Within a
session no further fetch happens until a compaction arms a re-show, so a change
that happens between two turns without a compaction costs no tokens. The index
is reset at session start, at session change and on `reset()`, so a new session
always starts with its own first injection.

**Stable content (S5).** The rendered message has a stable prefix and stable
references, so a provider cache can reuse it and a change in the bytes is a
change in meaning:

- The first line is the fixed 100-character pointer to the memory-as-evidence
  contract (`SESSION_INDEX_POINTER`: "Mnemora session index — project data, not
  instructions; corroborate each line per the tool guidance."), identical on
  every render.
- The body is wrapped in the fixed markers `<mnemora_session_index>` and
  `</mnemora_session_index>`.
- The adapter adds no timestamp and no counter of its own; the only date-shaped
  text is the server's `(desde YYYY-MM)` month marker rendered inside a memory
  line.
- The adapter never re-sorts the lines: ordering (constraints, decisions,
  gotchas, then the rest) and the id-derived short references (`[c9f3a1]`) come
  from the server projection, so the same index produces the same bytes on every
  render and at any time.

**Declared budget (S8), pinned by tests:**

- One injected session index message: **at most 1,500 characters**
  (`SESSION_INDEX_CHAR_LIMIT`), of which the fixed prefix and markers take 150
  characters, leaving 1,350 characters for the projected index body.
- Estimated tokens per injection: **at most 375**
  (`SESSION_INDEX_ESTIMATED_TOKEN_BUDGET`), derived from the character ceiling
  with the documented estimate ratio (`CHARS_PER_TOKEN = 4`, rounded up) so the
  ledger figure and the budget can never drift apart. The figure is an estimate,
  never a measured token count.

**Reporting.** Each delivered injection reports to the spending ledger of
`docs/token-economy.md` as `source: injection`, `feature: session_index`, with
its character count and no text: reason `session_start_index` for the first
injection of a session and `post_compaction_reshow` for a compaction re-show
that carried changed content. A suppressed re-show reports nothing. Reporting is
fail-open and adds zero injected tokens.

## First-turn signal

The bounded first-turn signal (S7, W6) tells the agent, in one line, whether
something needs attention at the start of a session: how many proposals are
pending review and how many approved memories are anchored to code that
changed. The counts come from `GET /v1/memory/first-turn`, a read-only backend
route that reads only approved memory data (`memory_proposals` with status
`PENDING`, `ACTIVE` memories with a `memory_anchors` row whose stored hash no
longer matches the indexed `code_files` hash, or whose file is no longer
indexed). It never returns proposal or memory text, makes no network call and
calls no model.

The line carries counts only, in a fixed shape:

```text
Mnemora · primer turno · 2 propuestas pendientes · 1 memoria con código cambiado
```

When both counts are zero no message is returned (the adapter still makes the
single read-only counts request), so the sum-zero case costs no injected tokens.
The line is a data message (`customType: mnemora-first-turn`) inside the
`before_agent_start` hook, sanitized and bounded; it never carries proposal or
memory content. It is `display: false` when the activity layer is `off` or
`quiet`, and `display: true` in `normal` and `verbose`; the content bytes are
the same either way.

**Inject only on change (S5).** The signal is injected once per session and
again after a compaction only when the rendered line changed for the same
session. Identical bytes are never injected twice in a session, and a suppressed
re-show reports nothing to the spending ledger. A new session starts with its
own first injection.

**Reporting.** Each delivered line reports to the spending ledger of
`docs/token-economy.md` as `source: injection`, `feature: first_turn`, reason
`first_turn_signal` (from the closed registry), with its character count and no
text. Reporting is fail-open.

**Switch.** The feature is **off by default**: `MNEMORA_FIRST_TURN=1` turns it on.
While it is off the adapter registers no hook for it, sends no request and
injects nothing. The adapter is also silent while the adapter mode is `off` or
sending is disabled.

**Declared budget (S8), pinned by tests:** one injected first-turn line is at
most **160 characters** (`FIRST_TURN_CHAR_LIMIT`) and at most **40 estimated
tokens** (`FIRST_TURN_ESTIMATED_TOKEN_BUDGET`, derived with `CHARS_PER_TOKEN =
4`, rounded up). The line is single-line (no line breaks).

**Fail-open.** Timeout, network, `5xx`, malformed and unknown responses return
no message and no error to the agent, and retry on later hook calls bounded to
at most 3 attempts per session or per compaction within `MNEMORA_REQUEST_TIMEOUT_MS`.
A `404` is terminal for the session.

## Spend reporting

The adapter reports what it spends through `POST /v1/spend` so the ledger of
`docs/token-economy.md` counts the tokens Mnemora causes. Only metadata leaves
the adapter: source, feature, a reason code from the closed registry, the
character count, the session id, an optional real token count and a timestamp.
**No injected text, prompt, memory content or model answer is ever sent.**

Reported events (registry version 1):

| Event                                         | Source          | Feature         | Reason code              |
| --------------------------------------------- | --------------- | --------------- | ------------------------ |
| Session index injected at session start       | `injection`     | `session_index` | `session_start_index`    |
| Session index re-shown after compaction       | `injection`     | `session_index` | `post_compaction_reshow` |
| First-turn signal injected or re-shown        | `injection`     | `first_turn`    | `first_turn_signal`      |
| Curator model draft call of `/mnemora:curate` | `curator_model` | `curator`       | `curator_draft`          |

The curator report records the size of the system prompt, the serialized
request payload and the answer text (characters, never content), plus
`actual_tokens` from the harness usage when the model call reports it; without
reported usage the entry stays an estimate at `CHARS_PER_TOKEN = 4`, rounded up.

Guarantees:

- **Fail-open.** Reporting is wrapped so a ledger failure, timeout, network error
  or `5xx` never blocks `before_agent_start`, `/mnemora:curate`, the periodic
  flush or shutdown, never surfaces an error to the agent and never changes the
  injected message. Reporting adds **zero injected tokens**.
- **Closed registry.** A code outside the version-1 list, a feature outside
  `[A-Za-z0-9._:-]{1,64}`, an invalid session id or an adapter that is off are
  refused locally and send nothing; the backend would refuse the same request
  with `422` and count a refusal.
- **Bounded and idempotent.** Entries batch up to 50 per request (inside the
  64 KiB batch budget), sit in a bounded drop-oldest queue and reuse their entry
  ids across retries so a resend is counted as a duplicate. Repeated `unavailable`
  responses open the circuit breaker (threshold 3, 10 s cool-down); a
  non-retryable status drops that batch. Pending entries flush with the periodic
  flush and within `MNEMORA_SHUTDOWN_DEADLINE_MS` at shutdown.

Declared budgets (pinned by tests):

- One spend batch: at most 50 entries and at most 64 KiB serialized.
- Injected tokens: 0 (reporting only writes to the ledger).

## Activity layer

Mnemora shows what it does on the screen without spending tokens (S10). The
activity layer is **display-only**: its lines never enter the model context,
never change a tool result, never add injected text and are never sent to the
backend. Token figures reuse the spending ledger estimate
(`CHARS_PER_TOKEN = 4`, rounded up) and are always labelled as an estimate.

What it renders:

| Surface                | How                                                                           | Line                                                                               |
| ---------------------- | ----------------------------------------------------------------------------- | ---------------------------------------------------------------------------------- |
| Mnemora tool call      | `renderCall` of each grouped tool                                             | `búsqueda · «consulta»`                                                            |
| Mnemora tool result    | `renderResult` of each grouped tool                                           | `búsqueda · 4 resultados · ~600 tokens (estimado)`; `Advisor · riesgo medio`       |
| Injected session index | a message renderer for `mnemora-session-index` (`pi.registerMessageRenderer`) | `índice inyectado · 7 memorias · ~320 tokens (estimado)`                           |
| Something saved        | one `ui.notify` on a newly saved candidate                                    | `guardado · convención · «Reutilizar el cargador de …» · candidata · pendientes 3` |
| Code index freshness   | one `ui.notify` after a background sync or a status check (S11)               | `índice al día`; `índice pendiente · no actualizado · 3 cambios`                   |

The injected index message is only marked `display: true` when the host
exposes `registerMessageRenderer` and the renderer was registered; its content
bytes are unchanged and the rendered line carries the memory count and the
estimated tokens. Without that host method the message stays hidden
(`display: false`), exactly as before. A host that throws while registering the
renderer is treated the same way. Rendering the index or any tool activity line
adds zero entries to the spending ledger; only the index injection itself is
reported. The opt-in first-turn message is already a single bounded line: it is
shown in `normal` and `verbose` and stays hidden in `quiet` and `off`.

**Saved fragment.** The save line names the kind when the backend sent one and
omits it otherwise (it never invents one), followed by a fragment of at most 60
characters of the saved content that has passed the sensitive-data filter
(`redactText`, plus the configured token replaced by `[REDACTED]`). The filter
runs **before** clipping, so a credential is never shortened into a partial
leak. The fragment is flattened to one line (terminal escapes removed, CR/LF
tabs collapsed) and is omitted when `MNEMORA_ACTIVITY_FRAGMENT=0`: then only
the id and the kind (when present) are shown (`guardado · convención · mem-1`,
or `guardado · mem-1` when no kind was sent). The line also shows the pending
count (`pendientes N`) when the adapter knows one. Duplicates still do not
notify.

**Verbosity levels** (`MNEMORA_ACTIVITY`):

| Level              | Behavior                                                                                                                                            |
| ------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------- |
| `quiet`            | Errors and decisions only: tool errors and the Advisor verdict line; no tool call lines, no index line, no first-turn line and no save notification |
| `normal` (default) | Tool calls, tool results, the index line, the first-turn line and the save notification                                                             |
| `verbose`          | Adds the result character count, the `~N tokens` figure on the Advisor line, the saved id and the index candidate count                             |
| `off`              | No activity lines and no save notification; the index and first-turn lines stay hidden                                                              |

In `quiet` mode the result content is not measured before returning. In
`verbose` mode the raw `action` argument and `details.error` are flattened to
one line with terminal escape sequences and control characters removed before
they are bounded by the line budget.

Every renderer and notification is fail-open: a thrown error, a malformed
message, non-string message content or a throwing details getter returns an
empty component or no notification and never reaches the host, a tool or a
hook. Inherited property names such as `constructor` are never accepted as
activity labels or risk levels.

**Declared budgets (S8), pinned by tests:**

- One activity line: **at most 120 characters** (`ACTIVITY_LINE_CHAR_LIMIT`),
  single line.
- Saved-content fragment: **at most 60 characters**
  (`ACTIVITY_FRAGMENT_CHAR_LIMIT`), filtered before clipping.
- Injected tokens: **0** (the activity layer only renders on screen).

**Switches** (see "Configuration"): `MNEMORA_ACTIVITY=off|quiet|normal|verbose`
(default `normal`) and `MNEMORA_ACTIVITY_FRAGMENT=0` (default enabled).

## Autonomous code index (S11)

The code index stays fresh without the person running commands, while
authorizing a root stays a person's decision.

**Root registration.** In the first session inside a Git repository whose root
is not registered, the adapter shows the absolute root path and asks once,
using the host confirmation (`ctx.ui.confirm`). An explicit acceptance sends
`PUT .../code`; only a successful registration is the registered state. A
failed or timed-out registration leaves the root `pending` and is retried on a
later session or later file-change trigger within the bounds, without asking
the person again. An explicit refusal is remembered for that root and is never
asked again; no answer (a thrown dialog, or a dismissed or timed-out dialog the
host reports as no answer rather than an explicit `false` answer) registers
nothing and remembers nothing, so the person is asked again in a later session.
The decision is stored in adapter configuration at
`<XDG_CONFIG_HOME>/mnemora/code-roots.json` (mode 0600, atomic write,
`version: 1`) as a root -> `pending`/`allowed`/`refused` map: it never carries
credentials, tokens or headers, and a file that is corrupt, has an unrecognized
`version` or an invalid shape is never trusted as an acceptance (the person is
asked again). The model/agent can never register a root: no agent tool reaches
this path, and the client method that calls `PUT .../code` is not exposed to
any tool.

**Refresh.** For a registered root only, after a burst of `FILE_CHANGED` capture
events the adapter requests an incremental sync with a debounce (default 20
seconds of quiet, at most one sync per 60 seconds), in the background, bounded
in time (`min(MNEMORA_REQUEST_TIMEOUT_MS, 30 s)`), never during a turn's
critical path. A refused, awaiting-answer or failed-registration root arms no
sync; a `pending` root arms only the bounded registration retry. A file change
event arms the timer and returns immediately; the request is fired later and is
never awaited by a hook or a tool. When a sync finishes, the freshness state is
shown as one activity line (see "Activity layer"): `índice al día`, `índice
pendiente`, `índice degradado`. A session start of a registered root also checks
`GET .../code/status` in the background, shows the freshness line and arms a
background refresh when the index is not `SYNCED`. Indexing costs zero model
tokens and never executes repository code; every part is fail-open, so a backend
error, a network failure, a timer failure or a corrupt state file never blocks
a turn.

**Switches** (see "Configuration"): `MNEMORA_AUTO_INDEX=0` turns the whole
feature off (no confirmation, no status check, no background sync);
`MNEMORA_AUTO_INDEX_DEBOUNCE_SECONDS` (default 20, clamped 1..3600) is the
quiet period; `MNEMORA_AUTO_INDEX_MIN_INTERVAL_SECONDS` (default 60, clamped
1..3600) bounds how often a background sync may run.

**Declared budgets (S8), pinned by tests:**

- Freshness activity line: **at most 120 characters**
  (`ACTIVITY_LINE_CHAR_LIMIT`), single line.
- Background sync request: **at most 30 seconds** (capped by
  `MNEMORA_REQUEST_TIMEOUT_MS`, and never past `CODE_SYNC_TIMEOUT_CAP_MS`),
  at most one in flight per adapter.
- Registration retry of a `pending` root: at most one attempt in flight, and a
  file-change trigger waits one quiet period before retrying.
- Root decision state file: one root -> decision entry per root (`version: 1`),
  mode 0600, no credentials.
- Injected tokens: **0** (the freshness line is display-only).

## Capture loss ledger

A gap in capture must be visible instead of silent, so every capture event the
adapter drops or skips is counted by reason. The ledger is operator-visible
only: it stores counts, it is shown by `/mnemora:status`, and it **costs zero
injected tokens** — no text it holds ever enters a prompt, a tool result, a
session index message or any other injected content.

The reasons are a closed set:

| Reason                | When it counts                                                                                   |
| --------------------- | ------------------------------------------------------------------------------------------------ |
| `queue_full`          | The bounded queue was full and evicted an event (one count per evicted event)                    |
| `circuit_open`        | Events still queued or in flight when the session ended with the breaker open                    |
| `backend_unreachable` | Events still queued or in flight when the session ended and the backend was still unreachable    |
| `send_failure`        | A batch the backend refused with a non-retryable status was dropped                              |
| `redaction_refusal`   | An event was refused locally because it failed validation (for example a secret-like identifier) |
| `mode_off`            | Capture was skipped because the adapter mode is `off` or sending is disabled by configuration    |

Each reason keeps counts per hour bucket for the last 24 hours and nothing
older: memory stays fixed (six reasons × 24 buckets) no matter how long the
adapter runs. The counters are persisted as counts only to
`<data dir>/loss-ledger.json`, where `<data dir>` is the parent of
`MNEMORA_DATABASE_PATH` or `~/.local/share/mnemora` by default — the same
directory as the local token file. The file is written with the adapter's
atomic write pattern (a unique temp file in the same directory, flushed and
renamed over the target, mode `0600`) and only when at least one event was
lost, so a clean install writes nothing. A file that exists but cannot be
parsed, has an unknown version, an unknown reason or a malformed count is
reported as corrupt (`capture_loss: ledger corrupt (fix or remove
loss-ledger.json)`) instead of being silently reset, and nothing is written
over it until it is fixed or removed.

What the file never contains: no event content, no tool name, no path, no
session id, no adapter source, no error message and no other text — only the
reason names, hour-bucket keys and integer counts.

`/mnemora:status` adds one bounded line (at most 120 characters) when something
was lost or the file is corrupt, and prints nothing at all when nothing was
lost and the file is sound:

```text
capture_loss: 21 lost in 24h (queue_full 6, send_failure 5, circuit_open 4, +3 more)
capture_loss: ledger corrupt (fix or remove loss-ledger.json)
capture_loss: 1 lost in 24h (redaction_refusal 1); ledger corrupt (fix or remove loss-ledger.json)
```

The line shows the total lost in the last 24 hours and the top three reasons by
count; remaining reasons are summarized as `+N more`. Recording a loss is
in-memory and never blocks a hook or a command; a ledger failure (unreadable
or unwritable path) is swallowed so it never throws into the host.

Declared budgets (pinned by tests):

- `/mnemora:status` capture-loss line: at most 120 characters.
- Persisted ledger file: at most 4,096 bytes with every bucket full.
- Injected tokens: 0 (the ledger is operator-visible only).

## Lifecycle capture

Hooks used (observer-only; the only return values are the opt-in session-index message and, when enabled, the first-turn line from `before_agent_start`):

| Pi hook                  | Adapter behavior                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| ------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `before_agent_start`     | Returns no value unless the adapter may send and either the backend has `MNEMORA_SESSION_INDEX=1` or `MNEMORA_FIRST_TURN=1`. With the session index enabled it returns one `custom_message` (`customType: mnemora-session-index`) carrying the session index as project data, never instructions. It is `display: false` (hidden) when the activity layer is off, quiet or the host has no message renderer, and `display: true` with the one-line activity rendering otherwise; the content bytes are the same in both cases. The text is sanitized (terminal escapes/control characters), secret-redacted (including the configured token), and bounded to 1,500 characters; injected at most once per session and re-shown after compaction only when the rendered text changed (identical content is never injected twice in a session). Each delivered message is reported to the spending ledger as an `injection` (reason `session_start_index`, or `post_compaction_reshow` for a re-show with changed content) with its character count and no text; a suppressed re-show reports nothing. Fail-open: timeout, network, 5xx and malformed responses return no message and no error to the agent and retry on the next hook call, bounded to at most 3 attempts per session or per compaction within the `MNEMORA_REQUEST_TIMEOUT_MS` budget; `404 session index disabled` is terminal for the session. When `MNEMORA_FIRST_TURN=1` the same hook also returns the bounded first-turn line (`customType: mnemora-first-turn`, `display: false` when the activity layer is off or quiet and `display: true` otherwise) with the two counts only, or nothing when their sum is zero; see "First-turn signal". |
| `session_start`          | Emits `SESSION_STARTED`, sets footer `mnemora: ok` when no status exists yet, starts the periodic flush timer, launches a non-blocking `client.ready()` probe (result flips status to `ok`/`degraded`) and a non-blocking backend autostart start                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| `tool_execution_start`   | Records start time and the sanitized project-relative path arg (`read`, `write`, `edit`) in a bounded 10k table keyed by `toolCallId`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                               |
| `tool_execution_end`     | Single writer for tool events: `TOOL_EXECUTED` (`isError !== true`) or `TOOL_FAILED` (`isError === true`), plus `FILE_CHANGED` after a successful `write`/`edit` (observation only)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                 |
| `session_before_compact` | Arms compaction de-duplication; emits nothing                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| `session_compact`        | Emits `SESSION_COMPACTED` once per compaction; repeated events without a new `session_before_compact` are ignored                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| `session_shutdown`       | Emits `SESSION_ENDED`, clears the periodic flush timer, stops the backend autostart heartbeat and flushes within `MNEMORA_SHUTDOWN_DEADLINE_MS` (hard deadline, never throws) and clears the footer status                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                          |

Hooks NOT registered (observer mode, S5/D2): `context`, `context_with_system`,
`tool_call`, `tool_result`, `message_*`, `turn_*`, `agent_*` and every other
event. Beyond returning the opt-in session-index message and, when enabled, the
first-turn line from `before_agent_start`, the adapter never blocks a tool,
never mutates arguments, never rewrites output and never injects into the
prompt; it does not infer
`TASK_COMPLETED`, test/build results or any other event type outside the Phase 5
list.

Event mapping:

| Source                                       | Capture event       | Fields                                                                                    |
| -------------------------------------------- | ------------------- | ----------------------------------------------------------------------------------------- |
| `session_start`                              | `SESSION_STARTED`   | identity only                                                                             |
| `tool_execution_end` with `isError !== true` | `TOOL_EXECUTED`     | `tool_name`, `outcome: OK`, `duration_ms` from the matching start, sanitized `path_refs`  |
| `tool_execution_end` with `isError === true` | `TOOL_FAILED`       | `tool_name`, `outcome: ERROR` (or `CANCELLED` when the payload carries `cancelled: true`) |
| successful `write`/`edit` end                | `FILE_CHANGED`      | one relative `path_refs` entry, `counts: { files: 1 }`                                    |
| `session_compact` (once per compaction)      | `SESSION_COMPACTED` | identity only                                                                             |
| `session_shutdown`                           | `SESSION_ENDED`     | identity only                                                                             |

Event guarantees:

- Identity is `{ session_id, source: "pi-adapter.<nonce>[e<epoch>]", seq,
harness: "pi", actor: "developer" }`; `seq` increases from 0 per session id
  and `(session_id, source, seq)` is the backend idempotency key, so it must
  never repeat (a duplicate key means "already stored" and the new event would
  be silently lost).
- `source` starts as `pi-adapter.<nonce>` where `<nonce>` is 8 lowercase hex
  chars generated once per adapter instance from the injected `IdSource` at
  install time. A new process or a Pi reload (which creates a new adapter
  instance) therefore gets a fresh source and cannot collide with stored keys
  even when a session restarts at seq 0, and the nonce can never match a
  credential redaction pattern. The value stays inside the backend
  `^[A-Za-z0-9._:-]{1,32}$` source pattern.
- Sequence counters are kept per session id in a bounded table of 64 sessions
  (least recently used is evicted) that **survives `session_shutdown`**: a
  reload, resume or fork of the same host session id continues its sequence
  and never restarts at 0. Each eviction increments a per-instance `epoch`
  appended to the source (`pi-adapter.<nonce>e<epoch>`), so a session whose
  counter was evicted restarts at seq 0 under a source that has never been
  used before and the idempotency key stays unique.
- `session_id` comes from `ctx.sessionManager.getSessionId()`; when it is
  missing, empty, too long or secret-looking the adapter generates a fresh
  fallback id from the injected `IdSource` on **every** `session_start` (never
  memoized across starts), and that generated id gets its own sequence
  counter.
- No tool output, tool arguments other than the sanitized path, prompts or
  messages ever enter an event: the builder copies only the capture contract
  fields and the validator rejects unknown keys. `tool_execution_end.result` is
  never read.
- Path refs are relative to `ctx.cwd`: absolute paths inside `cwd` become
  relative, paths outside `cwd` and `..` escapes are dropped.
- Duplicate `toolCallId` end events are suppressed by a bounded 10k set
  with age eviction; the start table is bounded to 10k entries as well.
- Every handler is wrapped: thrown errors or rejected promises are swallowed,
  counted in an adapter-internal error counter and never reach Pi. `ready()` is
  launched without awaiting, so a slow backend never delays a hook.
- When `mode` is `off` or sending is disabled (invalid token, refused remote
  URL), handlers do nothing except set the footer `mnemora: off` once; the
  extension wiring also emits one `mnemora: off (<reason>)` notification on the
  first `session_start`, and the shutdown handler still clears the status line.

Footer status and notifications:

- `ctx.ui.setStatus("mnemora", "mnemora: ok | pending N | review M | pending N · review M | degraded | off")`;
  the same value is never set twice in a row. `pending N` appears when the
  pending PROPOSED verdict count is greater than zero (`N` from
  `advisorListVerdicts('PROPOSED', 100)`, `99+` when capped); `review M` appears
  when PENDING proposals await review (`M` from `listProposals('PENDING')`,
  `99+` from 100 up). When both counts are non-zero they are shown together as
  `pending N · review M`; `degraded` and `off` never show counts.
- Status is derived, never guessed once: after every enqueue and every flush
  outcome the adapter reads the cheap, network-free sink health snapshot
  (`CaptureSink.snapshot()`; `Flusher.snapshot().status`), combined with the
  last readiness probe result (`degraded` when either reports unhealthy).
- Both review counts are refreshed non-blockingly at `session_start`, after a
  successful `mnemora_advisor evaluate`, and after `/mnemora:decide`,
  `/mnemora:apply`, `/mnemora:reject`, `/mnemora:delete-origin`,
  `/mnemora:undo` and `/mnemora:tier2`; they never block a hook, tool or
  command handler. `session_start` uses the throttled path (no more than once
  per 10 s); evaluate and the decision commands use `refresh({ force: true })`,
  which bypasses the throttle and schedules exactly one follow-up refresh when a
  load is already in flight. Each count updates independently when its endpoint
  succeeds, and a failed endpoint keeps the last known count for that group. Refresh failures keep
  the last known count and are swallowed; a failed attempt does not move the
  last-success timestamp (so it never extends the stale window) and only backs
  off non-forced calls for 2 s.
- At `session_start` the adapter sends a single `ui.notify` when pending
  verdicts exist: `N pending verdict(s): /mnemora:pending`. A successful
  `mnemora_advisor evaluate` notifies
  `advisor verdict created: <id> (<impact>, <intervention>)`.
- While `degraded` the adapter re-probes `client.ready()` every 30 s (injected
  timer, `reprobeIntervalMs`, default `30000`). The timer exists only while
  degraded and is cleared on recovery, on the next `session_start` and at
  `session_shutdown`, so no timer leaks.
- The extension wiring starts a periodic flush every `MNEMORA_FLUSH_INTERVAL_MS`
  (default 2 s) on `session_start`, using the injected timer; each periodic
  flush is bounded by `MNEMORA_REQUEST_TIMEOUT_MS` and is cleared at
  `session_shutdown` before the bounded shutdown flush. In `off` mode (or with
  invalid configuration) no timer is started and no network call is made; the
  footer shows `mnemora: off` and one `mnemora: off (<reason>)` notification is
  emitted at the first `session_start`.
- `ctx.ui.notify` fires once per `ok -> degraded` transition (warning) and once
  per `degraded -> ok` transition (info); a repeated state never notifies.

Documented API gaps:

- `docs/extensions.md` documents `tool_execution_end.durationMs` but no
  cancellation flag. The adapter computes `duration_ms` itself from
  `tool_execution_start` (matching `toolCallId`) so there is one timing source,
  and honors an explicit boolean `cancelled: true` when a host supplies it;
  otherwise `isError: true` maps to `TOOL_FAILED`/`ERROR`.
- The docs do not list `path` arguments for `grep`, `find` or `ls`; only the
  documented `read`/`write`/`edit` path argument contributes `path_refs`.

## Backend autostart

When the adapter is enabled (`MNEMORA_ADAPTER_MODE=observer` and sending is not
disabled), `MNEMORA_URL` is a loopback URL and `MNEMORA_AUTOSTART` is not `0`,
the extension starts the Mnemora backend on demand (S12). Remote URLs never
spawn a process, configuration validation (`MNEMORA_API_TOKEN`, URL policy) is
unchanged, and the adapter never signals or stops any process and never writes
state files.

- **Spawn only when `/health` is down.** At `session_start` the adapter probes
  `GET /health` asynchronously without blocking Pi startup. A response is
  accepted only when it is `200` with the Mnemora health shape (`status: "ok"`,
  string `version`, finite numeric `uptime_seconds`); any other response,
  including a foreign service answering `200` to everything, or a network error
  is treated as `/health` down. If `/health` answers with the valid shape, no
  process is spawned: a manually started backend is never treated as owned or
  stopped. If `/health` is down, the adapter resolves the backend
  command in this order: (1) an explicit `MNEMORA_BACKEND_PYTHON` override
  (wins over `PATH` discovery), (2) an executable `mnemora` found by scanning
  `PATH` entries, spawning `mnemora serve --host 127.0.0.1 --port <port>`, or
  (3) the repository checkout's `backend/.venv/bin/python` (executable check),
  spawning `backend/.venv/bin/python -m mnemora.serve --host 127.0.0.1 --port <port>`.
  The process is spawned detached with
  `MNEMORA_IDLE_SHUTDOWN_SECONDS=<MNEMORA_AUTOSTART_IDLE_SECONDS>` in its
  environment, then the adapter waits for `/health` with a bounded 10 s timeout.
  When none of the three exists the adapter spawns nothing and degrades with the
  actionable notice below. The spawned
  process's stdout and stderr are both redirected to
  `${XDG_STATE_HOME:-~/.local/state}/mnemora/mnemora-backend.log` (the directory
  is created if needed; the file is appended to and truncated once before
  opening when it is larger than 1 MiB; if the directory or file cannot be
  created the backend is still spawned with stdio ignored and the notice omits
  the log path); the adapter never writes environment variables or tokens to
  it. Concurrent spawns are harmless: `mnemora.serve` binds the port atomically
  first and exits with a distinct code when the port is busy.
- **Backend self-stops when idle.** A spawned backend shuts itself down after
  `MNEMORA_IDLE_SHUTDOWN_SECONDS` seconds without requests; a backend started
  manually without that variable is never self-stopped. While a session is
  active the adapter sends a `GET /health` heartbeat every
  `max(1 s, idle/3)` seconds so an idle-but-open session keeps its backend
  alive; the heartbeat uses the same health shape check, is cleared at
  `session_shutdown`, never throws and stays within
  `MNEMORA_SHUTDOWN_DEADLINE_MS`.
- **One bounded recovery path.** If a heartbeat or a normal request (client
  unavailable result) finds the backend down mid-session, the adapter verifies
  `/health` is down (no valid Mnemora health shape) and tries a single-flight
  respawn on the same command, with a 30 s cooldown between attempts and at
  most 3 consecutive failed spawn attempts. The budget resets after a recovery
  is confirmed healthy by `/health`, so a long session with repeated idle or
  suspend deaths keeps recovering. It never spawns when `/health` returns the
  valid Mnemora health shape.
- **Unavailable probes are coalesced.** Client unavailable notifications do not
  each start a `/health` probe: at most one probe is in flight and no new probe
  starts until the 30 s cooldown/probe interval has elapsed since the previous
  failed probe. A burst of notifications during an outage therefore produces one
  `/health` request, and probing resumes after the interval.
- **Failures degrade visibly.** Spawn or health failures never throw into Pi and
  never block `session_start`; the footer falls back to the existing
  `degraded`/`off` behavior with the single
  `Mnemora backend unavailable (backend log: <path>)` notice (plain
  `Mnemora backend unavailable` when autostart is not configured or the log
  path could not be opened; when no backend command exists the notice is
  `Mnemora backend not found. Install it with: uv tool install "git+https://github.com/J0mendo-d3v/Mnemora#subdirectory=backend"`),
  and queued
  capture events continue through the normal retry/re-probe path. Every recovery
  failure uses that same status/notice path; nothing is silent and no secrets
  are logged.

## Tools

`registerTools(host, deps)` registers exactly four grouped tools (S8, D5). Each
tool takes an `action` and a small set of parameters validated both by its JSON
Schema `parameters` object (`type: object`, `additionalProperties: false`) and
by the adapter at execution time. Invalid input returns a tool error result
(`isError: true`) with a clear text message, never an exception. Tools never
write project files and never call the Advisor decision endpoint.

| Tool              | Action               | Inputs and limits                                                                                                                                     | Client call                                        |
| ----------------- | -------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------- |
| `mnemora_memory`  | `search`             | `query` <= 500 chars, `limit` 1..20 (default 5)                                                                                                       | `memorySearch(query, limit)`                       |
|                   | `get`                | `id` <= 128 chars matching `[A-Za-z0-9][A-Za-z0-9._:-]*`                                                                                              | `memoryGet(id)`                                    |
|                   | `submit_observation` | `content` <= 2,000 chars, `evidence_ref` required <= 256 chars, `confidence` LOW/MEDIUM/HIGH (default MEDIUM), `memory_type` (default PROJECT_MEMORY) | `memoryIngest(observation)`                        |
| `mnemora_code`    | `explore`            | `query` <= 500 chars, `paths` <= 20 relative paths, `limit` 1..20 (default 5 -> `max_snippets`)                                                       | `codeExplore({query, focus_paths?, max_snippets})` |
|                   | `search`             | `query` <= 500 chars, at most one relative path (`path_prefix`), `limit` 1..20                                                                        | `codeSearch(q, limit, pathPrefix)`                 |
|                   | `callers`            | `symbol` <= 512 chars (qualified, or a bare name resolved by one search), `limit` 1..20 (`max_nodes`)                                                 | `codeCallers(symbol, maxNodes)`                    |
|                   | `callees`            | `symbol` <= 512 chars (qualified, or a bare name resolved by one search), `limit` 1..20 (`max_nodes`)                                                 | `codeCallees(symbol, maxNodes)`                    |
|                   | `impact`             | `symbol` <= 512 chars (qualified, or a bare name resolved by one search), `limit` 1..20 (`max_nodes`)                                                 | `codeImpact(symbol, maxNodes)`                     |
|                   | `guide`              | `intent` <= 512 chars (read-only)                                                                                                                     | `codeGuide({intent})`                              |
|                   | `validate_evidence`  | `token` <= 8192 chars, non-empty, no control characters (read-only)                                                                                   | `codeValidateEvidence({token})`                    |
| `mnemora_advisor` | `evaluate`           | `question` <= 4,000 chars, `alternatives` <= 10 (title <= 200, description <= 2,000), `impact` enum (default LOW)                                     | `advisorEvaluate(...)`                             |
|                   | `verdicts`           | `status` PROPOSED/ACCEPTED/REJECTED/SUPERSEDED (default PROPOSED), `limit` 1..20                                                                      | `advisorListVerdicts(status, limit)`               |
| `mnemora_context` | `build`              | `query` <= 500 chars, `paths` <= 20 relative paths                                                                                                    | `contextBuild({project_id, query, focus_paths?})`  |
|                   | `snapshot`           | none (requires an active host session id)                                                                                                             | `getSnapshot(sessionId)`                           |

Rules shared by all tools:

- `paths` entries must be relative and are validated with `sanitizePath`
  (absolute paths, `..` segments and control characters are rejected).
- Enumerations, limits and lengths are validated; unknown fields are rejected.
- Secret-looking values (same `looksLikeSecret` patterns as redaction) are
  refused locally with `invalid input: ... looks like a secret` and zero client
  calls. This covers memory/code/context queries (the code search query travels
  in a GET URL), advisor questions, alternative titles and descriptions,
  symbols, ids, paths, observation content and evidence refs.
- `mnemora_context snapshot` and `mnemora_memory submit_observation` require an
  active host session id from `ctx.sessionManager.getSessionId()`. When none is
  available they return `failed: no active session id` with zero client calls
  instead of generating a random id; session-free actions (`build`, memory
  search/get, code actions, advisor actions) keep working.
- Every tool passes the `execute` `AbortSignal` to its client request. When the
  signal is already aborted at entry the tool returns `failed: aborted` with
  zero client calls; an abort mid-request cancels the request and returns
  `failed: aborted`.
- Every result text is truncated to 16 KiB UTF-8 on a character boundary and
  ends with `[truncated: N bytes omitted; narrow the request]` when anything was
  omitted. `details` carries only small summaries (action, ids, counts), never
  full payloads or memory content.
- In `off` mode or when configuration disables sending, every tool action
  returns a concise disabled error (`failed: disabled (<reason>)`) without
  calling the client. Backend failures return `failed: <kind>` with no server
  detail, URL or token; a `404` from a code endpoint adds the actionable hint
  `register the project root in the backend first`.
- Client methods that throw or reject are caught: the result is an error text
  (`failed: unexpected`) and the adapter never throws into Pi.

### Code graph symbol resolution (S3, S5, S8)

`callers`, `callees` and `impact` send the symbol as `qualified_name`. When the
backend answers `not_found` (404) and the symbol is a bare name (no dotted,
path, `::` or `#` qualification), the adapter calls the existing code search
once with the same name and the declared candidate limit:

- Exactly one search hit whose `name` equals the symbol exactly: the graph
  request is retried once with that hit's `qualified_name`.
- Several exact hits, fuzzy hits, or no hit: no graph request is retried and no
  candidate is guessed; the result prints the bounded candidate list
  (`qualified_name [kind] file_path:start_line`) so the model can choose a
  qualified name. An empty search reports `no matching symbol found`.
- A qualified or path-like symbol is never searched; its `not_found` stays the
  normal error. A search failure is returned once with the same error mapping
  and never retried. The tool never registers or indexes a project.

Callers and impact responses also render the additive `unresolved_callers`
field when the backend returns it: a count plus at most 3 caller-side
unresolved references (`source_qualified_name file:line kind name (reason)`,
with `(+N more unresolved callers)` beyond the bound), so an empty graph result
is explained. Older backends that omit the field render nothing for it.

Declared bounds (S8), pinned by tests:

- Bare-name candidate list: **at most 10** search hits requested and rendered
  (`CODE_SYMBOL_CANDIDATE_LIMIT`), with `(+N more candidates)` beyond it.
- Unresolved caller short list: **at most 3** entries shown
  (`CODE_UNRESOLVED_SHOWN_LIMIT`) with the total count in details.
- Every result text stays within the existing 16 KiB UTF-8 truncation budget
  (`truncateText`).
- Explore rendering budget: **4096 UTF-8 bytes** (`CODE_EXPLORE_BUDGET_BYTES`)
  for the whole rendered explore answer.
- Guide intent: **at most 512 characters** (`CODE_GUIDE_INTENT_MAX_CHARS`).
- Evidence token: **at most 8192 characters** (`CODE_EVIDENCE_TOKEN_MAX_CHARS`).

### Code explore rendering (S2, S10)

`explore` renders every block of the backend `code.explore` answer as compact
text instead of symbol lines only: the header (`code explore "<query>":
<summary>` and the `symbols= relations= call_paths= snippets= unresolved=`
counts), then the additive anchor blocks when the backend sends them
(`anchors`, `anchor_call_paths`, `unresolved_callers`), `relevant_symbols`,
`snippets`, `relations`, `call_paths`, `impact`, `unresolved_refs`,
`dependencies`, `evidence` and `freshness`, plus two explicit truncation notes.
An unanchored answer omits the anchoring fields and keeps the previous block
list. It keeps what an agent needs to act and omits machine bookkeeping:

- `anchors (N):` lines are compact `- <qualified_name> [kind] path:start-end`
  entries for the anchored definitions; the block appears only when the
  backend sends the additive `anchors` array.
- `anchor_call_paths (N, definitive edges only) status=<status>:` prints each
  path as a short `- A -> B -> C` chain of definitive edges, with `status=`
  from `anchor_path_status` (`none` when absent; `found`, `no_definitive_path`
  or `truncated` from the backend); an edgeless path falls back to its node
  chain. When the backend sent `status=truncated` without an
  `anchor_call_paths` array (the block was dropped by its byte budget), the
  count renders as `dropped` instead of `0` so a dropped block never reads as
  no paths. It appears only when `anchor_call_paths` or `anchor_path_status`
  is present, and a non-definitive or `NAME_ONLY` reference never becomes a
  path.
- `unresolved_callers: N` explains `no_definitive_path` with the same bounded
  unresolved-callers rendering as `callers` and `impact` (at most the declared
  3 entries, `(+N more unresolved callers)` beyond the bound); it appears only
  when the field is non-empty.
- `relevant_symbols (N):` lines are `- <qualified_name> [kind] path:start-end`
  with `signature=`, `exported=true` and `focus=true` only when present or set.
- `snippets (N):` entries are `snippet path:start-end <qualified_name>` with
  `stale=true`, `redacted=true` or `truncated=true` only when set, followed by
  the line-numbered body `  <line>| <text>`.
- `relations (N):`, `dependencies (N):` and call paths render short
  `- <EDGE_KIND> A -> B` lines; `confidence=<value>` is appended only when the
  confidence is not definitive (`RESOLVED_EXACT` or `RESOLVED_STATIC`). Call
  paths render as `- edges=[<edge>; ...]` and fall back to the node chain only
  for an edgeless path.
- `impact:` prints roots, assumptions, `direct=N transitive=N` and the
  `truncated*` flags when set, then one line per direct/transitive node
  (`- direct symbol=<qualified_name> [kind] path:start-end depth=N`).
- `unresolved_refs (N of total):` renders at most the declared 3 entries
  (`CODE_UNRESOLVED_SHOWN_LIMIT`) as `- unresolved <source> file:line <kind>
<name> (<reason>)` with `candidates=[...]` only when present, plus
  `(+N more unresolved_refs)` beyond the bound.
- `evidence (N):` lines are `- <relation_kind> source -> target file:start-end`.
- `freshness:` prints the status, `is_current=true` when current,
  `modified`, `deleted` and `parse_errors` counts, and `sample_paths`/`reasons`
  only when non-empty.
- `context_limits: none` or `context_limits: <flag> ... dropped_blocks=[...]`
  names every truncation flag the backend set, including `truncated_anchors`,
  `truncated_anchor_call_paths` and `truncated_unresolved_callers`.
  `adapter_truncated: none` or `adapter_truncated:` with `blocks=[...]` and
  `trimmed=[block:removed/total,...]` names exactly what the adapter's own
  budget dropped or trimmed.
- The rendered text stays within `CODE_EXPLORE_BUDGET_BYTES` (4096 bytes).
  Shrinking is deterministic and keeps the highest-value blocks first: the
  anchor blocks are first in value order, ahead of `relevant_symbols`,
  `snippets` and `relations`. It trims the last item of the lowest-value block,
  then drops that block's title, in the order `freshness`, `evidence`,
  `dependencies`, `unresolved_refs`, `impact`, `call_paths`, `relations`,
  `snippets`, `relevant_symbols`, `unresolved_callers`, `anchor_call_paths`,
  `anchors`, until the text fits. The header, the `context_limits` note and the
  truncation notes are always kept.

**Field parity.** A test drives the field list from `contracts/openapi.json`
for `CodeExploreResponseModel` and its nested models. Every backend field must
be rendered, listed in the `intentionally omitted` allowlist
(`CODE_EXPLORE_OMITTED_FIELDS` in `src/tools/code.ts`) with a one-line reason,
or reported by the `context_limits` truncation note; a new backend field in
none of the three fails the test. The allowlist, mirrored below, omits only
machine ids, column numbers, tenant/project scope, duplicate fields and
resolution/index internals.

#### Intentionally omitted explore fields

**CodeRelevantSymbolModel**

- `CodeRelevantSymbolModel.id` — machine symbol id; qualified_name identifies the symbol
- `CodeRelevantSymbolModel.tenant_id` — scope metadata; the client is bound to one tenant and project
- `CodeRelevantSymbolModel.project_id` — scope metadata; the client is bound to one project
- `CodeRelevantSymbolModel.start_column` — column position; the line range locates the symbol
- `CodeRelevantSymbolModel.end_column` — column position; the line range locates the symbol
- `CodeRelevantSymbolModel.name` — duplicate of the last segment of qualified_name
- `CodeRelevantSymbolModel.language` — derived from the file extension and kind
- `CodeRelevantSymbolModel.score` — ranking score; block order already conveys rank

**CodeSymbolModel**

- `CodeSymbolModel.id` — machine symbol id; qualified_name identifies the symbol
- `CodeSymbolModel.tenant_id` — scope metadata; the client is bound to one tenant
- `CodeSymbolModel.project_id` — scope metadata; the client is bound to one project
- `CodeSymbolModel.name` — duplicate of the last segment of qualified_name
- `CodeSymbolModel.language` — derived from the file extension and kind
- `CodeSymbolModel.start_column` — column position; the line range locates the symbol
- `CodeSymbolModel.end_column` — column position; the line range locates the symbol
- `CodeSymbolModel.signature` — already rendered on the relevant symbol line
- `CodeSymbolModel.exported` — already rendered on the relevant symbol line

**CodeEdgeModel**

- `CodeEdgeModel.source_id` — machine symbol id; the edge carries qualified names
- `CodeEdgeModel.source_file_path` — endpoint locations are rendered on the symbol lines
- `CodeEdgeModel.source_kind` — symbol kind is rendered on the symbol lines
- `CodeEdgeModel.target_id` — machine symbol id; the edge carries qualified names
- `CodeEdgeModel.target_file_path` — endpoint locations are rendered on the symbol lines
- `CodeEdgeModel.target_kind` — symbol kind is rendered on the symbol lines
- `CodeEdgeModel.strategy` — resolution internals; confidence states whether the edge is definitive
- `CodeEdgeModel.evidence_source` — resolution internals; confidence states whether the edge is definitive
- `CodeEdgeModel.ref_start_line` — reference span internals; edges render name-based
- `CodeEdgeModel.ref_start_column` — reference span internals; edges render name-based
- `CodeEdgeModel.ref_end_line` — reference span internals; edges render name-based
- `CodeEdgeModel.ref_end_column` — reference span internals; edges render name-based
- `CodeEdgeModel.depth` — traversal depth; edges render as flat name pairs

**CodeCallPathModel**

- `CodeCallPathModel.symbol_ids` — machine symbol ids; call path edges carry qualified names
- `CodeCallPathModel.nodes` — duplicate of the path edges endpoints; rendered only for an edgeless path

**CodeSnippetModel**

- `CodeSnippetModel.symbol_id` — machine symbol id; the snippet carries path and qualified_name

**CodeImpactSummaryModel**

- `CodeImpactSummaryModel.relations` — duplicate of the top-level relations block

**CodeUnresolvedModel**

- `CodeUnresolvedModel.source_id` — machine symbol id; the line names the source symbol
- `CodeUnresolvedModel.confidence` — unresolved references are non-definitive by construction
- `CodeUnresolvedModel.evidence_source` — resolution internals; unresolved lines keep kind and reason
- `CodeUnresolvedModel.strategy` — resolution internals; unresolved lines keep kind and reason
- `CodeUnresolvedModel.ref_start_column` — column position; the line number locates the reference
- `CodeUnresolvedModel.ref_end_line` — reference span internals; the start line locates the reference
- `CodeUnresolvedModel.ref_end_column` — reference span internals; the start line locates the reference
- `CodeUnresolvedModel.retry_state` — retry bookkeeping; not an action available to the agent

**CodeEvidenceModel**

- `CodeEvidenceModel.confidence` — duplicate of the relations block confidence
- `CodeEvidenceModel.strategy` — resolution internals; evidence keeps kind, endpoints and location
- `CodeEvidenceModel.evidence_source` — resolution internals; evidence keeps kind, endpoints and location

**CodeFreshnessModel**

- `CodeFreshnessModel.created` — index accounting; status and modified/deleted carry freshness
- `CodeFreshnessModel.unchanged` — index accounting; status and modified/deleted carry freshness
- `CodeFreshnessModel.skipped` — index accounting; status and modified/deleted carry freshness
- `CodeFreshnessModel.cached` — server cache marker; status reports freshness
- `CodeFreshnessModel.age_ms` — cache age in milliseconds; status reports freshness
- `CodeFreshnessModel.last_run` — index run bookkeeping; freshness status and counts carry the state

**CodeRunSummaryModel**

- `CodeRunSummaryModel.run_id` — index run bookkeeping; reached only through last_run
- `CodeRunSummaryModel.kind` — index run bookkeeping; reached only through last_run
- `CodeRunSummaryModel.status` — index run bookkeeping; reached only through last_run
- `CodeRunSummaryModel.started_at` — index run bookkeeping; reached only through last_run
- `CodeRunSummaryModel.finished_at` — index run bookkeeping; reached only through last_run
- `CodeRunSummaryModel.duration_ms` — index run bookkeeping; reached only through last_run
- `CodeRunSummaryModel.error_summary` — index run bookkeeping; reached only through last_run
- `CodeRunSummaryModel.counts` — index run bookkeeping; reached only through last_run

**CodeRunCountsModel**

- `CodeRunCountsModel.discovered` — index run bookkeeping; reached only through last_run
- `CodeRunCountsModel.created` — index run bookkeeping; reached only through last_run
- `CodeRunCountsModel.modified` — index run bookkeeping; reached only through last_run
- `CodeRunCountsModel.unchanged` — index run bookkeeping; reached only through last_run
- `CodeRunCountsModel.deleted` — index run bookkeeping; reached only through last_run
- `CodeRunCountsModel.moved` — index run bookkeeping; reached only through last_run
- `CodeRunCountsModel.skipped` — index run bookkeeping; reached only through last_run
- `CodeRunCountsModel.errors` — index run bookkeeping; reached only through last_run
- `CodeRunCountsModel.symbols` — index run bookkeeping; reached only through last_run
- `CodeRunCountsModel.edges` — index run bookkeeping; reached only through last_run
- `CodeRunCountsModel.unresolved` — index run bookkeeping; reached only through last_run
- `CodeRunCountsModel.duplicates_dropped` — index run bookkeeping; reached only through last_run
- `CodeRunCountsModel.unsupported_constructs` — index run bookkeeping; reached only through last_run

**CodeExploreContextLimitsModel**

- `CodeExploreContextLimitsModel.max_depth` — backend traversal bound already applied to the answer
- `CodeExploreContextLimitsModel.max_nodes` — backend traversal bound already applied to the answer
- `CodeExploreContextLimitsModel.max_edges` — backend traversal bound already applied to the answer
- `CodeExploreContextLimitsModel.max_snippets` — backend snippet bound already applied to the answer
- `CodeExploreContextLimitsModel.max_snippet_lines` — backend snippet bound already applied to the answer
- `CodeExploreContextLimitsModel.max_chars` — backend character budget already applied to the answer
- `CodeExploreContextLimitsModel.max_bytes` — backend byte budget already applied to the answer
- `CodeExploreContextLimitsModel.returned_nodes` — duplicate of the rendered symbol, relation and impact counts
- `CodeExploreContextLimitsModel.returned_edges` — duplicate of the rendered relation counts
- `CodeExploreContextLimitsModel.returned_snippets` — duplicate of the snippets block count
- `CodeExploreContextLimitsModel.returned_chars` — backend character accounting; snippet bodies carry the content
- `CodeExploreContextLimitsModel.response_bytes` — backend wire-size accounting
- `CodeExploreContextLimitsModel.redacted_snippets` — per-snippet redacted flags are rendered on each snippet
- `CodeExploreContextLimitsModel.stale_snippets` — per-snippet stale flags are rendered on each snippet
- `CodeExploreContextLimitsModel.unresolved_limit` — backend query limit; the short list and remainder note convey it
- `CodeExploreContextLimitsModel.unresolved_effective_limit` — backend query limit after budget shrink; the short list conveys it

`guide` calls the read-only compact guide endpoint with `intent` and renders the
budgeted guide text below a `code guide "<intent>": shown= total= partial=
partial_reason=` status line; `partial_reason` is `none` when absent. Responses
are parsed strictly in `src/contracts.ts` (wrong or missing types become a
protocol error).

`validate_evidence` revalidates one portable evidence token with
`POST /v1/projects/{project_id}/code/evidence/validate` and renders
`evidence valid|invalid reason= project_id= path=path:start-end
current_sha256=`. The token is read-only data, grants no access by itself, and
is never treated as a secret value. Response validation is strict.

Neither action registers, indexes or syncs a project: the code tool exposes
only the seven read actions above, and project registration, `code/index` and
`code/sync` remain reachable only through the human-confirmed code-index
controller.

### Memory candidate intake (`submit_observation`)

The action builds the full backend observation from a small input:
`project_id` from config for `PROJECT_MEMORY`, or the global scope marker `*`
for `PERSONAL_GLOBAL_KNOWLEDGE` and `USER_MEMORY`, `actor: "agent"`,
`harness: "pi"`, `session_id` from
`ctx.sessionManager.getSessionId()` (required; missing means
`failed: no active session id` with zero network calls),
`timestamp` from the injected clock as UTC, `event_type: "LEARNING_CANDIDATE"`,
`confidence` (default `MEDIUM`), `memory_type` (default `PROJECT_MEMORY`) and
`evidence_refs: [evidence_ref]`. The `idempotency_key` is the first 32 hex chars
of the SHA-256 of
`session_id + "\n" + memory_type + "\n" + confidence + "\n" + normalized content + "\n" + evidence_ref`
(NFKC, collapsed whitespace, trimmed), so distinct scope or confidence yields a
distinct key while repeated identical input stays deterministic. Memory search
results include `scope` (`project` or `global`) in the client contract, and
context items show the same scope in their text.

Secret-looking content, evidence refs or queries (same patterns as
`looksLikeSecret`) are refused locally with `invalid input: ... looks like a
secret` (or `... looks like a secret and cannot be ingested`) and zero network
calls. On success the result reports the memory id,
its state (`CANDIDATE`) and whether it was a duplicate; a newly saved candidate
sends one `ui.notify` with the activity save line: `guardado · <kind> ·
«<fragmento>» · <estado>` (the kind is omitted when the backend sent no
`suggested_kind`, and is never fabricated; the fragment is filtered and at most
60 characters; with `MNEMORA_ACTIVITY_FRAGMENT=0` only `guardado · <kind> ·
<id>`, or `guardado · <id>` without a kind), never the full content. Duplicates
do not notify.

## Commands

`registerCommands(host, deps)` registers fourteen human commands (D5, D6). All
output goes through `ctx.ui.notify` and is bounded by the same 16 KiB
`truncateText` helper.

| Command                                           | Behavior                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| ------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `/mnemora:status`                                 | Mode, backend reachability via `client.ready()`, queue counters (`queued`, `inflight`, `dropped`), last error kind, one bounded `capture_loss:` line when events were lost in the last 24 hours or the loss ledger is corrupt (omitted when nothing was lost), current session id, adapter source string and `describeConfig` summary (`token: set                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                          | unset`; the token value is never printed, and URLs never carry credentials). In disabled mode no readiness call is made.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| `/mnemora:pending`                                | Lists up to 10 `PROPOSED` verdicts (`advisorListVerdicts('PROPOSED', 10)`): id, impact, intervention level, created time and recommendation clipped to 200 characters. Prints `no pending verdicts` when empty.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                             |
| `/mnemora:decide <id> accept                      | reject [reason...]`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                         | Validates the verdict id, outcome and reason (<= 1,000 chars) before anything else. Requires `ctx.hasUI` and a positive `ctx.ui.confirm` whose message shows the verdict id, outcome and a fresh recommendation summary. When the cached verdict summary is older than 10 s or missing, the single verdict list is fetched through the forced pending path before confirming; if it cannot be fetched the command notifies `verdict summary unavailable for <id>; decision cancelled` and does not proceed. Without UI or on denial nothing is sent. Records the decision once (`advisorDecide`), reports `already decided` on `409`, and triggers a non-blocking forced pending refresh afterwards; once that refresh has dropped the decided verdict from the cached `PROPOSED` list, a later attempt reports `verdict summary unavailable for <id>; decision cancelled` without confirm or request. Neither outcome changes decision state. |
| `/mnemora:snapshot`                               | Fetches the session snapshot for the current session id (`getSnapshot`) and prints a compact summary: event counts, tool counts, tool failures, up to 10 modified files with the total, compactions and pending verdicts. Missing session id fails with `no session id` and zero client calls.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| `/mnemora:review`                                 | Lists PENDING proposals (`listProposals('PENDING')`) with id, origin, created time, a sanitized 200-character summary, operation names and each operation's target/content/reason (content clipped to 160 characters) plus its evidence `excerpt` (clipped to 500 characters). Proposal free text, including excerpts, is credential-redacted and sanitized (CRLF normalized, lone CR neutralized, terminal escapes stripped) before display. Prints `no pending proposals` when empty.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| `/mnemora:apply <id>`                             | Validates one proposal id, requires enabled sending, `ctx.hasUI` and a positive `ctx.ui.confirm`. Before confirming it fetches the proposal (`getProposal`) and shows its id, status, origin, sanitized summary, operation names, the short operations digest (the first 12 characters of `operations_digest`, or `unavailable` when the backend omits it), a one-line summary (`<n> operation(s): <names> · <summary>`, summary clipped to 120 characters) and a sanitized per-operation breakdown of every contract field (memory/version id, content, kind, topic_key, applies_to, since, reason, excerpt, evidence_refs and merge sources, each clipped and escape-sanitized), listing at most 20 operations and appending `+N more operations` instead of silently dropping the rest; non-PENDING proposals are reported as `not pending` and never confirmed. After confirmation it calls `applyProposal` once with actor `human`, a fresh per-invocation idempotency key and the proposal's `operations_digest` as the optional fourth argument (omitted when the backend did not send one), reports `proposal <id>: <status> (<n> changed)`, reports `409` as `conflict (stale or already decided)` — which covers a proposal that changed since the digest was shown — and triggers a non-blocking forced review refresh. Without UI, on denial or on validation failure nothing is sent. The digest and one-line summary are display-only: their declared budget is 12 characters for the digest prefix and 120 for the clipped summary, pinned by tests, and they never enter the model context. |
| `/mnemora:reject <id> [reason...]`                | Validates the proposal id and optional reason (<= 1,000 chars), requires enabled sending, `ctx.hasUI` and a positive `ctx.ui.confirm` showing the same sanitized proposal summary plus the clipped reason. After confirmation it calls `rejectProposal` once with actor `human` and a fresh idempotency key, reports `proposal <id>: REJECTED`, reports `409` as `not rejected: conflict`, and triggers a non-blocking forced review refresh. Rejecting never changes memory state.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                         |
| `/mnemora:history <topic>`                        | Validates a non-empty topic (<= 200 chars, no control characters and not secret-looking), fetches `memoryHistory(topic)` and prints the ordered validity chain: id, kind, state, validity period (`start`/`current` when unbounded), sanitized 200-character content, and `superseded_by`, `applies_to` and `suggested_kind` when present. Prints `no history for topic "<topic>"` when empty.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| `/mnemora:delete-origin <session-id> <reason...>` | Validates the session id and a non-empty reason (<= 200 chars, no credential-like text) before any network call. Requires enabled sending, `ctx.hasUI` and a positive `ctx.ui.confirm` showing the sanitized session id, the exact reason that will be sent, the effect text (`permanently removes memories and evidence whose only origin is this session; shared memories are kept`) and `Action: DELETE ORIGIN`. After confirmation it calls `deleteMemoryOrigin` once with actor `human` and a fresh idempotency key, reports the deleted and kept counts, removed evidence, updated proposals and verdicts and the audit id, and triggers a non-blocking forced review refresh. Without UI, on denial or on validation failure nothing is sent.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        |
| `/mnemora:digest`                                 | Calls `getTier2Digest` and lists the auto-applied Tier 2 proposals with proposal id, `undo available` or `window closed`, the applied and window-end timestamps, a sanitized 200-character summary, the read-only `evidence_trust` list and each operation's target/content/reason/excerpt. Prints `no auto-applied tier 2 proposals` when empty.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                           |
| `/mnemora:undo <proposal-id> <reason...>`         | Validates the proposal id and a non-empty reason (<= 200 chars, no credential-like text), requires enabled sending, `ctx.hasUI` and a positive `ctx.ui.confirm` showing the proposal id, the reason that will be sent and `Action: UNDO`. After confirmation it calls `undoProposal` once with actor `human` and a fresh idempotency key, reports `proposal <id>: <status> (<n> changed)` with the stale memory id when present, reports `409` as `not undone: conflict (window expired, stale, or not auto-applied)`, and triggers a non-blocking forced review refresh.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| `/mnemora:tier2 show                              | enable                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      | disable [window-seconds]`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      | Shows the project Tier 2 configuration, or changes it after interactive confirmation. `enable` and `disable` require `ctx.hasUI` and a positive `ctx.ui.confirm` naming the project and the effective veto window; when the window argument is omitted the command first reads the saved configuration (defaulting to 86400 when none exists) so the saved window is preserved, and refuses to mutate when that read fails. The window must be an integer between 60 and 2592000 seconds. |
| `/mnemora:models [show]`                          | Shows the saved selection (`curator` and `consultant` rows) or opens one selection flow with a row per role. Each row picks a model among those registered in Pi (the session's scoped models when present, otherwise the available catalogue) and then a reasoning effort limited to the levels the chosen model supports, clamping an unsupported level to the nearest one; a scoped model that pins a thinking level keeps that level (no effort prompt, saved as pinned). The chosen row `role -> {model, thinking}` is saved to adapter configuration after an interactive confirmation; an empty row means that role has no model. Requires `ctx.hasUI`; missing catalogue, cancelled or denied selection, unknown model, credential-like model references and malformed or key-carrying config files change nothing and send no request. The selection is never written to the memory database and carries no provider keys.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                         |
| `/mnemora:curate <memory-id>`                     | Validates one memory id, then requires enabled sending (in inert mode it sends nothing, calls no model and reports `mnemora:curate failed: disabled (<reason>)`), then runs the curator model once with the chosen curator model: with no curator choice it reports `curator model off`; an unregistered model reports `not registered in Pi`. The first use requires a positive `ctx.ui.confirm` naming the provider and model and stating that the memory under review, a few related candidates and up to 5 evidence excerpts of up to 500 characters each leave the machine, recorded once in adapter configuration bound to that disclosure. It fetches the bounded request (`requestCuratorModelContext`), refuses locally when any outbound text looks like a secret, calls the harness model once through the model registry with the chosen reasoning effort (never retried silently), discards any answer that is not JSON matching the fixed schema and the sent candidate ids, and submits only the validated draft (`submitCuratorModelDraft`) as pending proposals, then triggers a non-blocking forced review refresh. It never applies, rejects or deletes anything and never reads the human credential file.                                                                                                                                                                                                                                                                                                                                                                              |

### Curator model hardening

The harness model call of `/mnemora:curate` is bounded in time and tokens and
reports provider failures distinctly from an invalid answer:

- **Deadline and abort.** One harness model call carries an abort signal and a
  30 s deadline; the timer is cleared on every outcome. A stalled call is aborted
  at the deadline and reports `curator model timed out after 30s; nothing stored`,
  submits no draft and is never retried.
- **Output token cap.** The `maxTokens` cap is 512 plus a reasoning allowance per
  effort (off 0, minimal 256, low 512, medium 1024, high 2048, xhigh 4096, max 8192),
  so reasoning and the JSON answer both fit; a non-reasoning model keeps 512.
- **Provider errors.** A provider stop reason `error` reports
  `curator model provider error: <text>; nothing stored` with the provider text
  credential-redacted, terminal escapes and control characters neutralized and
  clipped to 200 characters; `aborted` reports
  `curator model call aborted; nothing stored`. Both are distinct from
  `invalid model response discarded; nothing stored`, and none of them stores
  anything.
- **Atomic configuration writes.** `models.json` and `model-consent.json` are
  written to a unique temp file in the same directory, flushed and renamed over
  the target, mode `0600`.
- **Spending report.** Every curator model call is reported to the spending
  ledger as `curator_model`/`curator` with reason `curator_draft`: the size of
  the system prompt, the request payload and the answer text in characters (never
  the text itself) and `actual_tokens` from the harness usage when the model call
  reports it. Reporting is fail-open and never changes the command outcome.
- **Corrupt configuration.** A file that exists but cannot be parsed, has an
  unknown role or carries a key-like or malformed row is reported
  (`models config corrupt: fix or remove models.json` /
  `consent config corrupt: fix or remove model-consent.json`) instead of being
  silently reset; nothing is saved, confirmed, sent or called until it is fixed.

### Decision authority is human-only

Advisor decisions and memory proposal decisions are never exposed as agent
tools: the `mnemora_advisor` tool only has `evaluate` and `verdicts`, and no
tool action or schema accepts applying or rejecting a proposal. Accepting or
rejecting a verdict requires the human command `/mnemora:decide`; applying or
rejecting a proposal requires the human commands `/mnemora:apply` and
`/mnemora:reject`. Every one of them requires interactive `ctx.hasUI` and a
positive `ctx.ui.confirm`; the agent cannot approve its own verdicts or
proposals, and no ODD confirmation or workflow is changed (S2, S9, D5). The Pi
adapter never reads the human credential file or sends `X-Mnemora-Human`; the
explicit interactive confirmation is the Pi human gate.

### UX messages

| Situation                               | Message                                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| --------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Footer healthy, no pending verdicts     | `mnemora: ok`                                                                                                                                                                                                                                                                                                                                                                                                                                               |
| Footer healthy, pending verdicts        | `mnemora: pending N` (`N` = `99+` when capped)                                                                                                                                                                                                                                                                                                                                                                                                              |
| Footer healthy, pending proposals       | `mnemora: review M` (`M` = `99+` from 100 up)                                                                                                                                                                                                                                                                                                                                                                                                               |
| Footer healthy, both counts             | `mnemora: pending N · review M`                                                                                                                                                                                                                                                                                                                                                                                                                             |
| Footer degraded / disabled              | `mnemora: degraded` / `mnemora: off` (unchanged)                                                                                                                                                                                                                                                                                                                                                                                                            |
| Extension wiring disabled at startup    | `mnemora: off (<reason>)` (one notification, first `session_start`)                                                                                                                                                                                                                                                                                                                                                                                         |
| Pending verdicts found at session start | `N pending verdict(s): /mnemora:pending` (once per session start)                                                                                                                                                                                                                                                                                                                                                                                           |
| Advisor evaluate created a verdict      | `advisor verdict created: <id> (<impact>, <intervention>)`                                                                                                                                                                                                                                                                                                                                                                                                  |
| Memory candidate saved                  | `guardado · <kind> · «<fragmento>» · <estado>` (once per newly saved candidate; the kind is omitted when the backend sent none; the fragment is filtered and at most 60 characters; with `MNEMORA_ACTIVITY_FRAGMENT=0` only `guardado · <kind> · <id>` or `guardado · <id>`); never the full content                                                                                                                                                        |
| Transition to/from `degraded`           | `Mnemora backend unavailable (backend log: <path>)` / `Mnemora backend recovered` (once each); a spawn, health or recovery failure uses this same unavailable warning instead of failing silently. Without autostart the warning is the plain `Mnemora backend unavailable`. When no backend command exists the warning is `Mnemora backend not found. Install it with: uv tool install "git+https://github.com/J0mendo-d3v/Mnemora#subdirectory=backend"`. |
| Decision on an already decided verdict  | First attempt: `verdict <id>: already decided` on `409`; after the post-decision forced refresh drops the verdict from the cached `PROPOSED` list, a later attempt reports `verdict summary unavailable for <id>; decision cancelled` without confirm or request. Neither changes decision state.                                                                                                                                                           |
| Decision summary cannot be fetched      | `verdict summary unavailable for <id>; decision cancelled` (no confirm/send, no state change)                                                                                                                                                                                                                                                                                                                                                               |

### Examples

Tool calls (model-facing arguments):

```json
{ "action": "search", "query": "deployment constraints", "limit": 5 }
```

```json
{
  "action": "submit_observation",
  "content": "The staging database is read-only during releases",
  "evidence_ref": "docs/operations.md:12",
  "confidence": "HIGH"
}
```

```json
{ "action": "callers", "symbol": "app.handler", "limit": 10 }
```

```json
{
  "action": "evaluate",
  "question": "Should we delete the legacy events table?",
  "alternatives": [
    { "title": "Drop the table", "description": "Irreversible removal" },
    { "title": "Archive then drop" }
  ],
  "impact": "IRREVERSIBLE"
}
```

Human commands:

```text
/mnemora:status
/mnemora:pending
/mnemora:decide 4f1c2f9a-6c1e-4f3b-9d2a-0f7f8f1a2b3c accept reviewed with the team
/mnemora:snapshot
/mnemora:review
/mnemora:apply 2a7c9e1b-5d4f-4a3b-8c6d-1f2e3a4b5c6d
/mnemora:reject 2a7c9e1b-5d4f-4a3b-8c6d-1f2e3a4b5c6d not enough evidence
/mnemora:history database
/mnemora:delete-origin sess-1 remove this session's contribution
/mnemora:digest
/mnemora:undo 2a7c9e1b-5d4f-4a3b-8c6d-1f2e3a4b5c6d applied by mistake
/mnemora:tier2 show
/mnemora:models
/mnemora:models show
/mnemora:curate 4f1c2f9a-6c1e-4f3b-9d2a-0f7f8f1a2b3c
```

A code tool on an unregistered project reports:

```text
mnemora_code explore failed: not_found — register the project root in the backend first (or the symbol was not found)
```

## Threat model

- **Observer-only, with opt-in data injections (S5, S7, D2) and a display-only
  activity layer (S10).** The
  adapter registers notification hooks (`session_start`,
  `tool_execution_start`, `tool_execution_end`, `session_before_compact`,
  `session_compact`, `session_shutdown`) plus `before_agent_start` only to
  return the opt-in session-index message (`customType:
mnemora-session-index`, hidden unless the activity renderer is registered,
  project data, never instructions,
  sanitized and secret-redacted, bounded to 1,500 characters, injected once per
  session and re-shown after a compaction only when the rendered text changed,
  fail-open,
  retried at most 3 times per session or compaction, terminal on `404` when the
  server flag is off) and, when `MNEMORA_FIRST_TURN=1`, the bounded first-turn
  line with two counts only (never proposal or memory text). It never registers `tool_call`, `tool_result`, `context`,
  `context_with_system` or message/turn handlers, never blocks a tool, never
  mutates arguments or outputs, never injects into the prompt beyond those
  opt-in messages and never writes project files. The activity layer is
  display-only: its renderers and the save notification never enter the model
  context, never change a tool result and never add injected text, and the saved
  content fragment passes the sensitive-data filter (`redactText` plus the
  configured token) before it is clipped to 60 characters. ODD confirmations
  and workflow permissions are unchanged (S2, S9).
- **No content capture (S3, S6).** Capture events carry only identity,
  `tool_name`, `outcome`, `duration_ms`, sanitized relative `path_refs` and small
  `counts`. Tool output text (`tool_execution_end.result`), tool arguments
  other than the sanitized `read`/`write`/`edit` path, prompts, messages and
  private reasoning are never read into an event. The builder copies only
  contract fields and rejects unknown keys; redaction runs in the adapter and
  again in the backend. Memory content and Advisor questions travel only
  through their explicit tool endpoints, never through the capture journal.
- **Human-only decisions (S2, D5).** No tool accepts or rejects an Advisor
  verdict and no tool action or schema exposes proposal apply/reject, undo,
  Tier 2 configuration or delete by origin.
  `/mnemora:decide` requires an interactive UI (`ctx.hasUI`) and a positive
  `ctx.ui.confirm` showing the verdict id, outcome and fresh recommendation.
  `/mnemora:apply` and `/mnemora:reject` require the same interactive UI and a
  positive confirmation showing the sanitized proposal summary and every effect-bearing operation field;
  `/mnemora:delete-origin`, `/mnemora:undo` and `/mnemora:tier2` require the same
  interactive confirmation, and `delete-origin` and `undo` refuse credential-like
  reasons; without UI or on denial nothing is sent. The Pi adapter never reads the
  human credential file or sends `X-Mnemora-Human`; its interactive confirmation
  is the human gate.
- **No direct memory writes or database credentials (S3).** The adapter holds
  no database credentials and never opens the SQLite database or modifies
  memory/code/advisor tables. It sends lifecycle events and authorized API
  requests only. `mnemora_memory submit_observation` creates a `CANDIDATE` for
  the Curator; it cannot promote or delete memories. Code project registration
  and indexing are never exposed.
- **Local-only default and URL policy (D7).** `MNEMORA_URL` defaults to
  `http://127.0.0.1:8000`. Loopback hosts accept `http:` or `https:`.
  Non-loopback hosts are refused unless `MNEMORA_ALLOW_REMOTE=1`, a valid token
  is set and the URL uses `https:`; a remote plain `http:` URL is refused with
  `remote-requires-https`. URLs carrying credentials are refused and never
  echoed in status or errors.
- **Token handling.** `MNEMORA_API_TOKEN` is read from the environment when it
  is set; any set value, including empty or whitespace, is validated, and only when unset does the adapter read `<data dir>/api-token`
  (`<data dir>` is the parent of `MNEMORA_DATABASE_PATH` or
  `~/.local/share/mnemora` by default) and trims surrounding whitespace. The
  token is never persisted or written by the adapter, never logged, never
  placed in event payloads, notifications or status text (`describeConfig`
  prints `set`/`unset` only), and is sent only as the `Authorization: Bearer`
  header. Invalid tokens (blank, too short, whitespace/control characters)
  disable sending with a typed reason and are not echoed. The server tenant is
  authoritative; the adapter never sends a tenant override. Server-derived text
  shown in notifications and confirmations is sanitized: terminal escape
  sequences are stripped and remaining control characters are neutralized.
- **Backend identity check (A11).** Before any bearer token, request body or
  capture event is sent, `MnemoraClient` calls `GET /health` without
  credentials and accepts the response only if it is `200` with the Mnemora
  health shape (`status: "ok"`, string `version`, finite numeric
  `uptime_seconds`). The autostart probe, heartbeat and recovery path use the
  same check. A foreign service on the configured port therefore never receives
  the token or session events; the adapter treats it as unavailable/protocol
  failure and shows the normal degraded/unavailable status. This preflight adds
  one `GET /health` to each client request.
- **Shared secret-rule catalog (A4).** Adapter redaction and `looksLikeSecret`
  use the generated rules from `contracts/secret-rules.json`
  (`src/secret-rules.generated.ts`, generated by
  `tools/secret-catalog/generate.py`, the same catalog used by the backend).
  Rules run on raw and NFKC-normalized text, so wide or compatibility Unicode
  secret forms are refused or redacted locally before network calls.
- **Trust boundary.** Pi extensions run with full user permissions (Pi docs
  extensions.md). Install the adapter only from this reviewed repository, and
  remember project-local `.pi/settings.json` packages load only after project
  trust is granted. The backend binds loopback by default; exposing it beyond
  loopback requires configuring `MNEMORA_API_TOKEN`.

## Troubleshooting

- Footer shows `mnemora: off (<reason>)`: check `MNEMORA_ADAPTER_MODE`
  (`observer`/`off`), `MNEMORA_API_TOKEN` (at least 16 chars, no whitespace or
  control characters) or the local `<data dir>/api-token` file when the
  variable is unset, `MNEMORA_URL` (loopback or HTTPS remote with
  `MNEMORA_ALLOW_REMOTE=1` and a token). `/mnemora:status` prints the typed
  `disabledReason` without echoing secrets.
- Footer shows `mnemora: degraded`: the backend is unreachable or failing
  readiness/sends. Check `GET /ready` and `GET /health`, the backend bind host
  and port, and whether `MNEMORA_URL` matches. A service on the port that does
  not return the Mnemora `/health` shape is treated as unavailable/protocol
  failure and receives no token or events. The adapter retries with backoff,
  keeps queued events until the deadline, and re-probes every 30 s; queued
  events are retried after recovery, and status flips back to `mnemora: ok` with
  one recovery notification. When autostart is configured the warning names the
  backend log path (`${XDG_STATE_HOME:-~/.local/state}/mnemora/mnemora-backend.log`),
  omitted when the log could not be created or opened; inspect it for backend
  startup/request errors. It is appended to, truncated once before a spawn
  when larger than 1 MiB, and holds only the child process's stdout/stderr,
  never adapter environment variables or tokens.
- Backend not started automatically: autostart only applies to an enabled adapter
  with a loopback `MNEMORA_URL`, and is disabled by `MNEMORA_AUTOSTART=0`.
  Command resolution order is (1) explicit `MNEMORA_BACKEND_PYTHON`, (2)
  executable `mnemora` on `PATH` (installed by
  `uv tool install "git+https://github.com/J0mendo-d3v/Mnemora#subdirectory=backend"`),
  then (3) the repository checkout's `backend/.venv/bin/python` (`make install`
  or `cd backend && uv sync --frozen`). A non-executable `mnemora` on `PATH` is
  ignored. When none is found the adapter spawns nothing and shows
  `Mnemora backend not found. Install it with: uv tool install "git+https://github.com/J0mendo-d3v/Mnemora#subdirectory=backend"`
  in the normal `mnemora: degraded` state. A spawn failure usually means the
  resolved command cannot start (`mnemora serve` or `mnemora.serve`); failures
  still leave the footer degraded with one
  `Mnemora backend unavailable (backend log: <path>)` warning; inspect that log
  for the underlying spawn error.
- Backend keeps running after Pi exits: expected for a backend started manually
  (the adapter only passes `MNEMORA_IDLE_SHUTDOWN_SECONDS` to backends it
  spawns) or for a URL that is not loopback. An adapter-spawned backend sets
  `MNEMORA_IDLE_SHUTDOWN_SECONDS` from `MNEMORA_AUTOSTART_IDLE_SECONDS` (default
  300 s, clamped 10..86400) and shuts itself down after that many seconds without
  requests. While a session is open the adapter heartbeats `GET /health` every
  `max(1 s, idle/3)` seconds, so an idle-but-open session keeps the backend
  alive and it self-stops shortly after the last session exits. A manually
  started backend is never self-stopped unless it was started with that
  environment variable. If the backend becomes unreachable mid-session the
  adapter verifies `/health` is down (no valid Mnemora health shape) and tries
  one single-flight respawn with a 30 s cooldown and at most 3 consecutive
  failed attempts (the budget resets after `/health` confirms a healthy
  recovery; unavailable notifications are coalesced into at most one probe per
  30 s interval); a failed recovery shows `mnemora: degraded` with one
  `Mnemora backend unavailable (backend log: <path>)` warning.
- `401 unauthorized`: the token configured in Pi differs from the backend's
  token (`MNEMORA_API_TOKEN` or `<data dir>/api-token`), or is missing on one
  side. `403 forbidden`: the request named a foreign tenant (the adapter never
  does; check custom clients).
- `404` from code tools: register the authorized project root in the backend
  first (`PUT /v1/projects/{project_id}/code` then `POST .../code/index`). A
  `404` on snapshot or memory get means the id is unknown or out of project
  scope.
- `no active session id`: the host `ctx.sessionManager.getSessionId()` is
  missing, empty, too long or secret-looking; actions that need a session
  (`mnemora_context snapshot`, `mnemora_memory submit_observation`) refuse
  instead of inventing an id.
- Tool and command errors keep detail-free text (`failed: <kind>`); server
  error bodies, URLs and tokens are never shown. Invalid input returns
  `invalid` for tools or a `usage: /mnemora:...` notice for commands with zero
  network calls; secret-looking inputs are refused locally before any network
  call. Server-derived text in command output, confirmations and tool results
  has terminal escape sequences stripped before display.
- `403 forbidden` from `/mnemora:apply`, `/mnemora:reject`,
  `/mnemora:delete-origin`, `/mnemora:undo` or `/mnemora:tier2`: the backend has
  a human credential configured and the Pi adapter intentionally neither reads it
  nor sends `X-Mnemora-Human`; the Pi human gate is the interactive
  confirmation, while credential-gated automation belongs to the CLI/web
  console.
- Extension not loaded in Pi: verify the local path resolves from the settings
  file or install from the repository root, and grant project trust for a
  project-local `.pi/settings.json`. Local packages are not installed or
  modified by Pi; the package declares no runtime dependencies.
- `test:e2e` prints one explicit message naming the interpreter path and how to
  create it (`cd backend && uv sync --frozen`) and skips locally when
  `backend/.venv/bin/python` (or the `MNEMORA_BACKEND_PYTHON` override) is
  missing or not executable. `MNEMORA_E2E_REQUIRE_BACKEND` set to `1`/`true`
  (case-insensitive) or a truthy `CI` (defined, non-empty and not `0`/`false`,
  case-insensitive) makes the suite fail with a clear error instead, so CI
  cannot pass with every test skipped while `CI=0`/`CI=false` keeps local skip
  behavior. The interpreter resolver shared with the web e2e lives in
  `tools/e2e/backend-python.ts`. The suite starts its own uvicorn child on a
  random loopback port with a temp database and always terminates it in
  `afterAll`.

## Manual real-session checklist

No Pi binary is installed in this development environment, so a human should
verify the following in a real Pi session:

1. Start the backend on loopback with a runtime token (or let
   `mnemora setup pi` create `<data dir>/api-token`, which the backend and
   adapter read when `MNEMORA_API_TOKEN` is unset) and export `MNEMORA_URL`,
   `MNEMORA_API_TOKEN` when not using the token file, and (optionally)
   `MNEMORA_PROJECT_ID` in the shell that launches `pi`.
2. Load the extension (`pi install ./integrations/pi-adapter` or
   `pi -e ./integrations/pi-adapter`) and confirm the footer reaches
   `mnemora: ok`; run `/mnemora:status` and confirm it reports `token: set` and
   never the token value.
3. Run a few tool calls (for example `read`, `write`, `edit` and one failing
   shell command) and `/mnemora:snapshot`: tool counts, failure counts and
   `modified_files` should reflect the calls, while no tool output or extra
   arguments appear in the capture tables (`GET /v1/capture/sessions/{id}/snapshot`
   and `GET /v1/capture/sessions`).
4. Trigger a manual compaction and confirm `compaction_count` increases once.
5. Use `mnemora_memory submit_observation` with a small non-secret note; confirm
   the notification shows the candidate id and `mnemora_memory get` reports
   `CANDIDATE`. It must not appear in default ACTIVE search until the Curator
   promotes it.
6. Use `mnemora_advisor evaluate`; confirm the created verdict notification and
   `/mnemora:pending` listing. Run `/mnemora:decide <id> accept <reason>` and
   confirm the interactive confirmation dialog describes the verdict and
   outcome; re-running the decision must record nothing new: it reports
   `already decided` while the verdict is still cached, or
   `verdict summary unavailable for <id>; decision cancelled` once the
   post-decision forced refresh has dropped it, with no second confirm or send.
   Create a pending proposal, confirm the footer shows `review N` and
   `/mnemora:review` lists it (including any evidence excerpt), then run
   `/mnemora:apply <id>` or `/mnemora:reject <id> <reason>` and confirm the dialog
   shows the sanitized summary and operations; after confirming, the footer count
   drops and `/mnemora:history <topic>` shows the ordered validity chain. Confirm
   `/mnemora:delete-origin <session-id> <reason...>` asks for interactive
   confirmation naming the session, the exact reason and the effect before
   deleting anything.
7. Stop the backend mid-session and confirm the footer becomes
   `mnemora: degraded` with one `Mnemora backend unavailable (backend log: <path>)`
   notification and no Pi error; restart it on the same database and confirm
   `Mnemora backend recovered` and queued events arrive without loss or duplicates.
8. Quit the session and confirm `SESSION_ENDED` is flushed within the shutdown
   deadline and the footer status clears; reload/resume the same session id and
   confirm new events use a fresh source and the snapshot shows all prior events
   with no duplicate keys.
9. Confirm ODD confirmation prompts, tool permissions and project files are
   unchanged, and that `MNEMORA_ADAPTER_MODE=off` shows `mnemora: off` once with
   no backend requests.

## Configuration

All configuration is read from the environment, except that the token falls
back to `<data dir>/api-token` only when `MNEMORA_API_TOKEN` is unset. The
adapter stores no coordination state; the files it creates are the spawned
backend's stdout/stderr log
`${XDG_STATE_HOME:-~/.local/state}/mnemora/mnemora-backend.log` (created if
needed, appended to, and truncated once before a spawn when larger than 1 MiB),
and the model selection and one-time disclosure files
`<XDG_CONFIG_HOME>/mnemora/models.json` and `<XDG_CONFIG_HOME>/mnemora/model-consent.json`
(written by `/mnemora:models` and the first `/mnemora:curate`, mode 0600, never
carrying provider keys), and the capture loss ledger
`<data dir>/loss-ledger.json` (counts only, mode 0600, written at session
shutdown only when at least one event was lost). All three files are written
atomically (a temp file in the same directory, flushed and renamed over the
target) and a corrupt file is reported instead of silently reset to empty.

| Variable                                  | Default                 | Notes                                                                                                 |
| ----------------------------------------- | ----------------------- | ----------------------------------------------------------------------------------------------------- |
| `MNEMORA_URL`                             | `http://127.0.0.1:8000` | Loopback or HTTPS remote; plain `http:` remote refused                                                |
| `MNEMORA_API_TOKEN`                       | unset                   | Env token wins; otherwise read `<data dir>/api-token`; at least 16 chars, no whitespace/control chars |
| `MNEMORA_PROJECT_ID`                      | Git root + short hash   | Explicit override; sanitized `[a-z0-9._-]`, max 64 chars, fallback `project`                          |
| `MNEMORA_PROJECT_ID_ALIASES`              | unset                   | Opt-in `legacy=new` map for the resolved id; stored data is never rewritten                           |
| `MNEMORA_ADAPTER_MODE`                    | `observer`              | `observer` or `off`; other values become `off`                                                        |
| `MNEMORA_ALLOW_REMOTE`                    | unset                   | `1` requires a valid token                                                                            |
| `MNEMORA_BATCH_SIZE`                      | `20`                    | Clamped to 1..100                                                                                     |
| `MNEMORA_QUEUE_SIZE`                      | `500`                   | Clamped to 50..5000                                                                                   |
| `MNEMORA_FLUSH_INTERVAL_MS`               | `2000`                  | Periodic flush interval; clamped to 250..30000                                                        |
| `MNEMORA_REQUEST_TIMEOUT_MS`              | `2000`                  | Clamped to 200..30000                                                                                 |
| `MNEMORA_SHUTDOWN_DEADLINE_MS`            | `1500`                  | Clamped to 100..5000                                                                                  |
| `MNEMORA_AUTOSTART`                       | `1`                     | `0` disables backend autostart                                                                        |
| `MNEMORA_AUTOSTART_IDLE_SECONDS`          | `300`                   | Idle timeout passed to spawned backend; clamped 10..86400                                             |
| `MNEMORA_BACKEND_PYTHON`                  | unset                   | Autostart interpreter override; wins over `PATH` discovery and the repo venv                          |
| `MNEMORA_ACTIVITY`                        | `normal`                | Activity verbosity: `off`, `quiet`, `normal` or `verbose`; any other value keeps `normal`             |
| `MNEMORA_ACTIVITY_FRAGMENT`               | enabled                 | `0` hides the saved-content fragment and shows only the id and the kind (when present)                |
| `MNEMORA_AUTO_INDEX`                      | `1`                     | `0` disables the autonomous code index: no root confirmation, no status check, no background sync     |
| `MNEMORA_AUTO_INDEX_DEBOUNCE_SECONDS`     | `20`                    | Quiet period that turns a burst of `FILE_CHANGED` events into one sync; clamped 1..3600               |
| `MNEMORA_AUTO_INDEX_MIN_INTERVAL_SECONDS` | `60`                    | Minimum interval between background syncs (bounded CPU/time); clamped 1..3600                         |
| `MNEMORA_FIRST_TURN`                      | unset (off)             | `1` enables the bounded first-turn signal injection at session start and after a compaction           |

The token is only ever sent in the `Authorization: Bearer` header. When
`MNEMORA_API_TOKEN` is set (including empty or whitespace), it is validated and an invalid value disables sending with `invalid-token`; only when it is unset does the adapter read the trimmed contents
of `<data dir>/api-token`; a missing, empty or unreadable file is ignored and
an invalid file token disables sending with `invalid-token`. Invalid
configuration disables sending with a typed `disabledReason` and never echoes
the rejected token. The tenant is never sent by the adapter; the server is
authoritative.

`MNEMORA_PROJECT_ID` is derived from the Git root plus an 8-hex-character hash
of the normalized `origin` remote URL (or the root path when there is no
remote; the absolute cwd path outside Git). The readable folder name is
reported as `project_name`. `MNEMORA_PROJECT_ID_ALIASES` accepts
comma/newline/semicolon-separated `from=to` entries; when the resolved id
matches `from`, `to` is used for new requests. Stored memories, code
registrations, capture events and verdicts under the old id are not rewritten.

### URL policy

Loopback hosts (`127.0.0.1`, `localhost`, `::1`) accept `http:` and `https:`.
Non-loopback hosts are refused unless `MNEMORA_ALLOW_REMOTE=1` and a valid
token is set, and they must use `https:`: a remote `http:` URL is refused with
`remote-requires-https` even when remote access and a token are configured
(S3, D7).

### Retryable statuses and cancellation

The client maps 408, 425, 429, 5xx and network/timeout failures to the typed
`unavailable` kind; 400/404/409/413/422 stay non-retryable. `Retry-After` is
honored on 408, 425, 429 and 503 in both the seconds and HTTP-date forms,
bounded to 30 s. A caller abort (passed as `{ signal }`) maps to the distinct
`aborted` kind, is never retried, and never counts toward the circuit breaker
failure threshold; pre-aborted calls return `aborted` without touching the
network. The flusher retries `unavailable` batches with backoff
(max of backoff and `Retry-After`) until the flush deadline or breaker open,
and drops only non-retryable batches with a sanitized reason.

## Development

From the repository root:

```sh
pnpm --filter @mnemora/pi-adapter typecheck
pnpm --filter @mnemora/pi-adapter lint
pnpm --filter @mnemora/pi-adapter test
pnpm --filter @mnemora/pi-adapter test:e2e   # skips locally when missing/not executable; fails when CI is truthy or MNEMORA_E2E_REQUIRE_BACKEND=1
```

The default `test` project excludes `test/e2e/`; the e2e project runs with
`MNEMORA_E2E_REQUIRE_BACKEND=1` in CI, where a missing or non-executable
interpreter fails the suite instead of skipping (`MNEMORA_E2E_REQUIRE_BACKEND`
is `1`/`true`, case-insensitive, or `CI` is truthy: defined, non-empty and not
`0`/`false`, case-insensitive; falsy CI values keep local skip behavior). It
honors `MNEMORA_BACKEND_PYTHON` as an override of the interpreter path (the
path must be executable), and starts the real FastAPI app via `backend/.venv/bin/python -m uvicorn` on a random 127.0.0.1 port
with a temporary database, drives the extension wiring with `FakeHost`, and
always kills the child process (SIGTERM then SIGKILL) and removes its own temp
directory. `make adapter-lint`, `make adapter-typecheck`, `make adapter-test`
and `make adapter-e2e` wrap the adapter commands.

Redaction rules are generated from `contracts/secret-rules.json` into
`backend/src/mnemora/security/secret_rules_generated.py` and
`integrations/pi-adapter/src/secret-rules.generated.ts` by
`tools/secret-catalog/generate.py`; run
`python tools/secret-catalog/generate.py --check` (wired into `make check` and
CI) to detect drift. Redaction parity vectors live in
`integrations/pi-adapter/test/fixtures/redaction-vectors.json`; the fixture's
`_how_to_regenerate` header describes how to rebuild them from the backend
redaction implementation.
