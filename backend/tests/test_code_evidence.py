"""HTTP tests for the portable evidence token and its validation endpoint (S6)."""

from __future__ import annotations

import base64
import hashlib
import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from code_api_support import CODE_TABLES, register_and_index, table_snapshot
from mnemora.api import create_app
from mnemora.config.settings import Settings

SOLO_SHA = "05f52027b013baf7a17e8161814e06ff025431e4bd1671fefa178bfe2f7def15"
SOLO_EDITED_SHA = "4883a086de5c9ca2078b10571dadc9b8ae1c1c0ba32aa752c67858d2f74b15fc"
SOLO_TOKEN = (
    "mnev1.eyJlbmRfbGluZSI6MiwicGF0aCI6InBrZy9zb2xvLnB5IiwicHJvamVjdF9pZCI6"
    "InNvbG8iLCJzaGEyNTYiOiIwNWY1MjAyN2IwMTNiYWY3YTE3ZTgxNjE4MTRlMDZmZjAyNTQzMWU0"
    "YmQxNjcxZmVmYTE3OGJmZTJmN2RlZjE1Iiwic3RhcnRfbGluZSI6MX0.ac61da95f2b51122"
)
TWIN_SOLO_TOKEN = (
    "mnev1.eyJlbmRfbGluZSI6MiwicGF0aCI6InBrZy9zb2xvLnB5IiwicHJvamVjdF9pZCI6"
    "InR3aW4iLCJzaGEyNTYiOiIwNWY1MjAyN2IwMTNiYWY3YTE3ZTgxNjE4MTRlMDZmZjAyNTQzMWU0"
    "YmQxNjcxZmVmYTE3OGJmZTJmN2RlZjE1Iiwic3RhcnRfbGluZSI6MX0.038dc6fbc656068e"
)
OTHER_PROJECT_TOKEN = (
    "mnev1.eyJlbmRfbGluZSI6MiwicGF0aCI6InBrZy9zb2xvLnB5IiwicHJvamVjdF9pZCI6"
    "Im90aGVyIiwic2hhMjU2IjoiMDVmNTIwMjdiMDEzYmFmN2ExN2U4MTYxODE0ZTA2ZmYwMjU0MzFl"
    "NGJkMTY3MWZlZmExNzhiZmUyZjdkZWYxNSIsInN0YXJ0X2xpbmUiOjF9.d6101b439f7ba14c"
)
TRAVERSAL_TOKEN = (
    "mnev1.eyJlbmRfbGluZSI6MSwicGF0aCI6Ii4uL291dHNpZGUucHkiLCJwcm9qZWN0X2lkIjoi"
    "c29sbyIsInNoYTI1NiI6IjA1ZjUyMDI3YjAxM2JhZjdhMTdlODE2MTgxNGUwNmZmMDI1NDMxZTRi"
    "ZDE2NzFmZWZhMTc4YmZlMmY3ZGVmMTUiLCJzdGFydF9saW5lIjoxfQ.5f08251bde81c7c3"
)
ABSOLUTE_TOKEN = (
    "mnev1.eyJlbmRfbGluZSI6MSwicGF0aCI6Ii9ldGMvcGFzc3dkIiwicHJvamVjdF9pZCI6InNv"
    "bG8iLCJzaGEyNTYiOiIwNWY1MjAyN2IwMTNiYWY3YTE3ZTgxNjE4MTRlMDZmZjAyNTQzMWU0YmQx"
    "NjcxZmVmYTE3OGJmZTJmN2RlZjE1Iiwic3RhcnRfbGluZSI6MX0.05115557847467b9"
)
RANGE_TOKEN = (
    "mnev1.eyJlbmRfbGluZSI6OTksInBhdGgiOiJwa2cvc29sby5weSIsInByb2plY3RfaWQiOiJz"
    "b2xvIiwic2hhMjU2IjoiMDVmNTIwMjdiMDEzYmFmN2ExN2U4MTYxODE0ZTA2ZmYwMjU0MzFlNGJk"
    "MTY3MWZlZmExNzhiZmUyZjdkZWYxNSIsInN0YXJ0X2xpbmUiOjF9.c068b4b0d499c89c"
)
ZERO_TOKEN = (
    "mnev1.eyJlbmRfbGluZSI6MiwicGF0aCI6InBrZy9zb2xvLnB5IiwicHJvamVjdF9pZCI6InNv"
    "bG8iLCJzaGEyNTYiOiIwNWY1MjAyN2IwMTNiYWY3YTE3ZTgxNjE4MTRlMDZmZjAyNTQzMWU0YmQx"
    "NjcxZmVmYTE3OGJmZTJmN2RlZjE1Iiwic3RhcnRfbGluZSI6MH0.826b811c3b6dd4be"
)
INVERTED_TOKEN = (
    "mnev1.eyJlbmRfbGluZSI6MSwicGF0aCI6InBrZy9zb2xvLnB5IiwicHJvamVjdF9pZCI6InNv"
    "bG8iLCJzaGEyNTYiOiIwNWY1MjAyN2IwMTNiYWY3YTE3ZTgxNjE4MTRlMDZmZjAyNTQzMWU0YmQx"
    "NjcxZmVmYTE3OGJmZTJmN2RlZjE1Iiwic3RhcnRfbGluZSI6Mn0.8d1c4b651c021d39"
)
ABSENT_TOKEN = (
    "mnev1.eyJlbmRfbGluZSI6MSwicGF0aCI6InBrZy9hYnNlbnQucHkiLCJwcm9qZWN0X2lkIjoi"
    "c29sbyIsInNoYTI1NiI6IjA1ZjUyMDI3YjAxM2JhZjdhMTdlODE2MTgxNGUwNmZmMDI1NDMxZTRi"
    "ZDE2NzFmZWZhMTc4YmZlMmY3ZGVmMTUiLCJzdGFydF9saW5lIjoxfQ.68123ce208bae289"
)


