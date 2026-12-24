"""S6 secret-catalog acceptance tests across ingestion, scrub and capture."""

from __future__ import annotations

import time
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from memory_api_support import connection, counts, payload
from mnemora.api import create_app
from mnemora.capture.redaction import redact_text as capture_redact_text
from mnemora.config.settings import Settings
from mnemora.context_engine.scrub import scrub_text
from mnemora.ingestion.sanitization import contains_secret_like

MARKER = "[REDACTED]"


def _join(*parts: str) -> str:
    return "".join(parts)


def _wide(text: str) -> str:
    return "".join(chr(ord(char) + 0xFEE0) if 0x21 <= ord(char) <= 0x7E else char for char in text)


_DB_PASSWORD = _join("DB_", "PASSWORD=", "hunter2hunter2")
_AWS_SECRET_VALUE = _join("wJalrXUtnFEMI/", "K7MDENG/", "bPxRfiCYEXAMPLEKEY")
_AWS_SECRET_KEY = _join("AWS_", "SECRET_ACCESS_KEY=", _AWS_SECRET_VALUE)
_JSON_PASSWORD = _join('{"', "password", '": "', "hunter2hunter2", '"}')
_POSTGRES_URL = _join("postgres://", "usuario", ":", "clave", "@host")
_REDIS_URL = _join("redis://", "admin", ":", "s3cr3tpass", "@cache.local")
_GITHUB_PAT = _join("github_pat_", "11ABCDEFG0123456789_", "abcdefghijklmnopqrstuvwxyz")
_GITLAB_PAT = _join("glpat-", "abcdefghijklmnopqrstuv")
_GOOGLE_KEY = _join("AIza", "SyA1234567890abcdefghijklmnopqrstu")
_TOKEN_ASSIGNMENT = _join("service ", "token=", "supersecretvalue")
_SPANISH_PASSWORD = _join("contraseña: ", "supersecretvalue")
_WIDE_AWS_KEY = _wide(_join("AKIA", "IOSFODNN7EXAMPLE"))

S6_CASES: tuple[tuple[str, str, str], ...] = (
    ("db-password", _join("config ", _DB_PASSWORD), "hunter2hunter2"),
    ("aws-secret-access-key", _join("config ", _AWS_SECRET_KEY), _AWS_SECRET_VALUE),
    ("json-password", _JSON_PASSWORD, "hunter2hunter2"),
    ("postgres-url", _POSTGRES_URL, "clave"),
    ("redis-url", _REDIS_URL, "s3cr3tpass"),
    ("github-pat", _GITHUB_PAT, "abcdefghijklmnop"),
    ("gitlab-pat", _GITLAB_PAT, "abcdefghijklmnopqrstuv"),
    ("google-api-key", _GOOGLE_KEY, "SyA1234567890abcdefghijklmnopqrstu"),
    ("token-assignment", _TOKEN_ASSIGNMENT, "supersecretvalue"),
    ("spanish-password", _SPANISH_PASSWORD, "supersecretvalue"),
    ("wide-aws-key", _join("leak ", _WIDE_AWS_KEY, " done"), _WIDE_AWS_KEY),
    ("password-comma-include", _join("config ", "password=", "a,bcdefgh"), "a,bcdef"),
    ("password-comma-suffix", _join("config ", "password=abcd,efgh"), "efgh"),
    ("password-escaped-quote", _join("config ", 'password="abcd\\"efgh"'), "efgh"),
    ("decomposed-spanish", _join("contrase", "n\u0303", "a: ", "supersecretvalue"), "supersecret"),
)


@pytest.fixture
def client(tmp_settings: Settings) -> Iterator[TestClient]:
    app = create_app(tmp_settings)
    with TestClient(app, base_url="http://127.0.0.1") as test_client:
        yield test_client


def _version_contents(tmp_settings: Settings) -> list[tuple[str, str]]:
    with connection(tmp_settings) as conn:
        rows = conn.execute(
            "SELECT content, content_hash FROM memory_versions ORDER BY id"
        ).fetchall()
    return [(str(row["content"]), str(row["content_hash"])) for row in rows]


