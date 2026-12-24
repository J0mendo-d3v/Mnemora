# Mnemora — Curator model (optional proposal drafter)

Every memory change in Mnemora is a reviewable proposal the person approves. Most
proposals do not need a language model at all: the deterministic rules (near-duplicate
and conflict detection, reflection, rationale comments) draft them today. The **curator
model** is an optional language model that can draft the same kind of proposals from the
memory under review and a few candidates it is compared with. It never applies anything:
its output is stored only as a pending proposal marked with its origin and the model
profile that produced it, and the deterministic rules stay the fallback whenever the model
is off, unconfirmed, blocked, unavailable or answers outside the fixed schema.

## Port and profile

`CuratorModel` (`backend/src/mnemora/curator/model.py`) is the harness-agnostic port:

- `get_profile()` returns the `CuratorModelProfile` that pins **provider**, **model**,
  **prompt version**, **temperature**, **max tokens** and the optional **reasoning
  effort**.
- `draft(request)` receives a `CuratorModelRequest` and returns a `CuratorModelResponse`.

`CuratorModelProfile.profile_id` is a deterministic sha256 over every field that can
change model output (length-prefixed UTF-8, the same construction the embedding profile
uses). Providers are identified by a stable id: the HTTP transport uses its endpoint URL,
and a harness-provided model uses its own provider identity. The profile never carries an
API key.

## The request stays bounded

`CuratorModelRequest` is exactly what may leave the machine:

- the memory under review, truncated to `MAX_CURATOR_MODEL_CONTENT_CHARS` (2000), with
  its id, type, kind and topic key;
- at most `MAX_CURATOR_MODEL_CANDIDATES` (5) related candidates, each with the same
  fields;
- at most `MAX_CURATOR_MODEL_EXCERPTS` (5) short excerpts, each capped at
  `MAX_CURATOR_MODEL_EXCERPT_CHARS` (500).

Never sent: the rest of the database, unrelated memories, code, or evidence beyond those
500-character excerpts. The request schema rejects the memory under review appearing
again as a candidate, duplicate candidates, empty or oversized excerpts, and a serialized
payload larger than `MAX_CURATOR_MODEL_REQUEST_CHARS` (16000).

## Safeguards

The default placement is a remote OpenAI-compatible service, so memory text leaves the
machine. Every safeguard below is enforced in code:

1. **Off unless configured.** With no endpoint configured the model is off and the
   deterministic rules run (`FALLBACK_MODEL_OFF`).
2. **Explicit one-time human confirmation.** Before the first call the person confirms
   once, naming the provider and model the text will be sent to and stating what leaves
   the machine: the memory under review, up to 5 candidates and up to 5 evidence excerpts of
   up to 500 characters each. It is stored outside the memory database (default
   `<data dir>/curator-model-consent.json`, override with
   `MNEMORA_CURATOR_MODEL_CONSENT_FILE`) with the digest of that disclosure, so a changed
   disclosure needs a new confirmation; an unreadable or malformed file means no
   confirmation exists (`FALLBACK_CONSENT_REQUIRED`).
3. **Secret filter before anything leaves.** The shared secret catalog scans every
   outbound text field (memory content, candidate content, excerpts, topic keys). A hit
   blocks the call; nothing is sent and nothing is retried (`FALLBACK_SECRET_BLOCKED`).
4. **Bounded in size and time, never retried.** Requests are capped in characters and
   in response tokens, and time out after `MNEMORA_CURATOR_MODEL_TIMEOUT_SECONDS`
   (default 30). A timeout, HTTP error or transport failure is reported once and falls
   back to the rules (`FALLBACK_MODEL_FAILED`); there is no silent retry.
5. **No telemetry.** The transport sends only the completion request; it sends no usage
   or telemetry calls.
6. **Fixed response schema.** The response must be one JSON object validating against
   `CuratorModelResponse` (`relations`, optional `kind` and `topic_key`, no unknown
   fields, no credential-like free text, relation ids limited to the candidates that
   were sent). Anything else is discarded (`FALLBACK_INVALID_RESPONSE`).
