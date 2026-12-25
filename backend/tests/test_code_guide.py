"""HTTP tests for the compact budgeted code guide endpoint (S4)."""

from __future__ import annotations

import base64
import json
import os
import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from code_api_support import (
    CODE_TABLES,
    connection,
    register_and_index,
    table_snapshot,
)
from mnemora.api import create_app
from mnemora.config.settings import Settings

GIT_ENV = {
    **os.environ,
    "GIT_AUTHOR_NAME": "Test Author",
    "GIT_AUTHOR_EMAIL": "author@example.invalid",
    "GIT_COMMITTER_NAME": "Test Author",
    "GIT_COMMITTER_EMAIL": "author@example.invalid",
    "GIT_AUTHOR_DATE": "2020-01-01T00:00:00Z",
    "GIT_COMMITTER_DATE": "2020-01-01T00:00:00Z",
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": os.devnull,
}

SOLO_SHA = "05f52027b013baf7a17e8161814e06ff025431e4bd1671fefa178bfe2f7def15"
SOLO_TOKEN = (
    "mnev1.eyJlbmRfbGluZSI6MiwicGF0aCI6InBrZy9zb2xvLnB5IiwicHJvamVjdF9pZCI6"
    "InNvbG8iLCJzaGEyNTYiOiIwNWY1MjAyN2IwMTNiYWY3YTE3ZTgxNjE4MTRlMDZmZjAyNTQzMWU0"
    "YmQxNjcxZmVmYTE3OGJmZTJmN2RlZjE1Iiwic3RhcnRfbGluZSI6MX0.ac61da95f2b51122"
)

EXPLORE_KEYS = {
    "query",
    "summary",
    "relevant_symbols",
    "relations",
    "call_paths",
    "dependencies",
    "snippets",
    "impact",
    "unresolved_refs",
    "evidence",
    "freshness",
    "context_limits",
}


@pytest.fixture
def client(tmp_settings: Settings) -> Iterator[TestClient]:
    app = create_app(tmp_settings)
    with TestClient(app, base_url="http://127.0.0.1") as test_client:
        yield test_client


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        env=GIT_ENV,
    )


def _guide(
    client: TestClient,
    project_id: str,
    payload: dict[str, Any],
    *,
    tenant_id: str | None = None,
) -> dict[str, Any]:
    params = {} if tenant_id is None else {"tenant_id": tenant_id}
    response = client.post(
        f"/v1/projects/{project_id}/code/guide",
        params=params,
        json=payload,
    )
    assert response.status_code == 200, response.text
    return dict(response.json())


