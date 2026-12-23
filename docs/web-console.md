# Mnemora — Minimal Read-only Web Console (Phase 6)

The web app in `apps/web` is the minimal read-only console described by Phase 6
(S1, S2, D2). It is a Next.js App Router application made of React server
components. Pages render on the server and call the read-only console API and the
existing read/query endpoints through a server-only backend client. There are no
forms that write data, no server actions, no client-side state store and no 3D
view.

## Run

Start the backend on loopback (see the repository `README.md`) and then run the
web app:

```bash
pnpm --filter @mnemora/web dev
```

`dev` (`next dev -H 127.0.0.1`) and `start` (`next start -H 127.0.0.1`) bind
the loopback interface on port 3000 by default. The console reads its backend
configuration from the server environment:

| Variable               | Default                 | Notes                                                                                                                                                                               |
| ---------------------- | ----------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `MNEMORA_URL`          | `http://127.0.0.1:8000` | Loopback (`http:` or `https:`) or remote HTTPS; URLs with credentials are refused.                                                                                                  |
| `MNEMORA_API_TOKEN`    | unset                   | Required when the backend has a token (local generated token or configured); required for remote hosts. Sent only as `Authorization: Bearer`; falls back to `<data dir>/api-token`. |
| `MNEMORA_HUMAN_TOKEN`  | unset                   | Human credential for memory decisions. Read from the environment or `<data dir>/human-token` under the same rules; sent only as `X-Mnemora-Human`.                                  |
| `MNEMORA_ALLOW_REMOTE` | unset                   | Must be `1` to reach a non-loopback host.                                                                                                                                           |

`mnemora setup pi` creates `<data dir>/api-token` and `<data dir>/human-token`
(`0600`, never printed) when the corresponding environment variable and token
file are absent. The backend and the web console server client read both files
automatically; the Pi adapter reads only `api-token` and never holds the human
credential. To override the files with environment variables, export them without
printing:

```bash
export MNEMORA_API_TOKEN="$(cat ~/.local/share/mnemora/api-token)"
export MNEMORA_HUMAN_TOKEN="$(cat ~/.local/share/mnemora/human-token)"
```

Exposing the console beyond loopback requires its own authentication (the
console has no user login and uses the backend token on behalf of every
visitor): put it behind an authenticating HTTPS reverse proxy (SSO, mTLS or
HTTP Basic auth) before running with an explicit non-loopback bind, and add any
proxy hostname to the backend's `MNEMORA_ALLOWED_HOSTS`.

### URL policy

Loopback hosts (`127.0.0.1`, `localhost`, `::1`) accept `http:` and `https:`. A
non-loopback host is refused unless `MNEMORA_ALLOW_REMOTE=1`, a valid token is
set and the URL uses `https:`; remote plain `http:` is refused. This mirrors the
Pi adapter rule. Invalid configuration produces the degraded state with the
`config` reason kind and never echoes the URL or token.

## Screens

- `/` — dashboard: health and readiness, memory totals by state and type,
  capture sessions, pending Advisor verdicts and the latest integral evaluation
  summary (quality, time, consumption, failures).
- `/projects` — paginated known projects with per-project counters.
- `/projects/[id]` — code index state for one project: files, symbols, edges,
  languages, last indexed time, registration and freshness.
- `/memories` — paginated read-only memory list with `project`, `state` and
  `type` filters. A search box uses the existing `GET /v1/memory/search` endpoint
  and requires a project. That endpoint has no `type` parameter, so when a text
  query and a type filter are both set the console filters the returned hits by
  type on the server and shows a visible note explaining this. Invalid filter or
  pagination values are ignored or clamped safely. Rows link to the memory detail
  page.
- `/memories/[id]` — one memory inspected through the existing
  `GET /v1/memory/{memory_id}` endpoint with `project_id` in the query. Content
  is rendered as plain text, never as HTML.
- `/code` — code explore form (project and question) over the existing
  `POST /v1/projects/{project_id}/code/explore` read-only query endpoint. Results
  render as plain text and show a truncation notice when the response reports
  context-limit truncation.

Screens use Spanish interface text, semantic landmarks, headings, table
captions, labels, visible keyboard focus, `prefers-color-scheme` styling and
`prefers-reduced-motion` handling in one `globals.css` file. No CSS framework or
new runtime dependency is added.

