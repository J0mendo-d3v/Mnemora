# Security review (T5, S9, S8)

- **Date:** 2026-12-22
- **Branch / base:** `feat/mvp-closure`, reviewed at base commit `0e9597e` with the T5
  hardening changes in the working tree.
- **Scope:** MVP closure plan §§3.5 (verify permissions, secrets and limits),
  3.8 (secure default service configuration) and 4 (no known critical
  vulnerability without resolution or formal acceptance), spec 16.2/16.3 and
  7.6; Python and JavaScript dependency audit; tracked-file secrets scan; secure
  defaults review (bind address, token auth, body limits, CORS, error shaping,
  database/token permissions, log redaction); T4b open advisories recorded in
  `odd/tasks/mvp-closure.md`.

## Commands run and observed results

### Dependency audit

Python (locked dependency set exported from `backend/uv.lock`):

```bash
cd backend
uv export --frozen --all-extras --all-groups --no-hashes --no-emit-project \
  -o "$TMP/requirements.txt"
uvx pip-audit -r "$TMP/requirements.txt"
```

Observed: `exported 63 pins`; `No known vulnerabilities found`; exit `0`.
`uvx pip-audit --locked .` is not usable for this repository because pip-audit
reports `no lockfiles found in .` for `uv.lock` (exit `1`); the export above
audits the locked runtime, optional embedding and dev dependencies.

JavaScript workspace:

```bash
pnpm audit
pnpm audit --json
pnpm audit --recursive
```

Observed: `No known vulnerabilities found`; exit `0`. JSON metadata:
`19` dependencies, `249` devDependencies, `94` optionalDependencies, `333` total;
`info/low/moderate/high/critical` all `0`.

No vulnerable dependency required a fix or pin. No change was made to
`backend/uv.lock` or `pnpm-lock.yaml`.

### Secrets review

Tracked files only (`git ls-files`); no `.env`, private key, credential store,
`auth.json` or database file is tracked, and no such file was opened.

```bash
git ls-files | grep -Ei '(^|/)(.env|.*\.pem|.*\.key|id_rsa|id_ed25519|.*\.p12|.*\.pfx|auth\.json|\.npmrc|\.pypirc|credentials|secrets?)(\.|$|/)'
git grep -nI -E -- '-----BEGIN [A-Z ]*PRIVATE KEY|AKIA[0-9A-Z]{16}|sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|xox[baprs]-[A-Za-z0-9-]{10,}|eyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}'
git grep -nIi -E '(password|passwd|secret|api[_-]?key|access[_-]?token|auth[_-]?token)[[:space:]]*[:=][[:space:]]*[^[:space:]]{8,}'
git grep -nIi -E 'bearer[[:space:]]+[A-Za-z0-9._~+/-]{16,}'
```

Observed: filename scan returned no matches. Every pattern hit is a synthetic
fixture used to test redaction or rejection (`backend/tests/`,
`integrations/pi-adapter/test/fixtures/redaction-vectors.json`), such as
`fixture-secret-token`, `test-token-...`, `sk-abcdefghijklmnopqrstuvwx`, the
documented AWS example `AKIAIOSFODNN7EXAMPLE` and dummy PEM/JWT vector strings.
No real credential, token, private key or secret was found in tracked files.

### Repository verification

```bash
cd backend && uv run pytest
cd backend && uv run ruff check
cd backend && uv run ruff format --check
cd backend && uv run mypy
pnpm format:check
```

Observed on the final working tree:

- `cd backend && uv run pytest` — `1334 passed, 10 skipped, 1 warning in 143.77s`,
  exit `0`.
- `cd backend && uv run ruff check` — `All checks passed!`, exit `0`.
- `cd backend && uv run ruff format --check` — `351 files already formatted`,
  exit `0`.
- `cd backend && uv run mypy` — `Success: no issues found in 187 source files`,
  exit `0`.
- `pnpm format:check` — fails only on pre-existing, untouched
  `docs/embeddings.md`; every document touched by T5 (`docs/memory.md`,
  `docs/security-review.md`, `docs/retention.md`,
  `docs/code-intelligence.md`, `README.md`) passes
  `pnpm exec prettier --check` with exit `0`. No JavaScript/TypeScript source
  was changed, so workspace JS test/typecheck/lint suites were not required for
  T5.

