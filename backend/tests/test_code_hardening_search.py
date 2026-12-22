"""Regression tests for bounded search path_prefix validation (S10, S13)."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from code_api_support import setup_corpus
from mnemora.api import create_app
from mnemora.code_intel.queries import CodeQueryService
from mnemora.code_intel.query_ports import CodeQueryValidationError
from mnemora.code_intel.registration import RegisteredProject
from mnemora.config.settings import Settings

BAD_PREFIXES = (
    "../../etc",
    "/etc/passwd",
    "a/b/../../..",
    "../outside.py",
    "app//services.py",
    "app/services.py/",
)


@pytest.fixture
def client(tmp_settings: Settings) -> Iterator[TestClient]:
    app = create_app(tmp_settings)
    with TestClient(app, base_url="http://127.0.0.1") as test_client:
        yield test_client


@pytest.mark.parametrize("path_prefix", BAD_PREFIXES)
def test_search_rejects_invalid_path_prefix_over_http(
    client: TestClient, tmp_settings: Settings, path_prefix: str
) -> None:
    setup_corpus(client, tmp_settings, "python_project")
    response = client.get(
        "/v1/projects/python_project/code/search",
        params={"q": "User", "path_prefix": path_prefix},
    )
    assert response.status_code == 422, response.text
    assert set(response.json()) == {"detail"}
    assert isinstance(response.json()["detail"], str)
    assert "invalid path_prefix:" in response.json()["detail"]


class _UnusedReadPort:
    def search_symbols(self, *args: object, **kwargs: object) -> object:
        del args, kwargs
        raise AssertionError("read port must not be called for an invalid path_prefix")

    def __getattr__(self, name: str) -> object:
        del name
        raise AssertionError("read port must not be called for an invalid path_prefix")


class _UnusedFreshness:
    def check(self, project: RegisteredProject) -> object:
        raise AssertionError("freshness must not be called for an invalid path_prefix")


@pytest.mark.parametrize("path_prefix", BAD_PREFIXES)
def test_query_service_rejects_invalid_path_prefix(path_prefix: str) -> None:
    service = CodeQueryService(
        read_port=_UnusedReadPort(),  # type: ignore[arg-type]
        freshness=_UnusedFreshness(),  # type: ignore[arg-type]
    )
    project = RegisteredProject(tenant_id="default", project_id="proj", canonical_root="/tmp/proj")
    with pytest.raises(CodeQueryValidationError, match="invalid path_prefix:"):
        service.search(project, query="User", path_prefix=path_prefix)