## Pagination

List and search pages request one more row than the visible page size (`limit +
1`) whenever the endpoint allows it, and hide the `Siguiente` link when no extra
row came back. This avoids a `Siguiente` link that leads to an empty last page on
exact multiples of the page size. The backend caps the page size at 50 for
memories and search and 100 for projects; at that maximum the extra row cannot
be requested, so the console falls back to keeping the next link while a full
page is returned.

## Security model (D2)

- **Loopback bind by default.** Both `dev` and `start` pass `-H 127.0.0.1` to
  Next.js, so the console is not reachable from the local network without an
  explicit opt-in; an exposed deployment must add its own authentication
  because the console has none and forwards the backend token for every
  visitor.
- **Server-only backend access.** `src/server/backend.ts` reads `MNEMORA_URL`,
  `MNEMORA_API_TOKEN`, `MNEMORA_HUMAN_TOKEN`, `MNEMORA_ALLOW_REMOTE` and the
  local `<data dir>/api-token` and `<data dir>/human-token` files only on the
  server. No client component imports it, no server action exists and no token is
  exposed through `NEXT_PUBLIC_*`. A source-boundary test scans `src/` for client
  imports and environment-token references outside `src/server`.
- **Token handling.** The API token is placed only in the `Authorization: Bearer`
  header and the human credential only in the `X-Mnemora-Human` header of backend
  requests. They are read from the environment or the local `0600` files under the
  same validation rules, never logged, persisted, placed in URLs or included in
  rendered output or error text. Backend errors carry only a typed reason `kind`
  (`config`, `unavailable`, `timeout`, `oversize`, `schema`, `unauthorized`,
  `forbidden`, `not_found`, `invalid_request`, `server`, `http`). Unknown or
  unavailable backends render a clear `Backend no disponible` section with the
  reason kind only.
- **Failure logging.** Every backend failure emits one structured JSON line to
  `console.error` with `endpoint` (path only, no query values), `status`, `kind`,
  `issue_paths` (Zod issue paths only, no response values) and `duration_ms`.
  The tokens, `Authorization` and `X-Mnemora-Human` headers, query values and
  response bodies are never logged. The logger is injectable in `BackendClient`
  for tests.
- **Read-only behavior.** Requests use the shared GET helper with a 3 second
  timeout and a bounded response size (256 KiB). The only non-GET request is the
  existing read-only code explore query, which its backend contract exposes as
  `POST /v1/projects/{project_id}/code/explore`; no write endpoint, no
  `PUT`/`PATCH`/`DELETE` and no server action is used anywhere. A test asserts
  this boundary.
- **Validated responses.** Every JSON response body is parsed with Zod against
  the generated console and read contracts (`src/contracts/api.d.ts`). Invalid
  JSON, schema mismatches and oversized responses become typed errors instead of
  crashes. Response enum fields (memory states and types, confidence, language,
  freshness status, health/readiness status and reason, symbol, edge and
  reference kinds, resolution confidence/strategy and unresolved reasons) are
  parsed as strings so a new backend enum value never degrades the whole page;
  known values are documented with the schema and unknown values are displayed
  as-is. Query and path input filters still validate against the known state and
  type sets.
- **Safe rendering.** Memory content, summaries and code snippets are rendered
  as React text nodes/preformatted text, never with `dangerouslySetInnerHTML`.
  React escapes `<script>` content as plain text.
- **Error boundaries.** `src/app/error.tsx` renders a generic recovery boundary
  without echoing internal error text, `src/app/not-found.tsx` handles unknown
  routes and `src/app/loading.tsx` provides the loading state.

## Tests

```bash
pnpm --filter @mnemora/web test
pnpm --filter @mnemora/web typecheck
```

The suite covers the backend client (success, timeout, oversized response,
schema mismatch, tolerant parsing of unknown enum values, structured failure
logging without secrets, HTTP status mapping and token-safe error messages),
input parameter clamping and validation, every page with a fake client for
populated, empty and degraded states, pagination links and exact-multiple last
pages, type-filtered search notes, filter query handling and invalid input, XSS
escaping, no mutation requests and the server-only boundary. Evaluation reports and console API contracts are
documented in [`console.md`](console.md); the code explore API is documented in
[`code-intelligence.md`](code-intelligence.md).
