"""Tests for the optional verified symbol-to-test mapping on code impact (S3)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from code_api_support import register_and_index, write_clean_project
from mnemora.api import create_app
from mnemora.code_intel.related_tests import (
    RELATED_TESTS_MAX_ENTRIES,
    RelatedTestEvidence,
)
from mnemora.config.settings import Settings

PYTHON_MODELS = """\
class Notifier:
    def notify(self, msg: str) -> None:
        return None

class ConsoleNotifier(Notifier):
    def notify(self, msg: str) -> None:
        return None

class FileNotifier(Notifier):
    def notify(self, msg: str) -> None:
        return None

class UserService(ConsoleNotifier, FileNotifier):
    def announce(self, msg: str) -> None:
        self.notify(msg)

class User:
    def __init__(self, name: str) -> None:
        self.name = name

    def greet(self) -> str:
        return f"hello {self.name}"

def build_user(name: str) -> User:
    return User(name)
"""

PYTHON_TEST_MODELS = """\
from pkg.models import User, build_user

def test_build_user():
    assert build_user("a").name == "a"

class TestUser:
    def test_build(self):
        user = build_user("b")
        assert user.name == "b"

def test_optional_tags():
    assert True

def test_build_user_only():
    assert True
"""

PYTHON_TEST_MODELS_EXTRA = """\
def test_models_extra():
    assert True
"""

PYTHON_TEST_AMBIGUOUS = """\
from pkg.models import ConsoleNotifier, FileNotifier

class TestNotifier(ConsoleNotifier, FileNotifier):
    def test_notify(self):
        self.notify("x")
"""

PYTHON_TEST_DYNAMIC = """\
from pkg.models import User

def test_greet_dynamic():
    user = User("a")
    getattr(user, "greet")()
"""

PYTHON_TEST_UNRESOLVED = """\
def test_calls_without_import():
    build_user("x")
"""

PYTHON_TEST_OTHER = """\
def test_unrelated():
    assert 1 == 1
"""

TS_SERVICES = """\
export class User {
  constructor(public name: string) {}
}

export function buildUser(name: string): User {
  return new User(name);
}
"""

TS_TEST_SERVICES = """\
import { buildUser } from '../src/services';

function testBuildUser() {
  buildUser('a');
}

function testMetadata() {
  return 1;
}
"""

TS_TEST_DESCRIBE = """\
import { buildUser } from '../src/services';

