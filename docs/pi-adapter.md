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
  deterministic bounded backoff and bounded drop-oldest FIFO queue.
- `src/sender.ts`: `Flusher` batching, retries, non-retryable batch drop,
  status/counters and shutdown `flush(deadlineMs)` with a hard deadline.

## Configuration

All configuration is read from the environment; nothing is stored.

| Variable                       | Default                 | Notes                                                     |
| ------------------------------ | ----------------------- | --------------------------------------------------------- |
| `MNEMORA_URL`                  | `http://127.0.0.1:8000` | Loopback only unless remote access is explicitly allowed  |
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
