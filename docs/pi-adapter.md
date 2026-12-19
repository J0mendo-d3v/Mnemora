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
  auth, request timeout, response size cap and `Result` error mapping.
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
  "Widgets, Status, and Footer", "Session Events" and
  "tool_execution_start / tool_execution_update / tool_execution_end", plus the
  examples `status-line.ts`, `notify.ts`, `permission-gate.ts`,
  `protected-paths.ts` and `todo.ts`. Later units extend it additively.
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
  sink health snapshot and readiness probe, duplicate and bounded table
  handling and the shutdown flush.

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

- `ctx.ui.setStatus("mnemora", "mnemora: ok | degraded | off")`; the same value
  is never set twice in a row.
- Status is derived, never guessed once: after every enqueue and every flush
  outcome the adapter reads the cheap, network-free sink health snapshot
  (`CaptureSink.snapshot()`; `Flusher.snapshot().status`), combined with the
  last readiness probe result (`degraded` when either reports unhealthy).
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

### Retryable statuses

The client maps 408, 425, 429, 5xx and network/timeout failures to the typed
`unavailable` kind; 400/404/409/413/422 stay non-retryable. `Retry-After` is
honored on 408, 425, 429 and 503 in both the seconds and HTTP-date forms,
bounded to 30 s. The flusher retries `unavailable` batches with backoff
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