@pytest.fixture
def client(tmp_settings: Settings) -> Iterator[TestClient]:
    app = create_app(tmp_settings)
    with TestClient(app, base_url="http://127.0.0.1") as test_client:
        yield test_client


def _write_solo(root: Path) -> None:
    (root / "pkg").mkdir(parents=True, exist_ok=True)
    (root / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (root / "pkg" / "solo.py").write_text(
        "def solo_marker() -> int:\n    return 1\n",
        encoding="utf-8",
    )


def _craft_token(
    project_id: str,
    path: str,
    start_line: int,
    end_line: int,
    sha256: str,
) -> str:
    """Build a token in the documented format with an independent checksum."""
    payload = {
        "project_id": project_id,
        "path": path,
        "start_line": start_line,
        "end_line": end_line,
        "sha256": sha256,
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(
        "utf-8"
    )
    encoded = base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")
    digest = hashlib.sha256()
    for field in ("mnev1", project_id, path, str(start_line), str(end_line), sha256):
        data = field.encode("utf-8")
        digest.update(len(data).to_bytes(8, "big"))
        digest.update(data)
    return f"mnev1.{encoded}.{digest.hexdigest()[:16]}"


def _rejection(reason: str, *, current_sha256: str | None = None) -> dict[str, Any]:
    return {
        "valid": False,
        "reason": reason,
        "project_id": None,
        "path": None,
        "start_line": None,
        "end_line": None,
        "current_sha256": current_sha256,
    }


def _validate(
    client: TestClient,
    project_id: str,
    token: str,
    *,
    tenant_id: str | None = None,
) -> dict[str, Any]:
    params = {} if tenant_id is None else {"tenant_id": tenant_id}
    response = client.post(
        f"/v1/projects/{project_id}/code/evidence/validate",
        params=params,
        json={"token": token},
    )
    assert response.status_code == 200, response.text
    return dict(response.json())


def _solo_project(
    client: TestClient, tmp_settings: Settings, *, project_id: str = "solo", name: str | None = None
) -> Path:
    root = tmp_settings.database_path.parent / (name or f"evidence-{project_id}")
    _write_solo(root)
    register_and_index(client, project_id=project_id, root=root, languages=["python"])
    return root


def test_guide_item_carries_exact_token_without_file_contents(
    client: TestClient, tmp_settings: Settings
) -> None:
    _solo_project(client, tmp_settings)
    guide = client.post(
        "/v1/projects/solo/code/guide",
        json={"intent": "solo_marker", "max_bytes": 4000},
    )
    assert guide.status_code == 200, guide.text
    body = guide.json()
    assert body["primary"] == {
        "qualified_name": "pkg.solo.solo_marker",
        "kind": "function",
        "file_path": "pkg/solo.py",
        "start_line": 1,
        "end_line": 2,
        "read_hint": "pkg/solo.py:1-2",
        "evidence_token": SOLO_TOKEN,
        "callers": [],
        "tests": [],
    }
    assert len(SOLO_TOKEN) <= 1024
    assert body["text"] == (
        "freshness: SYNCED\n"
        "1. pkg.solo.solo_marker [function] read pkg/solo.py:1-2\n"
        f"evidence: {SOLO_TOKEN}"
    )

    version, encoded, checksum = SOLO_TOKEN.split(".")
    assert version == "mnev1"
    assert len(checksum) == 16
    payload = json.loads(base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)))
    assert payload == {
        "project_id": "solo",
        "path": "pkg/solo.py",
        "start_line": 1,
        "end_line": 2,
        "sha256": SOLO_SHA,
    }
    assert "return 1" not in SOLO_TOKEN
    assert "return 1" not in guide.text


