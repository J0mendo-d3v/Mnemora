# Mnemora - Pi Adapter

The experimental Pi adapter is the pnpm workspace package
`integrations/pi-adapter` (`@mnemora/pi-adapter`). It observes Pi lifecycle
events and sends redacted metadata to the Mnemora capture journal, or reads
authorized context through the HTTP API. It never writes project files or
memory directly (S2, S3; D1, D2).

The Pi package manifest entry (`pi.extensions` pointing to `./src/extension.ts`)
is intentionally deferred to T5. Until then the package only carries the
`pi-package` keyword and the T2 modules below.

## Modules

- `src/config.ts`: environment-only configuration, bounds, URL policy and
  `describeConfig` (never prints the token).
- `src/redact.ts`: TypeScript port of capture redaction patterns plus
  `sanitizePath` and `looksLikeSecret`.
- `src/contracts.ts`: typed request/response contracts and small runtime
  response validators.
- `src/client.ts`: `MnemoraClient` over injected `fetch`/clock/timer with bearer
  auth, request timeout, response size cap and `Result` error mapping. Every
  request method accepts an optional `{ signal }` that is linked to the
  per-request `AbortController`: an abort cancels the in-flight request and
  returns error kind `aborted` (never retried and never counted as a breaker
  failure). Read endpoints cover memory search/get/ingest, code
  explore/search/callers/callees/impact, context build, advisor
  evaluate/verdicts/decision, capture sessions/snapshot and readiness. Code
  project registration (`PUT .../code`) is never exposed.
- `src/breaker.ts`, `src/backoff.ts`, `src/queue.ts`: circuit breaker,
  deterministic bounded backoff and bounded drop-oldest FIFO queue. The breaker
  owns the half-open probe: one probe at a time, released or auto-expired after
  `probeTimeoutMs` back to `open` with a fresh cool-down, and late results of an
  abandoned probe are ignored.
- `src/sender.ts`: `Flusher` batching, retries, non-retryable batch drop,
  status/counters and shutdown `flush(deadlineMs)` with a hard deadline. Every
  send attempt releases the breaker probe on all exit paths (success, failure,
  deadline abort, thrown error).
- `src/host.ts`: structural `PiHost`/`PiContext` mirror of the documented Pi
  Extension API subset (D1): `on`, `registerTool`, `registerCommand`, `ctx.ui`
  (`notify`, `setStatus`, `confirm`), `ctx.cwd`, `ctx.hasUI`, `ctx.mode`,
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
  `dynamic-tools.ts` and `todo.ts`. Optional renderers (`renderCall`/
  `renderResult`) are host TUI specific and deliberately not modelled.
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
  adapter source (`source()`).
- `src/format.ts`: output truncation (`truncateText`, 16 KiB UTF-8 on a
  character boundary plus the `[truncated: N bytes omitted; narrow the request]`
  pointer line), `clipText`, concise failure text, verdict and snapshot
  formatters.
- `src/pending.ts`: `PendingTracker`, the single owner of the pending Advisor
  verdict count (`advisorListVerdicts('PROPOSED', 100)`), its 10 s throttle
  window, `refresh({ force: true })` for post-mutation refreshes, a 2 s failure
  backoff that does not extend the stale window, in-flight coalescing with one
  follow-up refresh, a bounded verdict summary cache (ids, impact,
  intervention, 200-char recommendation), freshness checks and
  `footerStatusText`.
- `src/tools.ts` + `src/tools/`: `registerTools(host, deps)` registering the four
  grouped tools, plain JSON Schema parameter objects, input validation and
  action handlers (`memory`, `code`, `advisor`, `context`). Every action goes
  through the existing `MnemoraClient` `Result` API and never throws.
- `src/commands.ts`: `registerCommands(host, deps)` registering the four human
  commands.

## Lifecycle capture

Hooks used (all observer-only, notification handlers):

| Pi hook                  | Adapter behavior                                                                                                                                                                    |
| ------------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `session_start`          | Emits `SESSION_STARTED`, sets footer `mnemora: ok` when no status exists yet, launches a non-blocking `client.ready()` probe (result flips status to `ok`/`degraded`)               |
| `tool_execution_start`   | Records start time and the sanitized project-relative path arg (`read`, `write`, `edit`) in a bounded 10k table keyed by `toolCallId`                                               |
| `tool_execution_end`     | Single writer for tool events: `TOOL_EXECUTED` (`isError !== true`) or `TOOL_FAILED` (`isError === true`), plus `FILE_CHANGED` after a successful `write`/`edit` (observation only) |
| `session_before_compact` | Arms compaction de-duplication; emits nothing                                                                                                                                       |
| `session_compact`        | Emits `SESSION_COMPACTED` once per compaction; repeated events without a new `session_before_compact` are ignored                                                                   |
| `session_shutdown`       | Emits `SESSION_ENDED`, flushes within `MNEMORA_SHUTDOWN_DEADLINE_MS` (hard deadline, never throws) and clears the footer status                                                     |