@pytest.mark.parametrize(("name", "text", "fragment"), S6_CASES, ids=[case[0] for case in S6_CASES])
def test_http_ingest_rejects_s6_secret_forms_and_leaves_data_unchanged(
    client: TestClient,
    tmp_settings: Settings,
    name: str,
    text: str,
    fragment: str,
) -> None:
    del name
    created = client.post("/v1/memory/ingest", json=payload())
    assert created.status_code == 201, created.text
    before_counts = counts(tmp_settings)
    before_versions = _version_contents(tmp_settings)

    response = client.post(
        "/v1/memory/ingest",
        json=payload(content=text, idempotency_key="key-s6"),
    )

    assert response.status_code == 422, response.text
    assert response.json() == {"detail": "content looks like a secret and cannot be ingested"}
    assert counts(tmp_settings) == before_counts
    assert _version_contents(tmp_settings) == before_versions
    assert fragment not in str(before_versions)


@pytest.mark.parametrize(
    ("field", "overrides"),
    [
        ("actor", {"actor": _join("dev ", _DB_PASSWORD)}),
        ("session_id", {"session_id": _join("sess-", _TOKEN_ASSIGNMENT)}),
        ("harness", {"harness": _join("pi-", _AWS_SECRET_KEY)}),
        ("idempotency_key", {"idempotency_key": _join("key-", _DB_PASSWORD)}),
        ("artifact_ref", {"artifact_ref": _join("artifact-", _DB_PASSWORD)}),
        (
            "evidence_refs",
            {"evidence_refs": ["artifact-1", _join("evidence-", _POSTGRES_URL)]},
        ),
    ],
)
def test_http_ingest_scans_every_free_text_field(
    client: TestClient,
    tmp_settings: Settings,
    field: str,
    overrides: dict[str, object],
) -> None:
    del field
    created = client.post("/v1/memory/ingest", json=payload())
    assert created.status_code == 201, created.text
    before_counts = counts(tmp_settings)
    before_versions = _version_contents(tmp_settings)

    response = client.post(
        "/v1/memory/ingest",
        json=payload(**overrides),
    )

    assert response.status_code == 422, response.text
    assert response.json() == {"detail": "content looks like a secret and cannot be ingested"}
    assert counts(tmp_settings) == before_counts
    assert _version_contents(tmp_settings) == before_versions


def _audit_count(tmp_settings: Settings) -> int:
    with connection(tmp_settings) as conn:
        row = conn.execute("SELECT COUNT(*) FROM audit_events").fetchone()
    assert row is not None
    return int(row[0])


def _event_count(tmp_settings: Settings) -> int:
    with connection(tmp_settings) as conn:
        row = conn.execute("SELECT COUNT(*) FROM memory_events").fetchone()
    assert row is not None
    return int(row[0])


def _memory_state(tmp_settings: Settings, memory_id: str) -> str:
    with connection(tmp_settings) as conn:
        row = conn.execute("SELECT state FROM memory_items WHERE id = ?", (memory_id,)).fetchone()
    assert row is not None
    return str(row["state"])


def _seed_memory(client: TestClient) -> str:
    response = client.post("/v1/memory/ingest", json=payload())
    assert response.status_code == 201, response.text
    return str(response.json()["memory_id"])