Advisory closure note: `0013_memory_deletion.sql` is amended in place on this
branch only; any disposable development database that already applied the
previous 0013 checksum will fail migration checksum verification and must be
recreated per the migration error message.

### Mutation body-limit verification (T7 update to F3)

Verified on 2026-12-22 with real HTTP requests against a locally spawned
`python -m mnemora.serve --host 127.0.0.1 --port <free>` process using a
temporary SQLite database, captured by a temporary script outside the worktree
(no historical report or artifact was overwritten):

| Route                                       | Request body bytes | Observed result                           |
| ------------------------------------------- | -----------------: | ----------------------------------------- |
| `PUT /v1/projects/demo/code` (1700 ignores) |            578,120 | `200`, all 1,700 patterns accepted        |
| `POST /v1/memory/ingest`                    |            832,381 | `201`                                     |
| `POST /v1/projects/demo/code/explore`       |             22,429 | `200`                                     |
| `POST /v1/advisor/evaluate`                 |             26,548 | `200`                                     |
| `POST /v1/context/build`                    |             22,453 | `200`                                     |
| `PUT /v1/projects/proj-1/profile`           |                  2 | `200`                                     |
| `POST /v1/memory/{id}/promote`              |              1,582 | `200`                                     |
| `POST /v1/memory/{id}/mark-uncertain`       |              1,465 | `200`                                     |
| `POST /v1/memory/{id}/deprecate`            |              1,465 | `200`                                     |
| `POST /v1/memory/{id}/approvals`            |              1,155 | `201`                                     |
| `DELETE /v1/memory/{id}`                    |                206 | `200`                                     |
| `PUT /v1/projects/demo/code` (oversized)    |          1,048,577 | `413 {"detail":"request body too large"}` |

The payloads sit at the documented input maxima where one exists (1,000-char
reason, 128-char actor, 256-char evidence ref, 4,000-char advisor question,
2,000-char queries, 20 focus entries of 512 chars) and the code-index PUT
carries no file bodies. A regression test for the same shape is
`backend/tests/test_api_body_limit.py::test_unlisted_mutation_routes_accept_legitimate_payload_sizes`.

## Findings