7. **Proposals only, never applied.** Each accepted relation is stored `PENDING`,
   Tier 3, with origin `reflect`, summary naming the model profile and an audit payload
   carrying `model_profile`. Nothing is merged, superseded, deprecated or deleted, even
   when Tier 2 auto-apply is enabled for the project. The person approves.
8. **Keys never persist.** The API key comes from `MNEMORA_CURATOR_MODEL_API_KEY` only;
   it is excluded from `repr`/`str` of the settings and is never written to the memory
   database, the repository or audit events.

## HTTP transport (remote by default, local optional)

`OpenAiCompatibleCuratorModel` (`backend/src/mnemora/curator/model_http.py`) speaks the
OpenAI-compatible `/chat/completions` protocol using `httpx`, capped by the transport
timeout. It is used for CLI and headless use; a local server (for example an
OpenAI-compatible server on `http://127.0.0.1:11434`) is the same transport pointed at
a local endpoint. Configuration (`backend/src/mnemora/config/curator_model.py`):

| Environment variable                    | Default                                 | Meaning                                 |
| --------------------------------------- | --------------------------------------- | --------------------------------------- |
| `MNEMORA_CURATOR_MODEL_ENDPOINT`        | unset (off)                             | http(s) chat-completions URL            |
| `MNEMORA_CURATOR_MODEL`                 | unset (off)                             | model name sent in the request          |
| `MNEMORA_CURATOR_MODEL_API_KEY`         | unset                                   | bearer token; never persisted or logged |
| `MNEMORA_CURATOR_MODEL_CONSENT_FILE`    | `<data dir>/curator-model-consent.json` | one-time confirmation store             |
| `MNEMORA_CURATOR_MODEL_TIMEOUT_SECONDS` | 30                                      | per-request timeout (max 300)           |
| `MNEMORA_CURATOR_MODEL_MAX_TOKENS`      | 512                                     | response token cap (max 4096)           |

Endpoint and model are set together or neither: setting only one is a configuration
error, and no endpoint means the model stays off. `build_curator_model(settings, consent=...)`
returns the transport only when both are configured.

## Drafting flow

`CuratorModelDrafter.draft_for_memory(tenant_id, project_id, memory_id, candidate_ids=None)`
(`backend/src/mnemora/curator/model_draft.py`) drafts for one memory:

1. The Curator resolves the memory and its related current candidates inside the
   requested tenant and project (another tenant's, project's or a deleted memory is
   rejected before any model call). Each candidate is already filtered by the
   deterministic relation triggers and by existing proposals for the same pair, so
   nothing unrelated and no duplicate pair is sent.
2. The drafter builds the bounded request, applies the secret filter and checks the
   confirmation.
3. It calls the model once, validates the response against the fixed schema and allowed
   candidates, and stores one pending proposal per accepted relation (`same` becomes a
   merge, `replaces` becomes a supersede, `different` drafts nothing).
4. Any block or failure falls back to the deterministic relation rules
   (`FALLBACK_MODEL_OFF`, `FALLBACK_NO_CANDIDATES`, `FALLBACK_REQUEST_TOO_LARGE`,
   `FALLBACK_SECRET_BLOCKED`, `FALLBACK_CONSENT_REQUIRED`, `FALLBACK_MODEL_FAILED`,
   `FALLBACK_INVALID_RESPONSE`).

## In-process fake model

`FakeCuratorModel` (`backend/src/mnemora/curator/model_fake.py`) is the deterministic
in-process model for tests. It records every `CuratorModelRequest` it receives and
returns a canned `CuratorModelResponse` or raises a given `CuratorModelError`. It has its
own `FAKE_CURATOR_MODEL_PROFILE` so tests can assert the profile id that a drafted
proposal carries, and it never touches the network.

## Out of scope in this part

The adapter-side model picker and its configuration, the curation evaluation set and the
model selection report are separate parts of the curator model work and are not described
here.