@pytest.mark.parametrize("action", ["promote", "mark-uncertain", "deprecate", "approvals"])
def test_maintenance_reason_with_secret_is_rejected_before_audit(
    client: TestClient,
    tmp_settings: Settings,
    action: str,
) -> None:
    memory_id = _seed_memory(client)
    before_counts = counts(tmp_settings)
    before_audit = _audit_count(tmp_settings)
    before_events = _event_count(tmp_settings)
    if action == "approvals":
        url = f"/v1/memory/{memory_id}/approvals"
        body: dict[str, object] = {
            "actor": "reviewer",
            "reason": _join("cleanup ", _DB_PASSWORD),
        }
    else:
        url = f"/v1/memory/{memory_id}/{action}"
        body = {
            "actor": "reviewer",
            "reason": _join("cleanup ", _DB_PASSWORD),
            "idempotency_key": f"key-{action}",
        }

    response = client.post(url, params={"project_id": "proj-1"}, json=body)

    assert response.status_code == 422, response.text
    assert _audit_count(tmp_settings) == before_audit
    assert _event_count(tmp_settings) == before_events
    assert counts(tmp_settings) == before_counts
    assert _memory_state(tmp_settings, memory_id) == "CANDIDATE"


@pytest.mark.parametrize(
    "body",
    [
        {"actor": _join("reviewer ", _DB_PASSWORD), "reason": "ok", "idempotency_key": "k-a"},
        {"actor": "reviewer", "reason": "ok", "idempotency_key": _join("key-", _DB_PASSWORD)},
        {
            "actor": "reviewer",
            "reason": "ok",
            "evidence_ref": _join("artifact-", _DB_PASSWORD),
            "idempotency_key": "k-e",
        },
    ],
)
def test_maintenance_other_free_text_fields_with_secret_are_rejected(
    client: TestClient,
    tmp_settings: Settings,
    body: dict[str, object],
) -> None:
    memory_id = _seed_memory(client)
    before_audit = _audit_count(tmp_settings)
    before_events = _event_count(tmp_settings)

    response = client.post(
        f"/v1/memory/{memory_id}/promote",
        params={"project_id": "proj-1"},
        json=body,
    )

    assert response.status_code == 422, response.text
    assert _audit_count(tmp_settings) == before_audit
    assert _event_count(tmp_settings) == before_events
    assert _memory_state(tmp_settings, memory_id) == "CANDIDATE"


@pytest.mark.parametrize(("name", "text", "fragment"), S6_CASES, ids=[case[0] for case in S6_CASES])
def test_capture_and_context_scrub_redact_every_s6_secret_form(
    name: str,
    text: str,
    fragment: str,
) -> None:
    capture = capture_redact_text(text)
    scrub = scrub_text(text)

    for result in (capture, scrub):
        assert result.redactions == 1, name
        assert MARKER in result.text, name
        assert fragment not in result.text, name
    assert contains_secret_like(text)


def test_wide_and_compatibility_unicode_secret_is_redacted_after_nfkc() -> None:
    text = _join("leak ", _WIDE_AWS_KEY, " done")

    capture = capture_redact_text(text)
    scrub = scrub_text(text)

    assert capture.text == f"leak {MARKER} done"
    assert scrub.text == f"leak {MARKER} done"
    assert capture.redactions == 1
    assert scrub.redactions == 1
    assert _WIDE_AWS_KEY not in capture.text
    assert _WIDE_AWS_KEY not in scrub.text


def test_spanish_equals_password_is_detected_and_redacted() -> None:
    text = _join("contraseña=", "secretvalue")

    assert contains_secret_like(text)
    capture = capture_redact_text(text)
    scrub = scrub_text(text)
    assert capture.text == MARKER
    assert scrub.text == MARKER
    assert capture.redactions == 1
    assert scrub.redactions == 1


def test_long_adversarial_input_does_not_catastrophically_backtrack() -> None:
    started = time.monotonic()
    for adversarial in (
        ("a" * 50_000) + "=",
        "a" * 50_000,
        "token" * 10_000,
        "ñ" * 50_000,
        "Ñ" * 50_000,
        ("ñ" * 25_000) + "=",
        "tokeñ" * 10_000,
    ):
        assert contains_secret_like(adversarial) is False
        capture = capture_redact_text(adversarial)
        scrub = scrub_text(adversarial)
        assert capture.redactions == 0
        assert capture.text == adversarial
        assert scrub.redactions == 0
        assert scrub.text == adversarial
    elapsed = time.monotonic() - started
    assert elapsed < 5.0