def _write_solo(root: Path) -> None:
    (root / "pkg").mkdir(parents=True, exist_ok=True)
    (root / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (root / "pkg" / "solo.py").write_text(
        "def solo_marker() -> int:\n    return 1\n",
        encoding="utf-8",
    )


def _write_rich(root: Path) -> None:
    (root / "pkg").mkdir(parents=True, exist_ok=True)
    (root / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (root / "pkg" / "orders.py").write_text(
        "def quokka_handler(order_id: int) -> int:\n    return order_id + 1\n",
        encoding="utf-8",
    )
    (root / "pkg" / "worker.py").write_text(
        "from pkg.orders import quokka_handler\n"
        "\n"
        "\n"
        "def runner(order_id: int) -> int:\n"
        "    return quokka_handler(order_id)\n",
        encoding="utf-8",
    )
    (root / "tests").mkdir(parents=True, exist_ok=True)
    (root / "tests" / "__init__.py").write_text("", encoding="utf-8")
    (root / "tests" / "test_orders.py").write_text(
        "from pkg.orders import quokka_handler\n"
        "\n"
        "\n"
        "def test_smoke():\n"
        "    assert quokka_handler(1) == 2\n"
        "\n"
        "\n"
        "def test_quokka_handler():\n"
        "    assert True\n",
        encoding="utf-8",
    )


def _committed_rich(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    _git(root, "init", "-q")
    _write_rich(root)
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "c1")
    for name in ("pkg/orders.py", "pkg/worker.py"):
        target = root / name
        target.write_text(target.read_text(encoding="utf-8") + "\n# c2\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "c2")
    return root


def _write_many(root: Path) -> None:
    (root / "pkg").mkdir(parents=True, exist_ok=True)
    (root / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    functions = [
        f'def {name}_one() -> int:\n    """widgetbench {name} sample."""\n    return 1\n'
        for name in ("alpha", "beta", "gamma", "delta", "epsilon")
    ]
    (root / "pkg" / "many.py").write_text("\n\n".join(functions), encoding="utf-8")


def _items(body: dict[str, Any]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    if body["primary"] is not None:
        items.append(body["primary"])
    items.extend(body["secondary"])
    return items


def test_guide_primary_coordinates_exact_text_bytes_and_default_budget(
    client: TestClient, tmp_settings: Settings
) -> None:
    root = tmp_settings.database_path.parent / "guide-solo"
    _write_solo(root)
    register_and_index(client, project_id="solo", root=root, languages=["python"])

    default = _guide(client, "solo", {"intent": "solo_marker"})
    explicit = _guide(client, "solo", {"intent": "solo_marker", "max_bytes": 1200})
    assert default == explicit
    maxed = _guide(client, "solo", {"intent": "solo_marker", "max_bytes": 4000})
    assert maxed == default

    expected = (
        "freshness: SYNCED\n"
        "1. pkg.solo.solo_marker [function] read pkg/solo.py:1-2\n"
        f"evidence: {SOLO_TOKEN}"
    )
    assert default["text"] == expected
    assert len(default["text"].encode("utf-8")) == len(expected.encode("utf-8"))
    assert default["primary"] == {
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
    assert default["secondary"] == []
    assert default["shown"] == 1
    assert default["total"] == 1
    assert default["partial"] is False
    assert default["partial_reason"] is None
    assert default["freshness"]["status"] == "SYNCED"
    assert default["freshness"]["is_current"] is True
    assert set(default) == {
        "primary",
        "secondary",
        "shown",
        "total",
        "partial",
        "partial_reason",
        "freshness",
        "text",
    }

    exact_budget = len(expected.encode("utf-8"))
    exact = _guide(client, "solo", {"intent": "solo_marker", "max_bytes": exact_budget})
    assert exact["text"] == expected
    assert len(exact["text"].encode("utf-8")) == exact_budget
    assert exact["partial"] is False

    # A budget that fits the header and the item head but not the optional token
    # line keeps the primary result and only drops the token.
    head_only_text = "freshness: SYNCED\n1. pkg.solo.solo_marker [function] read pkg/solo.py:1-2"
    head_only_budget = len(head_only_text.encode("utf-8"))
    for budget in (head_only_budget, exact_budget - 1):
        degraded = _guide(client, "solo", {"intent": "solo_marker", "max_bytes": budget})
        assert degraded["text"] == head_only_text
        assert len(degraded["text"].encode("utf-8")) == head_only_budget
        assert degraded["primary"]["qualified_name"] == "pkg.solo.solo_marker"
        assert degraded["primary"]["read_hint"] == "pkg/solo.py:1-2"
        assert degraded["primary"]["start_line"] == 1
        assert degraded["primary"]["end_line"] == 2
        assert degraded["primary"]["evidence_token"] is None
        assert degraded["secondary"] == []
        assert degraded["shown"] == 1
        assert degraded["total"] == 1
        assert degraded["partial"] is False
        assert degraded["partial_reason"] is None

    one_short = _guide(
        client,
        "solo",
        {"intent": "solo_marker", "max_bytes": head_only_budget - 1},
    )
    assert one_short["text"] == "freshness: SYNCED"
    assert len(one_short["text"].encode("utf-8")) == len("freshness: SYNCED")
    assert one_short["primary"] is None
    assert one_short["secondary"] == []
    assert one_short["shown"] == 0
    assert one_short["total"] == 1
    assert one_short["partial"] is True
    assert one_short["partial_reason"] == "budget_exhausted"

    first = _guide(client, "solo", {"intent": "solo_marker", "max_bytes": 4000})
    second = _guide(client, "solo", {"intent": "solo_marker", "max_bytes": 4000})
    assert first == second


def test_guide_reserves_primary_drops_whole_blocks_and_reports_partial(
    client: TestClient, tmp_settings: Settings
) -> None:
    root = _committed_rich(tmp_settings.database_path.parent / "guide-rich")
    register_and_index(client, project_id="rich", root=root, languages=["python"])

    full = _guide(client, "rich", {"intent": "quokka_handler", "max_bytes": 4000})
    assert full["total"] == 2
    assert full["shown"] == 2
    assert full["partial"] is False
    assert full["partial_reason"] is None
    full_lines = full["text"].split("\n")
    assert len(full_lines) == 8
    assert full_lines[0] == "freshness: SYNCED"
    assert full_lines[2].startswith("evidence: mnev1.")
    assert full_lines[7].startswith("evidence: mnev1.")
    assert "callers:" in full["text"]
    assert "tests:" in full["text"]
    assert "co-changed (weak): pkg/worker.py (2)" in full["text"]

    # The evidence token is optional: a budget cut can fall between an item head
    # and its token line, which keeps the head and omits only the token. Only a
    # dropped result or a dropped verified block reports `budget_exhausted`.
    for count in range(1, len(full_lines) + 1):
        prefix = "\n".join(full_lines[:count])
        budget = len(prefix.encode("utf-8"))
        body = _guide(
            client,
            "rich",
            {"intent": "quokka_handler", "max_bytes": budget},
        )
        assert body["text"] == prefix, (count, body["text"])
        assert len(body["text"].encode("utf-8")) == budget
        if count == 1:
            assert body["primary"] is None
            assert body["shown"] == 0
            assert body["partial"] is True
            assert body["partial_reason"] == "budget_exhausted"
        elif count == 2:
            # The head is kept without its token, but the primary's verified
            # detail blocks were still cut, so the answer reports partial.
            assert body["primary"]["evidence_token"] is None
            assert body["primary"]["callers"] == []
            assert body["primary"]["tests"] == []
            assert body["secondary"] == []
            assert body["shown"] == 1
            assert body["partial"] is True
            assert body["partial_reason"] == "budget_exhausted"
        elif count == 3:
            assert body["primary"] is not None
            assert body["primary"]["file_path"] in {"pkg/orders.py", "tests/test_orders.py"}
            assert body["primary"]["start_line"] >= 1
            assert body["primary"]["end_line"] >= body["primary"]["start_line"]
            assert body["primary"]["read_hint"] == (
                f"{body['primary']['file_path']}:"
                f"{body['primary']['start_line']}-{body['primary']['end_line']}"
            )
            assert body["primary"]["evidence_token"].startswith("mnev1.")
            assert body["secondary"] == []
            assert body["shown"] == 1
            assert body["primary"]["callers"] == []
            assert body["primary"]["tests"] == []
            assert "co_changed" not in body["primary"]
            assert body["partial"] is True
            assert body["partial_reason"] == "budget_exhausted"
        elif count == len(full_lines) - 1:
            # Only the second item's optional token is omitted; every ranked
            # result and every verified block is present, so nothing was cut.
            assert body["shown"] == 2
            assert body["secondary"][0]["evidence_token"] is None
            assert body["partial"] is False
            assert body["partial_reason"] is None
        elif count == len(full_lines):
            assert body["shown"] == 2
            assert body["partial"] is False
            assert body["partial_reason"] is None
        else:
            assert body["partial"] is True
            assert body["partial_reason"] == "budget_exhausted"

    no_room = _guide(client, "rich", {"intent": "quokka_handler", "max_bytes": 5})
    assert no_room["text"] == ""
    assert no_room["primary"] is None
    assert no_room["shown"] == 0
    assert no_room["total"] == 2
    assert no_room["partial"] is True
    assert no_room["partial_reason"] == "budget_exhausted"


def test_guide_reports_verified_callers_tests_and_cochange_only(
    client: TestClient, tmp_settings: Settings
) -> None:
    root = _committed_rich(tmp_settings.database_path.parent / "guide-evidence")
    register_and_index(client, project_id="evidence", root=root, languages=["python"])

    body = _guide(client, "evidence", {"intent": "quokka_handler", "max_bytes": 4000})
    items = _items(body)
    target = next(item for item in items if item["qualified_name"] == "pkg.orders.quokka_handler")

    caller_names = [caller["qualified_name"] for caller in target["callers"]]
    assert "pkg.worker.runner" in caller_names
    worker_caller = next(
        caller for caller in target["callers"] if caller["qualified_name"] == "pkg.worker.runner"
    )
    assert worker_caller["file_path"] == "pkg/worker.py"
    assert worker_caller["start_line"] == 4
    assert worker_caller["end_line"] == 5
    assert all(caller["start_line"] >= 1 for caller in target["callers"])

    assert [(item["name"], item["path"], item["evidence"]) for item in target["tests"]] == [
        ("test_smoke", "tests/test_orders.py", "verified")
    ]
    assert all(item["name"] != "test_quokka_handler" for item in target["tests"])

    co_changed = target["co_changed"]
    assert co_changed["label"] == "weak"
    assert co_changed["reason"] is None
    assert co_changed["files"] == [{"path": "pkg/worker.py", "commits": 2}]
    assert co_changed["inspected_commits"] == 2
    assert co_changed["skipped_bulk_commits"] == 0

    plain = tmp_settings.database_path.parent / "guide-plain"
    plain.mkdir(parents=True, exist_ok=True)
    _write_rich(plain)
    register_and_index(client, project_id="plain", root=plain, languages=["python"])
    plain_body = _guide(client, "plain", {"intent": "quokka_handler", "max_bytes": 4000})
    plain_target = next(
        item for item in _items(plain_body) if item["qualified_name"] == "pkg.orders.quokka_handler"
    )
    assert "co_changed" not in plain_target
    assert "co-changed" not in plain_body["text"]


def test_guide_caps_results_at_three_and_reports_item_limit(
    client: TestClient, tmp_settings: Settings
) -> None:
    root = tmp_settings.database_path.parent / "guide-many"
    _write_many(root)
    register_and_index(client, project_id="many", root=root, languages=["python"])

    body = _guide(client, "many", {"intent": "widgetbench", "max_bytes": 4000})
    assert body["total"] == 5
    assert body["shown"] == 3
    assert body["primary"] is not None
    assert len(body["secondary"]) == 2
    assert body["partial"] is True
    assert body["partial_reason"] == "item_limit"
    lines = body["text"].split("\n")
    assert lines[0] == "freshness: SYNCED"
    heads = [line for line in lines[1:] if not line.startswith("evidence: ")]
    assert [line.split(" ")[0] for line in heads] == ["1.", "2.", "3."]
    assert len(lines) - 1 - len(heads) == 3


def test_guide_omits_token_for_item_with_invalid_coordinates_or_hash(
    client: TestClient, tmp_settings: Settings
) -> None:
    root = tmp_settings.database_path.parent / "guide-bad-anchor"
    _write_solo(root)
    register_and_index(client, project_id="bad-anchor", root=root, languages=["python"])

    def _mutate(
        *,
        source: str,
        target: str,
        start_line: int = 1,
        end_line: int = 2,
        sha256: str = SOLO_SHA,
    ) -> None:
        """Rewrite the indexed anchor rows to one hostile shape (and back)."""
        with connection(tmp_settings) as conn:
            conn.execute("PRAGMA foreign_keys = OFF")
            conn.execute("PRAGMA ignore_check_constraints = ON")
            conn.execute("BEGIN IMMEDIATE")
            for table in (
                "code_projects",
                "code_files",
                "code_symbols",
                "code_edges",
                "code_unresolved_refs",
                "code_symbol_fts",
            ):
                conn.execute(
                    f"UPDATE {table} SET project_id = ? WHERE project_id = ?",
                    (target, source),
                )
            conn.execute(
                "UPDATE code_symbols SET start_line = ?, end_line = ? "
                "WHERE project_id = ? AND qualified_name = 'pkg.solo.solo_marker'",
                (start_line, end_line, target),
            )
            conn.execute(
                "UPDATE code_files SET sha256 = ? WHERE project_id = ?",
                (sha256, target),
            )
            conn.execute("COMMIT")
            conn.execute("PRAGMA foreign_keys = ON")

    for start_line, end_line, sha256, project_id in (
        (0, 2, SOLO_SHA, "bad-anchor"),
        (1, 2, "not-a-hash", "bad-anchor"),
        (1, 2, "A" * 64, "bad-anchor"),
        (1, 2, SOLO_SHA, "p" * 6200),
    ):
        _mutate(
            source="bad-anchor",
            target=project_id,
            start_line=start_line,
            end_line=end_line,
            sha256=sha256,
        )
        body = _guide(client, project_id, {"intent": "solo_marker", "max_bytes": 4000})
        assert body["partial"] is False, (start_line, end_line, sha256, project_id)
        assert body["partial_reason"] is None
        assert body["primary"]["qualified_name"] == "pkg.solo.solo_marker"
        assert body["primary"]["evidence_token"] is None
        assert "evidence:" not in body["text"]
        expected_head = (
            "freshness: SYNCED\n"
            "1. pkg.solo.solo_marker [function] read "
            f"{body['primary']['read_hint']}"
        )
        assert body["text"] == expected_head
        _mutate(
            source=project_id,
            target="bad-anchor",
            start_line=1,
            end_line=2,
            sha256=SOLO_SHA,
        )

    # The same item anchors a token again once the coordinates and hash are valid.
    healthy = _guide(client, "bad-anchor", {"intent": "solo_marker", "max_bytes": 4000})
    token = healthy["primary"]["evidence_token"]
    assert token is not None
    _, encoded, _ = token.split(".")
    assert json.loads(base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))) == {
        "project_id": "bad-anchor",
        "path": "pkg/solo.py",
        "start_line": 1,
        "end_line": 2,
        "sha256": SOLO_SHA,
    }
    assert healthy["text"].split("\n")[2] == f"evidence: {token}"


def test_guide_no_results_is_complete_not_partial(
    client: TestClient, tmp_settings: Settings
) -> None:
    root = tmp_settings.database_path.parent / "guide-empty"
    _write_solo(root)
    register_and_index(client, project_id="empty", root=root, languages=["python"])

    body = _guide(client, "empty", {"intent": "no_such_symbol_anywhere"})
    assert body["primary"] is None
    assert body["secondary"] == []
    assert body["shown"] == 0
    assert body["total"] == 0
    assert body["partial"] is False
    assert body["partial_reason"] is None
    assert body["text"] == "freshness: SYNCED"


def test_guide_reports_stale_pending_and_degraded_index_state(
    client: TestClient, tmp_settings: Settings
) -> None:
    root = tmp_settings.database_path.parent / "guide-fresh"
    _write_solo(root)
    register_and_index(client, project_id="fresh", root=root, languages=["python"])

    synced = _guide(client, "fresh", {"intent": "solo_marker"})
    assert synced["freshness"]["status"] == "SYNCED"
    assert synced["freshness"]["is_current"] is True
    assert synced["text"].split("\n")[0] == "freshness: SYNCED"

    solo = root / "pkg" / "solo.py"
    solo.write_text(
        "def solo_marker() -> int:\n    return 2\n",
        encoding="utf-8",
    )
    pending = _guide(client, "fresh", {"intent": "solo_marker"})
    assert pending["freshness"]["status"] == "PENDING"
    assert pending["freshness"]["is_current"] is False
    assert pending["text"].split("\n")[0] == "freshness: PENDING"
    assert pending["primary"]["start_line"] == 1
    assert pending["primary"]["end_line"] == 2

    (root / "pkg" / "broken.py").write_text("def broken(:\n    pass\n", encoding="utf-8")
    synced_again = client.post("/v1/projects/fresh/code/sync")
    assert synced_again.status_code == 200, synced_again.text
    degraded = _guide(client, "fresh", {"intent": "solo_marker"})
    assert degraded["freshness"]["status"] == "DEGRADED"
    assert degraded["freshness"]["is_current"] is False
    assert degraded["text"].split("\n")[0] == "freshness: DEGRADED"


def test_guide_rejects_invalid_input_unknown_project_and_foreign_tenant_without_writes(
    client: TestClient, tmp_settings: Settings
) -> None:
    root = tmp_settings.database_path.parent / "guide-isolated"
    _write_solo(root)
    register_and_index(client, project_id="isolated", root=root, languages=["python"])
    before = table_snapshot(tmp_settings, CODE_TABLES)

    invalid_bodies: list[dict[str, Any]] = [
        {},
        {"intent": "   "},
        {"intent": "x" * 513},
        {"intent": "solo_marker", "max_bytes": 0},
        {"intent": "solo_marker", "max_bytes": -1},
        {"intent": "solo_marker", "max_bytes": 4001},
    ]
    for payload in invalid_bodies:
        response = client.post("/v1/projects/isolated/code/guide", json=payload)
        assert response.status_code == 422, (payload, response.text)
        assert set(response.json()) == {"detail"}
        assert isinstance(response.json()["detail"], str)

    unknown = client.post("/v1/projects/missing/code/guide", json={"intent": "solo_marker"})
    assert unknown.status_code == 404
    assert unknown.json() == {"detail": "project not found"}

    foreign = client.post(
        "/v1/projects/isolated/code/guide",
        params={"tenant_id": "other"},
        json={"intent": "solo_marker"},
    )
    assert foreign.status_code == 403
    assert foreign.json() == {"detail": "tenant not allowed"}
    assert table_snapshot(tmp_settings, CODE_TABLES) == before


def test_guide_is_project_scoped_and_requires_configured_token(
    client: TestClient, tmp_settings: Settings
) -> None:
    root_a = tmp_settings.database_path.parent / "guide-alpha"
    _write_solo(root_a)
    register_and_index(client, project_id="alpha", root=root_a, languages=["python"])
    root_b = tmp_settings.database_path.parent / "guide-beta"
    _write_many(root_b)
    register_and_index(client, project_id="beta", root=root_b, languages=["python"])

    isolated = _guide(client, "beta", {"intent": "solo_marker"})
    assert isolated["total"] == 0
    assert isolated["primary"] is None
    found = _guide(client, "alpha", {"intent": "solo_marker"})
    assert found["primary"]["qualified_name"] == "pkg.solo.solo_marker"

    token = "fixture-token-1234"
    settings = Settings(
        database_path=tmp_settings.database_path.parent / "guide-token.db",
        sqlite_busy_timeout_ms=1000,
        api_token=token,
    )
    headers = {"Authorization": f"Bearer {token}"}
    secured_root = tmp_settings.database_path.parent / "guide-secured"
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
        before = table_snapshot(settings, CODE_TABLES)
        denied = secured.post(
            "/v1/projects/secured/code/guide",
            json={"intent": "solo_marker"},
        )
        assert denied.status_code == 401
        assert denied.json() == {"detail": "authentication required"}
        assert table_snapshot(settings, CODE_TABLES) == before
        allowed = secured.post(
            "/v1/projects/secured/code/guide",
            headers=headers,
            json={"intent": "solo_marker"},
        )
        assert allowed.status_code == 200, allowed.text
        assert allowed.json()["shown"] == 1


def test_guide_reuses_existing_ranking_redacts_secrets_and_keeps_endpoints_unchanged(
    client: TestClient, tmp_settings: Settings
) -> None:
    root = tmp_settings.database_path.parent / "guide-rank"
    _write_many(root)
    secret = "sk-abcdefghijklmnopqrstuvwx"
    (root / "pkg" / "leaky.py").write_text(
        f'def leaky():\n    api_key = "{secret}"\n    return 1\n',
        encoding="utf-8",
    )
    register_and_index(client, project_id="rank", root=root, languages=["python"])

    guide = _guide(client, "rank", {"intent": "widgetbench", "max_bytes": 4000})
    explored = client.post(
        "/v1/projects/rank/code/explore",
        json={"query": "widgetbench", "max_bytes": 32768},
    )
    assert explored.status_code == 200, explored.text
    explore_body = explored.json()
    assert set(explore_body) == EXPLORE_KEYS
    ranked = [item["qualified_name"] for item in explore_body["relevant_symbols"]]
    shown = [item["qualified_name"] for item in _items(guide)]
    assert shown == ranked[:3]

    search = client.get("/v1/projects/rank/code/search", params={"q": "widgetbench"})
    assert search.status_code == 200, search.text
    assert set(search.json()) == {
        "results",
        "limit",
        "offset",
        "kinds",
        "language",
        "path_prefix",
        "freshness",
    }

    leaks = client.post(
        "/v1/projects/rank/code/guide",
        json={"intent": "leaky", "max_bytes": 4000},
    )
    assert leaks.status_code == 200, leaks.text
    assert secret not in leaks.text
    leaky_body = leaks.json()
    item = next(item for item in _items(leaky_body) if item["qualified_name"] == "pkg.leaky.leaky")
    assert item["file_path"] == "pkg/leaky.py"