Hooks NOT registered (observer mode, S5/D2): `before_agent_start`, `context`,
`context_with_system`, `tool_call`, `tool_result`, `message_*`, `turn_*`,
`agent_*` and every other event. The adapter never blocks a tool, never mutates
arguments, never rewrites output and never injects into the prompt; it does not
infer `TASK_COMPLETED`, test/build results or any other event type outside the
Phase 5 list.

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
  shutdown handler still clears the status line.

Footer status and notifications:

- `ctx.ui.setStatus("mnemora", "mnemora: ok | pending N | degraded | off")`; the
  same value is never set twice in a row. `pending N` replaces `ok` when the
  pending PROPOSED verdict count is greater than zero; `N` is the count from
  `advisorListVerdicts('PROPOSED', 100)` and becomes `99+` when the list is
  capped. `degraded` and `off` never show a pending count.
- Status is derived, never guessed once: after every enqueue and every flush
  outcome the adapter reads the cheap, network-free sink health snapshot
  (`CaptureSink.snapshot()`; `Flusher.snapshot().status`), combined with the
  last readiness probe result (`degraded` when either reports unhealthy).
- The pending count is refreshed non-blockingly at `session_start`, after a
  successful `mnemora_advisor evaluate` and after `/mnemora:decide`, and never
  blocks a hook, tool or command handler. `session_start` uses the throttled
  path (no more than once per 10 s); evaluate and decide use
  `refresh({ force: true })`, which bypasses the throttle and schedules exactly
  one follow-up refresh when a load is already in flight. Refresh failures keep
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
|                   | `callers`            | `symbol` <= 512 chars, `limit` 1..20 (`max_nodes`)                                                                                                    | `codeCallers(symbol, maxNodes)`                    |
|                   | `callees`            | `symbol` <= 512 chars, `limit` 1..20 (`max_nodes`)                                                                                                    | `codeCallees(symbol, maxNodes)`                    |
|                   | `impact`             | `symbol` <= 512 chars, `limit` 1..20 (`max_nodes`)                                                                                                    | `codeImpact(symbol, maxNodes)`                     |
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

### Memory candidate intake (`submit_observation`)

The action builds the full backend observation from a small input:
`project_id` from config, `actor: "agent"`, `harness: "pi"`, `session_id` from
`ctx.sessionManager.getSessionId()` (required; missing means
`failed: no active session id` with zero network calls),
`timestamp` from the injected clock as UTC, `event_type: "LEARNING_CANDIDATE"`,
`confidence` (default `MEDIUM`), `memory_type` (default `PROJECT_MEMORY`) and
`evidence_refs: [evidence_ref]`. The `idempotency_key` is the first 32 hex chars
of the SHA-256 of
`session_id + "\n" + memory_type + "\n" + confidence + "\n" + normalized content + "\n" + evidence_ref`
(NFKC, collapsed whitespace, trimmed), so distinct scope or confidence yields a
distinct key while repeated identical input stays deterministic.

Secret-looking content, evidence refs or queries (same patterns as
`looksLikeSecret`) are refused locally with `invalid input: ... looks like a
secret` (or `... looks like a secret and cannot be ingested`) and zero network
calls. On success the result reports the memory id,
its state (`CANDIDATE`) and whether it was a duplicate; a newly saved candidate
sends one `ui.notify`: `memory candidate saved: <id>` (never the content).
Duplicates do not notify.

## Commands

`registerCommands(host, deps)` registers four human commands (D5, D6). All
output goes through `ctx.ui.notify` and is bounded by the same 16 KiB
`truncateText` helper.