def test_validate_accepts_exact_token_and_returns_current_coordinates(
    client: TestClient, tmp_settings: Settings
) -> None:
    _solo_project(client, tmp_settings)
    response = client.post(
        "/v1/projects/solo/code/evidence/validate",
        json={"token": SOLO_TOKEN},
    )
    assert response.status_code == 200, response.text
    assert response.json() == {
        "valid": True,
        "reason": None,
        "project_id": "solo",
        "path": "pkg/solo.py",
        "start_line": 1,
        "end_line": 2,
        "current_sha256": SOLO_SHA,
    }
    assert "return 1" not in response.text


def test_validate_rejects_malformed_and_tampered_tokens(
    client: TestClient, tmp_settings: Settings
) -> None:
    _solo_project(client, tmp_settings)
    version, encoded, checksum = SOLO_TOKEN.split(".")
    decoded = json.loads(base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)))
    tampered = dict(decoded)
    tampered["end_line"] = 1
    tampered_raw = json.dumps(
        tampered, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    tampered_payload = base64.urlsafe_b64encode(tampered_raw).rstrip(b"=").decode("ascii")
    tampered_path = dict(decoded)
    tampered_path["path"] = "../outside.py"
    tampered_path_raw = json.dumps(
        tampered_path, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    tampered_path_payload = base64.urlsafe_b64encode(tampered_path_raw).rstrip(b"=").decode("ascii")
    extra_field = dict(decoded)
    extra_field["extra"] = "x"
    extra_field_raw = json.dumps(
        extra_field, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    extra_field_payload = base64.urlsafe_b64encode(extra_field_raw).rstrip(b"=").decode("ascii")
    valid_checksum = _craft_token("solo", "pkg/solo.py", 1, 2, SOLO_SHA).split(".")[2]
    flipped = ("0" if checksum[0] != "0" else "1") + checksum[1:]
    malformed_tokens = [
        "not-a-token",
        f"mnev2.{encoded}.{checksum}",
        f"{version}.{encoded}",
        f"{version}.{encoded}.{flipped}",
        f"{version}.{tampered_payload}.{checksum}",
        f"{version}.{tampered_path_payload}.{checksum}",
        f"{version}.{extra_field_payload}.{valid_checksum}",
        f"{version}.***.{checksum}",
        f"{version}.{encoded}.{checksum}0",
        "x" * 2000,
    ]
    for token in malformed_tokens:
        body = _validate(client, "solo", token)
        assert body == _rejection("malformed"), (token, body)


def _raw_token(raw: bytes, *, checksum: str = "0000000000000000") -> str:
    """Wrap arbitrary payload bytes in the documented token envelope."""
    encoded = base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")
    return f"mnev1.{encoded}.{checksum}"


def test_validate_reports_hostile_payloads_as_malformed_without_raising(
    client: TestClient, tmp_settings: Settings
) -> None:
    _solo_project(client, tmp_settings)
    before = table_snapshot(tmp_settings, CODE_TABLES)
    valid_fields = (
        b'{"end_line":2,"path":"pkg/solo.py","project_id":"solo","sha256":"'
        + SOLO_SHA.encode()
        + b'","start_line":1}'
    )
    hostile_tokens = [
        # An integer with more digits than the interpreter allows to convert.
        _raw_token(
            b'{"end_line":'
            + b"1" * 5000
            + b',"path":"pkg/solo.py","project_id":"solo","sha256":"'
            + SOLO_SHA.encode()
            + b'","start_line":1}'
        ),
        # Input nested deeper than the decoder's recursion budget could allow.
        _raw_token(b"[" * 3000 + b"]" * 3000),
        # A lone surrogate escape, which JSON accepts but UTF-8 encoding rejects.
        _raw_token(
            b'{"end_line":2,"path":"pkg/solo.py","project_id":"\\ud800","sha256":"'
            + SOLO_SHA.encode()
            + b'","start_line":1}'
        ),
        # Bytes that are not valid UTF-8.
        _raw_token(
            b'{"end_line":2,"path":"\xff\xfe","project_id":"solo","sha256":"'
            + SOLO_SHA.encode()
            + b'","start_line":1}'
        ),
        # Checksums that are not lowercase ASCII hex.
        _raw_token(valid_fields, checksum="\u00e9" * 16),
        _raw_token(valid_fields, checksum="Z" * 16),
    ]
    for token in hostile_tokens:
        assert _validate(client, "solo", token) == _rejection("malformed"), token
    assert table_snapshot(tmp_settings, CODE_TABLES) == before


def test_validate_bounds_range_by_real_line_count(
    client: TestClient, tmp_settings: Settings
) -> None:
    root = _solo_project(client, tmp_settings)

    # A trailing newline terminates the last line; it does not start a new one.
    trailing = root / "pkg" / "trailing.py"
    trailing.write_text("def solo_marker() -> int:\n    return 1\n", encoding="utf-8")
    trailing_sha = hashlib.sha256(trailing.read_bytes()).hexdigest()
    accepted = _craft_token("solo", "pkg/trailing.py", 1, 2, trailing_sha)
    assert _validate(client, "solo", accepted)["valid"] is True
    beyond = _craft_token("solo", "pkg/trailing.py", 1, 3, trailing_sha)
    assert _validate(client, "solo", beyond) == _rejection("range_out_of_bounds")

    # Without a trailing newline the last unterminated line still counts.
    no_trailing = root / "pkg" / "no_trailing.py"
    no_trailing.write_text("def solo_marker() -> int:\n    return 1", encoding="utf-8")
    no_trailing_sha = hashlib.sha256(no_trailing.read_bytes()).hexdigest()
    accepted = _craft_token("solo", "pkg/no_trailing.py", 1, 2, no_trailing_sha)
    assert _validate(client, "solo", accepted)["valid"] is True
    beyond = _craft_token("solo", "pkg/no_trailing.py", 1, 3, no_trailing_sha)
    assert _validate(client, "solo", beyond) == _rejection("range_out_of_bounds")

    # An empty file has zero lines, so any range is out of bounds.
    empty = root / "pkg" / "empty.py"
    empty.write_bytes(b"")
    empty_sha = hashlib.sha256(b"").hexdigest()
    empty_token = _craft_token("solo", "pkg/empty.py", 1, 1, empty_sha)
    assert _validate(client, "solo", empty_token) == _rejection("range_out_of_bounds")


def test_validate_reports_stale_hash_with_current_hash_after_edit(
    client: TestClient, tmp_settings: Settings
) -> None:
    root = _solo_project(client, tmp_settings)
    (root / "pkg" / "solo.py").write_text(
        "def solo_marker() -> int:\n    return 2\n",
        encoding="utf-8",
    )
    response = client.post(
        "/v1/projects/solo/code/evidence/validate",
        json={"token": SOLO_TOKEN},
    )
    assert response.status_code == 200, response.text
    assert response.json() == _rejection("stale_hash", current_sha256=SOLO_EDITED_SHA)
    assert "return 2" not in response.text

    synced = client.post("/v1/projects/solo/code/sync")
    assert synced.status_code == 200, synced.text
    stale = _validate(client, "solo", SOLO_TOKEN)
    assert stale == _rejection("stale_hash", current_sha256=SOLO_EDITED_SHA)

    fresh = _craft_token("solo", "pkg/solo.py", 1, 2, SOLO_EDITED_SHA)
    validated = _validate(client, "solo", fresh)
    assert validated == {
        "valid": True,
        "reason": None,
        "project_id": "solo",
        "path": "pkg/solo.py",
        "start_line": 1,
        "end_line": 2,
        "current_sha256": SOLO_EDITED_SHA,
    }


def test_validate_rejects_traversal_absolute_paths_and_symlink_escape(
    client: TestClient, tmp_settings: Settings
) -> None:
    root = _solo_project(client, tmp_settings)
    for token in (TRAVERSAL_TOKEN, ABSOLUTE_TOKEN):
        assert _validate(client, "solo", token) == _rejection("path_outside_root")

    outside = tmp_settings.database_path.parent / "evidence-outside.py"
    outside.write_text("def solo_marker() -> int:\n    return 1\n", encoding="utf-8")
    os.symlink(outside, root / "link.py")
    symlink_token = _craft_token("solo", "link.py", 1, 2, SOLO_SHA)
    assert _validate(client, "solo", symlink_token) == _rejection("path_outside_root")

    dot_segment = _craft_token("solo", "pkg/./solo.py", 1, 2, SOLO_SHA)
    assert _validate(client, "solo", dot_segment) == _rejection("path_outside_root")


def test_validate_rejects_range_errors_and_absent_path(
    client: TestClient, tmp_settings: Settings
) -> None:
    _solo_project(client, tmp_settings)
    for token in (RANGE_TOKEN, ZERO_TOKEN, INVERTED_TOKEN):
        assert _validate(client, "solo", token) == _rejection("range_out_of_bounds")
    assert _validate(client, "solo", ABSENT_TOKEN) == _rejection("stale_hash")
    edge = _craft_token("solo", "pkg/solo.py", 1, 2, SOLO_SHA)
    assert _validate(client, "solo", edge)["valid"] is True


def test_validate_bounds_input_size_and_never_writes(
    client: TestClient, tmp_settings: Settings
) -> None:
    _solo_project(client, tmp_settings)
    before = table_snapshot(tmp_settings, CODE_TABLES)

    oversize = _validate(client, "solo", "mnev1." + "a" * 2000)
    assert oversize == _rejection("malformed")

    too_large = client.post(
        "/v1/projects/solo/code/evidence/validate",
        json={"token": "a" * 9000},
    )
    assert too_large.status_code == 422
    assert set(too_large.json()) == {"detail"}
    for payload in ({}, {"token": ""}, {"token": 1}):
        invalid = client.post("/v1/projects/solo/code/evidence/validate", json=payload)
        assert invalid.status_code == 422, (payload, invalid.text)
        assert set(invalid.json()) == {"detail"}

    for token in (SOLO_TOKEN, TRAVERSAL_TOKEN, RANGE_TOKEN, "not-a-token", "x" * 2000):
        client.post("/v1/projects/solo/code/evidence/validate", json={"token": token})
    assert table_snapshot(tmp_settings, CODE_TABLES) == before


def test_validate_isolates_projects_tenants_and_requires_auth(
    client: TestClient, tmp_settings: Settings
) -> None:
    solo_root = _solo_project(client, tmp_settings)
    twin_root = tmp_settings.database_path.parent / "evidence-twin"
    _write_solo(twin_root)
    register_and_index(client, project_id="twin", root=twin_root, languages=["python"])

    guide = client.post(
        "/v1/projects/twin/code/guide",
        json={"intent": "solo_marker", "max_bytes": 4000},
    )
    assert guide.status_code == 200, guide.text
    assert guide.json()["primary"]["evidence_token"] == TWIN_SOLO_TOKEN

    cross = _validate(client, "solo", TWIN_SOLO_TOKEN)
    assert cross == _rejection("unknown_project")
    reverse = _validate(client, "twin", SOLO_TOKEN)
    assert reverse == _rejection("unknown_project")
    unregistered = _validate(client, "solo", OTHER_PROJECT_TOKEN)
    assert unregistered == _rejection("unknown_project")

    unknown = client.post(
        "/v1/projects/missing/code/evidence/validate",
        json={"token": SOLO_TOKEN},
    )
    assert unknown.status_code == 404
    assert unknown.json() == {"detail": "project not found"}

    before = table_snapshot(tmp_settings, CODE_TABLES)
    foreign = client.post(
        "/v1/projects/solo/code/evidence/validate",
        params={"tenant_id": "other"},
        json={"token": SOLO_TOKEN},
    )
    assert foreign.status_code == 403
    assert foreign.json() == {"detail": "tenant not allowed"}
    assert table_snapshot(tmp_settings, CODE_TABLES) == before

    token = "fixture-token-1234"
    settings = Settings(
        database_path=tmp_settings.database_path.parent / "evidence-token.db",
        sqlite_busy_timeout_ms=1000,
        api_token=token,
    )
    headers = {"Authorization": f"Bearer {token}"}
    secured_root = tmp_settings.database_path.parent / "evidence-secured"
    _write_solo(secured_root)
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as secured:
        registered = secured.put(
            "/v1/projects/secured/code",
            headers=headers,
            json={"root": str(secured_root), "languages": ["python"]},
        )
        assert registered.status_code == 200, registered.text
        indexed = secured.post("/v1/projects/secured/code/index", headers=headers)
        assert indexed.status_code == 200, indexed.text
        secured_before = table_snapshot(settings, CODE_TABLES)
        denied = secured.post(
            "/v1/projects/secured/code/evidence/validate",
            json={"token": SOLO_TOKEN},
        )
        assert denied.status_code == 401
        assert denied.json() == {"detail": "authentication required"}
        assert table_snapshot(settings, CODE_TABLES) == secured_before
        allowed = secured.post(
            "/v1/projects/secured/code/evidence/validate",
            headers=headers,
            json={"token": SOLO_TOKEN},
        )
        assert allowed.status_code == 200, allowed.text
        assert allowed.json()["valid"] is False
        assert allowed.json()["reason"] == "unknown_project"
    assert solo_root.is_dir()