| ID  | Severity | Finding                                                                                                                                                                           | Status   | Resolution / rationale                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                               |
| --- | -------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| F1  | Medium   | SQLite database, `-wal` and `-shm` files were created `0644` in a `0755` data directory, exposing memory content and audit/metadata to other local users.                         | fixed    | `infra/sqlite/connection.py` creates a new data directory `0700` and tightens the database plus WAL/SHM sidecars to `0600` on every open. Covered by `test_sqlite_connection.py` (new files and existing loose files).                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                               |
| F2  | Medium   | `mnemora.serve --host 0.0.0.0` (or any non-loopback host) started unauthenticated when `MNEMORA_API_TOKEN` was unset, despite docs saying token is required beyond loopback.      | fixed    | `serve.py` refuses a non-loopback bind without a configured token with exit `1` before binding or touching the database; loopback remains the default in `serve.py` and `cli.py`. Covered by `test_serve.py` (host classification and refusal before DB creation). Direct `uvicorn --host 127.0.0.1` remains loopback-only as documented.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                            |
| F3  | Medium   | Only `POST /v1/capture/events` had an ASGI body limit; other mutation routes (for example memory ingest with unbounded content) accepted arbitrarily large bodies.                | fixed    | `BodyLimitMiddleware` now enforces a 1 MiB default on `POST`/`PUT`/`PATCH`/`DELETE` before routing or authentication, keeping the 256 KiB capture batch limit. Covered by `test_api_body_limit.py` and existing capture body-limit tests. T7 live-request verification (2026-12-22) confirmed legitimate payloads under 1 MiB are accepted on the code-index PUT and all other unlisted mutation routes; see "Mutation body-limit verification" below.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                               |
| F4  | Low      | Loopback-only mode could be reached by a browser through DNS rebinding, the web console listened on every interface, and the installed default had no local token (R-X1, A2, A3). | fixed    | The API rejects any `Host` outside the configurable allowed-host list (`127.0.0.1`, `localhost`, `[::1]` by default; `MNEMORA_ALLOWED_HOSTS`) with `400 {"detail":"invalid host header"}`, rejects foreign or `null` `Origin` on `POST`/`PUT`/`PATCH`/`DELETE` with `403 {"detail":"origin not allowed"}` while requests without `Origin` stay allowed, and `mnemora setup pi` generates a local token at `<data dir>/api-token` (`0600` in a `0700` data directory, never printed) when neither `MNEMORA_API_TOKEN` nor that file exists; the backend, Pi adapter and web console read it automatically when `MNEMORA_API_TOKEN` is unset. `apps/web` `dev` and `start` now bind `127.0.0.1` (`next dev/start -H 127.0.0.1`). A manually started backend with no env token and no token file still logs one `api.unauthenticated` warning on loopback; non-loopback bind remains refused without a token (F2). Exposing either service requires the authentication described below. |
| F5  | Low      | Single shared bearer token has no per-user identity or roles; a delete audit row records the approver's `actor` as the actor with no separate executor (R1-001).                  | accepted | Single-token auth is the documented MVP model; `hmac.compare_digest` is used and foreign tenants are rejected. Delete audit and `MEMORY_DELETED` lineage record the approver as actor; documented in `docs/memory.md`, `docs/retention.md` and `docs/code-intelligence.md`. Per-user identity/roles are deferred to the Core.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        |
| F6  | Low      | No CORS middleware is installed.                                                                                                                                                  | accepted | Deny-by-default for cross-origin browser reads; no `Access-Control-Allow-Origin` header is emitted and the web console calls the backend server-side. Pinned by `test_api_auth.py::test_api_sends_no_permissive_cors_headers`.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| F7  | Low      | Error responses and logs can contain internals if not sanitized.                                                                                                                  | accepted | Unexpected failures return generic `500 {"detail": "internal error"}`; validation errors are shaped to field/message without input values; SQLite lock/busy returns generic `503` with `Retry-After`; request logs omit headers (`Authorization`), bodies and query text and truncate/neutralize route/method/project/tenant values (existing `test_api_errors.py` asserts the bearer token is absent from logs). Tracebacks may contain server paths and exception messages, so application logs are documented as sensitive.                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| F8  | Low      | T4b advisory R3-compat-test-weak: `test_delete_actor_only_compat_path_is_rejected_and_changes_nothing` accepted `TypeError` and proved nothing about the consent gate.            | fixed    | Rewritten as `test_delete_with_unknown_approval_triggers_consent_gate_and_changes_nothing`, asserting `MemoryConsentRequiredError` and no changes to rows, audit or approvals.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| F9  | Low      | T4b advisory R3-002: orphan migration test asserted rowid inequality and a loose `>= 12` bound.                                                                                   | fixed    | Test now asserts exact migration result (`latest_version == 13`, `latest_name == "memory_deletion"`) and identifies the surviving violation by primary key (`id = "orphan-item"`) through the reported rowid.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        |
| F10 | Low      | T4b advisory R3-001: schema did not enforce that a `delete` idempotency row has an approval.                                                                                      | fixed    | Migration `0013_memory_deletion.sql` (branch-only, not released) now has `CHECK (operation <> 'delete' OR approval_id IS NOT NULL)`; tests cover rejection of delete rows with `NULL` approval and acceptance of non-delete rows. Databases created on this branch with the previous 0013 checksum must be recreated per the migration error guidance.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                               |
| F11 | Low      | Deleting audit records `approval.actor` as actor and single-token model were undocumented (R1-001 / advisory 4d).                                                                 | fixed    | Documented in `docs/memory.md`, `docs/retention.md` and `docs/code-intelligence.md`.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                 |
| F12 | Low      | No automated dependency-audit or secrets-scan job in CI (R-X10); review was performed manually.                                                                                   | open     | Manual audit and secrets scan are clean for this candidate. CI now runs the secret-rule catalog drift check (`tools/secret-catalog/generate.py --check`); dependency-audit and secrets-scan jobs remain a post-MVP follow-up.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        |
| F13 | Info     | No Python or JavaScript dependency vulnerabilities in the locked sets; no tracked credentials; tokens come from the environment or an owner-only local token file.                | accepted | Recorded commands and outputs above; Python 63 locked pins and JavaScript 333 dependencies audited with zero advisories. Local generated tokens are owner-only `0600` files inside the `0700` data directory (F4) and are never tracked or printed; the backend, Pi adapter and web console read the local file when `MNEMORA_API_TOKEN` is unset.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |

No critical finding was identified. All in-scope code gaps (F1-F4) and T4b
advisories (F8-F11) are fixed with regression tests; remaining findings (F5-F7,
F12-F13) are documented accepted risks or process follow-ups.

## Human credential for memory decisions (T12, S5)

Deciding about memories is reserved to a person through a second local credential
that the Pi adapter does not hold. `mnemora setup pi` creates
`<data dir>/human-token` next to `api-token`, with mode `0600` inside the `0700`
data directory, without printing either token. Settings load it like the API
token: `MNEMORA_HUMAN_TOKEN` overrides the file, a set but blank value is a
configuration error with the same rule and wording as the API token, whitespace
or control characters and values shorter than 16 characters are rejected, and
comparison uses `hmac.compare_digest`.

When configured, the `X-Mnemora-Human` request header is required on proposal
apply, reject and undo, proposal Tier 2 configuration, memory promote,
mark-uncertain, deprecate, delete-approval, delete and delete by origin. A
missing header or a wrong value returns `403`
`{"detail": "human action requires the human credential"}` and changes nothing;
the API bearer token alone never suffices on those routes. All other routes keep
the normal bearer authorization. Older installations without a human credential
keep the previous behavior and `GET /ready` reports
`human_credential: "not configured"` so the gap is visible. The web console
server client reads `human-token` under the same rules as its API token and sends
`X-Mnemora-Human`; the Pi adapter neither reads `human-token` nor sends the
header, and a regression test asserts that boundary.

## Exposing the API or web console with authentication

Both services are loopback-only by default. `mnemora serve` binds
`127.0.0.1:8000`, `apps/web` `dev` and `start` run `next dev/start -H 127.0.0.1`,
and the API only accepts loopback `Host` names unless `MNEMORA_ALLOWED_HOSTS`
explicitly adds more.

- **Backend beyond loopback:** set a token (`MNEMORA_API_TOKEN`, or let
  `mnemora setup pi` create `<data dir>/api-token` with mode `0600`; the
  backend, Pi adapter and web console read that file when `MNEMORA_API_TOKEN`
  is unset) before binding a non-loopback `--host`. Non-loopback
  bind without a token is refused before the socket or database is touched. If
  a reverse proxy or tunnel is used, add its hostname to `MNEMORA_ALLOWED_HOSTS`
  and keep the bearer token required on every `/v1` route; `/health` and
  `/diagnostics` stay open. Configure `MNEMORA_HUMAN_TOKEN` or keep the `0600`
  `<data dir>/human-token` file so human-only memory actions require
  `X-Mnemora-Human`; without it the readiness response reports
  `human_credential: "not configured"` and the API token alone still suffices.
- **Web console beyond loopback:** the console has no user authentication of its
  own and uses the server-side backend tokens for every visitor. Do not publish
  it directly. Run it behind an authenticating reverse proxy (SSO, mTLS or at
  minimum HTTP Basic auth over HTTPS) and only then start it with an explicit
  non-loopback bind such as `pnpm --filter @mnemora/web -- next start -H 0.0.0.0`.
  Keep `MNEMORA_API_TOKEN` and `MNEMORA_HUMAN_TOKEN` (or the `0600` token files
  the console reads when the variables are unset, exported from a secret manager
  when needed, never `NEXT_PUBLIC_*`) on the server side, and keep the backend
  host allowlist limited to the proxy host names that are actually needed.