describe('services', () => {
  it('builds a user', () => {
    buildUser('x');
  });
});
"""

TS_TEST_OTHER = """\
function testUnrelated() {
  return 1;
}
"""


def _write_python_project(root: Path) -> None:
    files = {
        "pkg/__init__.py": "",
        "pkg/models.py": PYTHON_MODELS,
        "tests/__init__.py": "",
        "tests/test_models.py": PYTHON_TEST_MODELS,
        "tests/test_models_extra.py": PYTHON_TEST_MODELS_EXTRA,
        "tests/test_ambiguous.py": PYTHON_TEST_AMBIGUOUS,
        "tests/test_dynamic.py": PYTHON_TEST_DYNAMIC,
        "tests/test_unresolved.py": PYTHON_TEST_UNRESOLVED,
        "tests/test_other.py": PYTHON_TEST_OTHER,
    }
    for name, content in files.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")


def _write_typescript_project(root: Path) -> None:
    files = {
        "src/services.ts": TS_SERVICES,
        "tests/services.test.ts": TS_TEST_SERVICES,
        "tests/describe.test.ts": TS_TEST_DESCRIBE,
        "tests/other.test.ts": TS_TEST_OTHER,
    }
    for name, content in files.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")


@pytest.fixture
def client(tmp_settings: Settings) -> Iterator[TestClient]:
    app = create_app(tmp_settings)
    with TestClient(app, base_url="http://127.0.0.1") as test_client:
        yield test_client


def _impact(client: TestClient, project_id: str, qualified_name: str, **params: Any) -> Any:
    response = client.get(
        f"/v1/projects/{project_id}/code/impact",
        params={"qualified_name": qualified_name, **params},
    )
    assert response.status_code == 200, response.text
    return response


def _indexed_python(client: TestClient, settings: Settings, project_id: str) -> None:
    root = settings.database_path.parent / f"{project_id}-src"
    _write_python_project(root)
    register_and_index(client, project_id=project_id, root=root, languages=["python"])


def _indexed_typescript(client: TestClient, settings: Settings, project_id: str) -> None:
    root = settings.database_path.parent / f"{project_id}-src"
    _write_typescript_project(root)
    register_and_index(client, project_id=project_id, root=root, languages=["typescript"])


def test_module_constants_pin_the_evidence_labels_and_bound() -> None:
    assert RELATED_TESTS_MAX_ENTRIES == 5
    assert RelatedTestEvidence.VERIFIED.value == "verified"
    assert RelatedTestEvidence.PATH_ONLY.value == "path-only"


def test_python_impact_reports_verified_callers_and_path_only_heuristics(
    client: TestClient, tmp_settings: Settings
) -> None:
    _indexed_python(client, tmp_settings, "py-verified")

    body = _impact(client, "py-verified", "pkg.models.build_user", max_depth=1).json()

    assert body["related_tests"] == [
        {
            "name": "test_build_user",
            "path": "tests/test_models.py",
            "start_line": 3,
            "end_line": 4,
            "evidence": "verified",
        },
        {
            "name": "test_build",
            "path": "tests/test_models.py",
            "start_line": 7,
            "end_line": 9,
            "evidence": "verified",
        },
        {
            "name": "test_optional_tags",
            "path": "tests/test_models.py",
            "start_line": 11,
            "end_line": 12,
            "evidence": "path-only",
        },
        {
            "name": "test_build_user_only",
            "path": "tests/test_models.py",
            "start_line": 14,
            "end_line": 15,
            "evidence": "path-only",
        },
        {
            "name": "test_models_extra",
            "path": "tests/test_models_extra.py",
            "start_line": 1,
            "end_line": 2,
            "evidence": "path-only",
        },
    ]
    paths = {item["path"] for item in body["related_tests"]}
    assert "tests/test_other.py" not in paths
    assert "tests/test_unresolved.py" not in paths
    assert "tests/test_dynamic.py" not in paths
    assert "tests/test_ambiguous.py" not in paths


def test_ambiguous_calls_are_never_verified(client: TestClient, tmp_settings: Settings) -> None:
    _indexed_python(client, tmp_settings, "py-ambiguous")

    body = _impact(client, "py-ambiguous", "pkg.models.ConsoleNotifier.notify", max_depth=1).json()

    assert body["related_tests"] == [
        {
            "name": "test_notify",
            "path": "tests/test_ambiguous.py",
            "start_line": 4,
            "end_line": 5,
            "evidence": "path-only",
        },
        {
            "name": "test_build_user",
            "path": "tests/test_models.py",
            "start_line": 3,
            "end_line": 4,
            "evidence": "path-only",
        },
        {
            "name": "test_build",
            "path": "tests/test_models.py",
            "start_line": 7,
            "end_line": 9,
            "evidence": "path-only",
        },
        {
            "name": "test_optional_tags",
            "path": "tests/test_models.py",
            "start_line": 11,
            "end_line": 12,
            "evidence": "path-only",
        },
        {
            "name": "test_build_user_only",
            "path": "tests/test_models.py",
            "start_line": 14,
            "end_line": 15,
            "evidence": "path-only",
        },
    ]
    assert all(item["evidence"] == "path-only" for item in body["related_tests"])
    assert all(item["path"] != "tests/test_models_extra.py" for item in body["related_tests"])
    assert any(
        item["source_qualified_name"] == "tests.test_ambiguous.TestNotifier.test_notify"
        and item["confidence"] == "AMBIGUOUS"
        and item["name"] == "self.notify"
        for item in body["unresolved_refs"]
    )


def test_dynamic_calls_are_never_verified(client: TestClient, tmp_settings: Settings) -> None:
    _indexed_python(client, tmp_settings, "py-dynamic")

    body = _impact(client, "py-dynamic", "pkg.models.User.greet", max_depth=1).json()

    assert body["related_tests"] == [
        {
            "name": "test_greet_dynamic",
            "path": "tests/test_dynamic.py",
            "start_line": 3,
            "end_line": 5,
            "evidence": "path-only",
        },
        {
            "name": "test_build_user",
            "path": "tests/test_models.py",
            "start_line": 3,
            "end_line": 4,
            "evidence": "path-only",
        },
        {
            "name": "test_build",
            "path": "tests/test_models.py",
            "start_line": 7,
            "end_line": 9,
            "evidence": "path-only",
        },
        {
            "name": "test_optional_tags",
            "path": "tests/test_models.py",
            "start_line": 11,
            "end_line": 12,
            "evidence": "path-only",
        },
        {
            "name": "test_build_user_only",
            "path": "tests/test_models.py",
            "start_line": 14,
            "end_line": 15,
            "evidence": "path-only",
        },
    ]
    assert all(item["evidence"] == "path-only" for item in body["related_tests"])
    assert len(body["related_tests"]) == RELATED_TESTS_MAX_ENTRIES
    assert all(item["path"] != "tests/test_models_extra.py" for item in body["related_tests"])

    user_body = _impact(client, "py-dynamic", "pkg.models.User", max_depth=1).json()
    assert any(
        item["source_qualified_name"] == "tests.test_dynamic.test_greet_dynamic"
        and item["confidence"] == "UNSUPPORTED_DYNAMIC"
        and item["name"] == "getattr"
        for item in user_body["unresolved_refs"]
    )


def test_unresolved_calls_stay_out_of_related_tests(
    client: TestClient, tmp_settings: Settings
) -> None:
    _indexed_python(client, tmp_settings, "py-unresolved")

    body = _impact(client, "py-unresolved", "pkg.models.build_user", max_depth=1).json()

    assert all(item["path"] != "tests/test_unresolved.py" for item in body["related_tests"])
    assert all(item["name"] != "test_calls_without_import" for item in body["related_tests"])
    assert any(
        item["source_qualified_name"] == "tests.test_unresolved.test_calls_without_import"
        and item["confidence"] == "UNRESOLVED"
        and item["name"] == "build_user"
        for item in body["unresolved_refs"]
    )


def test_typescript_impact_uses_test_named_functions_and_ignores_describe_blocks(
    client: TestClient, tmp_settings: Settings
) -> None:
    _indexed_typescript(client, tmp_settings, "ts-verified")

    body = _impact(client, "ts-verified", "src/services.buildUser", max_depth=1).json()

    assert body["related_tests"] == [
        {
            "name": "testBuildUser",
            "path": "tests/services.test.ts",
            "start_line": 3,
            "end_line": 5,
            "evidence": "verified",
        },
        {
            "name": "testMetadata",
            "path": "tests/services.test.ts",
            "start_line": 7,
            "end_line": 9,
            "evidence": "path-only",
        },
    ]
    direct_names = {item["symbol"]["qualified_name"] for item in body["direct"]}
    assert "tests/describe.test" in direct_names
    assert all(item["path"] != "tests/describe.test.ts" for item in body["related_tests"])
    assert all(item["path"] != "tests/other.test.ts" for item in body["related_tests"])


def test_typescript_path_only_entries_have_no_call_proof(
    client: TestClient, tmp_settings: Settings
) -> None:
    _indexed_typescript(client, tmp_settings, "ts-path")

    body = _impact(client, "ts-path", "src/services.User", max_depth=1).json()

    assert body["related_tests"] == [
        {
            "name": "testBuildUser",
            "path": "tests/services.test.ts",
            "start_line": 3,
            "end_line": 5,
            "evidence": "path-only",
        },
        {
            "name": "testMetadata",
            "path": "tests/services.test.ts",
            "start_line": 7,
            "end_line": 9,
            "evidence": "path-only",
        },
    ]
    assert all(item["evidence"] == "path-only" for item in body["related_tests"])


def test_impact_omits_related_tests_when_none_match_and_keeps_existing_bytes(
    client: TestClient, tmp_settings: Settings
) -> None:
    root = tmp_settings.database_path.parent / "no-tests-src"
    root.mkdir(parents=True, exist_ok=True)
    write_clean_project(root)
    register_and_index(client, project_id="no-tests", root=root, languages=["python"])

    response = _impact(client, "no-tests", "pkg.models.User", max_depth=1)
    body = response.json()

    assert "related_tests" not in body
    assert "related_tests" not in response.text
    assert set(body) == {
        "root",
        "direct",
        "transitive",
        "nodes",
        "relations",
        "unresolved_refs",
        "unresolved_limit",
        "unresolved_total",
        "unresolved_truncated",
        "assumptions",
        "bounds",
        "truncated",
        "truncated_nodes",
        "truncated_edges",
        "truncated_depth",
        "returned_nodes",
        "returned_edges",
        "reached_depth",
        "freshness",
        "co_changed",
    }
    assert body["co_changed"]["label"] == "weak"


def test_other_endpoints_do_not_gain_related_tests(
    client: TestClient, tmp_settings: Settings
) -> None:
    _indexed_python(client, tmp_settings, "py-preserve")

    for endpoint in (
        "callers",
        "callees",
        "dependencies",
        "inheritance",
        "implementations",
        "neighborhood",
    ):
        response = client.get(
            f"/v1/projects/py-preserve/code/{endpoint}",
            params={"qualified_name": "pkg.models.build_user", "max_depth": 1},
        )
        assert response.status_code == 200, (endpoint, response.text)
        assert "related_tests" not in response.json(), endpoint
        assert "related_tests" not in response.text, endpoint

    symbol = client.get(
        "/v1/projects/py-preserve/code/symbol",
        params={"qualified_name": "pkg.models.build_user"},
    )
    assert symbol.status_code == 200, symbol.text
    assert "related_tests" not in symbol.json()