| Command                      | Behavior                                                                                                                                                                                                                                                                                       |
| ---------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `/mnemora:status`            | Mode, backend reachability via `client.ready()`, queue counters (`queued`, `inflight`, `dropped`), last error kind, current session id, adapter source string and `describeConfig` summary (`token: set                                                                                        | unset`; the token value is never printed, and URLs never carry credentials). In disabled mode no readiness call is made.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                             |
| `/mnemora:pending`           | Lists up to 10 `PROPOSED` verdicts (`advisorListVerdicts('PROPOSED', 10)`): id, impact, intervention level, created time and recommendation clipped to 200 characters. Prints `no pending verdicts` when empty.                                                                                |
| `/mnemora:decide <id> accept | reject [reason...]`                                                                                                                                                                                                                                                                            | Validates the verdict id, outcome and reason (<= 1,000 chars) before anything else. Requires `ctx.hasUI` and a positive `ctx.ui.confirm` whose message shows the verdict id, outcome and a fresh recommendation summary. When the cached verdict summary is older than 10 s or missing, the single verdict list is fetched through the forced pending path before confirming; if it cannot be fetched the command notifies `verdict summary unavailable for <id>; decision cancelled` and does not proceed. Without UI or on denial nothing is sent. Records the decision once (`advisorDecide`), reports `already decided` on `409`, and triggers a non-blocking forced pending refresh afterwards. |
| `/mnemora:snapshot`          | Fetches the session snapshot for the current session id (`getSnapshot`) and prints a compact summary: event counts, tool counts, tool failures, up to 10 modified files with the total, compactions and pending verdicts. Missing session id fails with `no session id` and zero client calls. |

### Decision authority is human-only

The Advisor decision endpoint is never exposed as an agent tool: the
`mnemora_advisor` tool only has `evaluate` and `verdicts`. Accepting or
rejecting a verdict requires the human command `/mnemora:decide`, interactive
`ctx.hasUI` and a positive `ctx.ui.confirm`; the adapter cannot approve its own
verdicts, and no ODD confirmation or workflow is changed (S2, S9, D5).

### UX messages

| Situation                               | Message                                                                      |
| --------------------------------------- | ---------------------------------------------------------------------------- |
| Footer healthy, no pending verdicts     | `mnemora: ok`                                                                |
| Footer healthy, pending verdicts        | `mnemora: pending N` (`N` = `99+` when capped)                               |
| Footer degraded / disabled              | `mnemora: degraded` / `mnemora: off` (unchanged)                             |
| Pending verdicts found at session start | `N pending verdict(s): /mnemora:pending` (once per session start)            |
| Advisor evaluate created a verdict      | `advisor verdict created: <id> (<impact>, <intervention>)`                   |
| Memory candidate saved                  | `memory candidate saved: <id>` (once per newly saved candidate, no content)  |
| Transition to/from `degraded`           | `Mnemora backend unavailable` / `Mnemora backend recovered` (once each)      |
| Decision on an already decided verdict  | `already decided` (with the verdict id)                                      |
| Decision summary cannot be fetched      | `verdict summary unavailable for <id>; decision cancelled` (no confirm/send) |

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
```

A code tool on an unregistered project reports:

```text
mnemora_code explore failed: not_found — register the project root in the backend first (or the symbol was not found)
```

## Configuration

All configuration is read from the environment; nothing is stored.

| Variable                       | Default                 | Notes                                                     |
| ------------------------------ | ----------------------- | --------------------------------------------------------- |
| `MNEMORA_URL`                  | `http://127.0.0.1:8000` | Loopback or HTTPS remote; plain `http:` remote refused    |
| `MNEMORA_API_TOKEN`            | unset                   | At least 16 chars, no whitespace/control chars            |
| `MNEMORA_PROJECT_ID`           | sanitized cwd basename  | Lowercase `[a-z0-9._-]`, max 64 chars, fallback `project` |
| `MNEMORA_ADAPTER_MODE`         | `observer`              | `observer` or `off`; other values become `off`            |
| `MNEMORA_ALLOW_REMOTE`         | unset                   | `1` requires a valid token                                |
| `MNEMORA_BATCH_SIZE`           | `20`                    | Clamped to 1..100                                         |
| `MNEMORA_QUEUE_SIZE`           | `500`                   | Clamped to 50..5000                                       |
| `MNEMORA_FLUSH_INTERVAL_MS`    | `2000`                  | Clamped to 250..30000                                     |
| `MNEMORA_REQUEST_TIMEOUT_MS`   | `2000`                  | Clamped to 200..30000                                     |
| `MNEMORA_SHUTDOWN_DEADLINE_MS` | `1500`                  | Clamped to 100..5000                                      |

The token is only ever sent in the `Authorization: Bearer` header. Invalid
configuration disables sending with a typed `disabledReason` and never echoes
the rejected token. The tenant is never sent by the adapter; the server is
authoritative.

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
```

Redaction parity vectors live in
`integrations/pi-adapter/test/fixtures/redaction-vectors.json`; the fixture's
`_how_to_regenerate` header describes how to rebuild them from the backend
redaction implementation.
