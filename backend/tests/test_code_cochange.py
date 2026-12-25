"""Tests for the optional read-only co-change signal derived from git history (S2)."""

from __future__ import annotations

import json
import os
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from code_api_support import register_and_index, write_clean_project
from mnemora.api import create_app
from mnemora.code_intel.cochange import (
    CO_CHANGE_LABEL,
    CO_CHANGE_LAST_COMMITS,
    CO_CHANGE_MAX_FILES,
    CO_CHANGE_MAX_OUTPUT_BYTES,
    CO_CHANGE_MAX_PATHS,
    CO_CHANGE_MIN_COMMITS,
    REASON_GIT_FAILED,
    REASON_GIT_UNAVAILABLE,
    REASON_NO_CHANGE,
    REASON_NO_HISTORY,
    REASON_NOT_A_REPOSITORY,
    REASON_PATH_OUTSIDE_ROOT,
    REASON_SHALLOW_HISTORY,
    CoChangeService,
)
from mnemora.code_intel.filesystem import LocalFileSystem
from mnemora.code_intel.registration import ProjectRegistration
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


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        env=GIT_ENV,
    )


def _init_repo(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    _git(root, "init", "-q")
    return root


def _commit(repo: Path, message: str, *paths: str) -> None:
    for name in paths:
        target = repo / name
        target.parent.mkdir(parents=True, exist_ok=True)
        existing = target.read_text(encoding="utf-8") if target.exists() else ""
        target.write_text(existing + f"# {message}\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", message)


def _project(root: Path) -> object:
    return ProjectRegistration(LocalFileSystem()).register(
        tenant_id="default",
        project_id="proj",
        root=str(root),
    )


def _service() -> CoChangeService:
    return CoChangeService()


def test_module_constants_pin_the_spec_bounds() -> None:
    assert CO_CHANGE_LAST_COMMITS == 30
    assert CO_CHANGE_MAX_PATHS == 64
    assert CO_CHANGE_MIN_COMMITS == 2
    assert CO_CHANGE_MAX_FILES == 5
    assert CO_CHANGE_MAX_OUTPUT_BYTES == 256 * 1024
    assert CO_CHANGE_LABEL == "weak"


def test_co_changed_files_need_two_commits_and_are_ordered_deterministically(
    tmp_path: Path,
) -> None:
    repo = _init_repo(tmp_path / "repo")
    _commit(repo, "c1", "a.py", "b.py", "c.py")
    _commit(repo, "c2", "a.py", "b.py", "d.py")
    _commit(repo, "c3", "a.py", "c.py")
    project = _project(repo)

    evidence = _service().evidence_for(project, "a.py")

    assert evidence.label == CO_CHANGE_LABEL
    assert evidence.reason is None
    assert evidence.inspected_commits == 3
    assert evidence.skipped_bulk_commits == 0
    assert [(item.path, item.commits) for item in evidence.files] == [
        ("b.py", 2),
        ("c.py", 2),
    ]


def test_single_shared_commit_is_below_the_threshold(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo")
    _commit(repo, "c1", "a.py", "b.py")
    project = _project(repo)

    evidence = _service().evidence_for(project, "a.py")

    assert evidence.files == ()
    assert evidence.reason == REASON_NO_CHANGE
    assert evidence.inspected_commits == 1
    assert evidence.label == CO_CHANGE_LABEL


def test_filenames_with_spaces_and_leading_newlines_are_parsed_exactly(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo")
    _commit(repo, "c1", "a.py", "sp ace.py", "\nlead.py")
    _commit(repo, "c2", "a.py", "sp ace.py", "\nlead.py")
    project = _project(repo)

    evidence = _service().evidence_for(project, "a.py")

    assert [(item.path, item.commits) for item in evidence.files] == [
        ("\nlead.py", 2),
        ("sp ace.py", 2),
    ]


def test_empty_commits_are_inspected_but_add_nothing(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo")
    _commit(repo, "c1", "a.py", "b.py")
    _commit(repo, "c2", "a.py", "b.py")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "empty")
    project = _project(repo)

    evidence = _service().evidence_for(project, "a.py")

    assert [(item.path, item.commits) for item in evidence.files] == [("b.py", 2)]
    assert evidence.inspected_commits == 3
    assert evidence.skipped_bulk_commits == 0


def test_anchor_never_lists_itself(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo")
    _commit(repo, "c1", "a.py", "b.py")
    _commit(repo, "c2", "a.py", "b.py")
    project = _project(repo)

    evidence = _service().evidence_for(project, "a.py")

    assert [item.path for item in evidence.files] == ["b.py"]


def test_commit_touching_more_than_64_paths_is_skipped(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo")
    _commit(repo, "c1", "a.py", "b.py")
    _commit(repo, "c2", "a.py", "b.py")
    bulk = ["a.py", "b.py", *(f"bulk{i}.py" for i in range(63))]
    assert len(bulk) == 65
    _commit(repo, "c3", *bulk)
    project = _project(repo)

    evidence = _service().evidence_for(project, "a.py")

    assert evidence.skipped_bulk_commits == 1
    assert evidence.inspected_commits == 2
    assert [(item.path, item.commits) for item in evidence.files] == [("b.py", 2)]


def test_commit_touching_exactly_64_paths_is_counted(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo")
    _commit(repo, "c1", "a.py", "x.py")
    _commit(repo, "c2", "a.py", "x.py")
    edge = ["a.py", "x.py", *(f"edge{i}.py" for i in range(62))]
    assert len(edge) == 64
    _commit(repo, "c3", *edge)
    project = _project(repo)

    evidence = _service().evidence_for(project, "a.py")

    assert evidence.skipped_bulk_commits == 0
    assert evidence.inspected_commits == 3
    assert [(item.path, item.commits) for item in evidence.files] == [("x.py", 3)]


def test_only_the_last_thirty_commits_are_inspected(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo")
    for index in range(5):
        _commit(repo, f"old{index}", "a.py", "old.py")
    for index in range(30):
        _commit(repo, f"recent{index}", "recent.py")
    project = _project(repo)

    evidence = _service().evidence_for(project, "a.py")

    assert evidence.files == ()
    assert evidence.reason == REASON_NO_CHANGE
    assert evidence.inspected_commits == 30


def test_at_most_five_files_are_returned(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo")
    names = [f"f{index}.py" for index in range(7)]
    _commit(repo, "c1", "a.py", *names)
    _commit(repo, "c2", "a.py", *names)
    project = _project(repo)

    evidence = _service().evidence_for(project, "a.py")

    assert [(item.path, item.commits) for item in evidence.files] == [
        ("f0.py", 2),
        ("f1.py", 2),
        ("f2.py", 2),
        ("f3.py", 2),
        ("f4.py", 2),
    ]


def test_renames_are_not_followed(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo")
    _commit(repo, "c1", "a.py", "b.py")
    _commit(repo, "c2", "a.py", "b.py")
    _git(repo, "mv", "b.py", "b2.py")
    _commit(repo, "c3", "a.py")
    project = _project(repo)

    evidence = _service().evidence_for(project, "a.py")

    assert [(item.path, item.commits) for item in evidence.files] == [("b.py", 3)]


def test_shallow_clone_returns_the_shallow_reason(tmp_path: Path) -> None:
    origin = _init_repo(tmp_path / "origin")
    _commit(origin, "c1", "a.py", "b.py")
    _commit(origin, "c2", "a.py", "b.py")
    clone = tmp_path / "clone"
    subprocess.run(
        ["git", "clone", "-q", "--depth", "1", f"file://{origin}", str(clone)],
        check=True,
        capture_output=True,
        env=GIT_ENV,
    )
    project = _project(clone)

    evidence = _service().evidence_for(project, "a.py")

    assert evidence.files == ()
    assert evidence.reason == REASON_SHALLOW_HISTORY


def test_repository_without_commits_returns_the_no_history_reason(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "empty")
    (repo / "a.py").write_text("# a\n", encoding="utf-8")
    project = _project(repo)

    evidence = _service().evidence_for(project, "a.py")

    assert evidence.files == ()
    assert evidence.reason == REASON_NO_HISTORY


def test_missing_git_binary_returns_the_unavailable_reason(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo")
    _commit(repo, "c1", "a.py", "b.py")
    project = _project(repo)

    evidence = CoChangeService(git_executable="/nonexistent/git-binary").evidence_for(
        project, "a.py"
    )

    assert evidence.files == ()
    assert evidence.reason == REASON_GIT_UNAVAILABLE


def test_directory_that_is_not_a_repository_returns_the_reason(tmp_path: Path) -> None:
    root = tmp_path / "plain"
    root.mkdir()
    (root / "a.py").write_text("# a\n", encoding="utf-8")
    project = _project(root)

    evidence = _service().evidence_for(project, "a.py")

    assert evidence.files == ()
    assert evidence.reason == REASON_NOT_A_REPOSITORY


def test_subdirectory_of_a_repository_is_not_treated_as_a_repository(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo")
    _commit(repo, "c1", "sub/a.py", "sub/b.py")
    _commit(repo, "c2", "sub/a.py", "sub/b.py")
    project = _project(repo / "sub")

    evidence = _service().evidence_for(project, "a.py")

    assert evidence.files == ()
    assert evidence.reason == REASON_NOT_A_REPOSITORY


def test_path_escaping_the_root_is_rejected_before_any_process_runs(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo")
    _commit(repo, "c1", "a.py", "b.py")
    _commit(repo, "c2", "a.py", "b.py")
    outside = tmp_path / "outside.py"
    outside.write_text("# outside\n", encoding="utf-8")
    (repo / "link.py").symlink_to(outside)
    spy = tmp_path / "spy-git"
    marker = tmp_path / "spy-ran"
    spy.write_text(
        f"#!/bin/sh\necho ran >> {marker}\nexit 1\n",
        encoding="utf-8",
    )
    spy.chmod(0o755)
    project = _project(repo)
    service = CoChangeService(git_executable=str(spy))

    for bad in ("../outside.py", "/etc/passwd", "link.py", "", "a.py/../../x.py"):
        evidence = service.evidence_for(project, bad)
        assert evidence.files == (), bad
        assert evidence.reason == REASON_PATH_OUTSIDE_ROOT, bad

    assert not marker.exists()


def test_git_runs_with_fixed_argv_sanitized_env_and_inside_the_root(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo")
    _commit(repo, "c1", "a.py", "b.py")
    _commit(repo, "c2", "a.py", "b.py")
    real_git = subprocess.run(
        ["sh", "-c", "command -v git"], check=True, capture_output=True, text=True
    ).stdout.strip()
    log = tmp_path / "spy-log.jsonl"
    wrapper = tmp_path / "spy-git"
    wrapper.write_text(
        "#!/usr/bin/env python3\n"
        "import json, os, subprocess, sys\n"
        f"with open({str(log)!r}, 'a', encoding='utf-8') as handle:\n"
        "    handle.write(json.dumps({\n"
        "        'argv': sys.argv[1:],\n"
        "        'cwd': os.getcwd(),\n"
        "        'env': dict(os.environ),\n"
        "    }) + '\\n')\n"
        f"os.execv({real_git!r}, [{real_git!r}] + sys.argv[1:])\n",
        encoding="utf-8",
    )
    wrapper.chmod(0o755)
    project = _project(repo)

    evidence = CoChangeService(git_executable=str(wrapper)).evidence_for(project, "a.py")

    assert evidence.reason is None
    calls = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert calls
    for call in calls:
        assert call["cwd"] == str(repo)
        assert call["argv"][:3] == ["--no-pager", "-C", str(repo)]
        joined = " ".join(call["argv"])
        assert ";" not in joined
        assert "|" not in joined
        assert "$(" not in joined
        assert "&&" not in joined
        env = call["env"]
        assert env["GIT_CONFIG_NOSYSTEM"] == "1"
        assert env["GIT_CONFIG_GLOBAL"] == os.devnull
        assert env["GIT_TERMINAL_PROMPT"] == "0"
        assert env["GIT_OPTIONAL_LOCKS"] == "0"
        assert env["GIT_CEILING_DIRECTORIES"] == str(repo.parent)
        assert env["LC_ALL"] == "C"
        assert env["HOME"] == str(repo)
        assert env["GIT_NO_LAZY_FETCH"] == "1"
        for pin in (
            "protocol.allow=never",
            "credential.helper=",
            "core.askPass=",
            "core.sshCommand=",
            "transfer.credentialsInUrl=die",
        ):
            assert pin in call["argv"]
        for forbidden in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_CONFIG", "GIT_SSH"):
            assert forbidden not in env
    log_calls = [call for call in calls if "log" in call["argv"]]
    assert len(log_calls) == 1
    assert "--no-textconv" in log_calls[0]["argv"]
    assert "--no-ext-diff" in log_calls[0]["argv"]
    assert "--no-renames" in log_calls[0]["argv"]
    assert "--name-only" in log_calls[0]["argv"]
    assert "--" not in log_calls[0]["argv"]


def test_repository_config_cannot_execute_code_during_the_log_walk(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo")
    marker = tmp_path / "executed"
    tool = tmp_path / "tool.sh"
    tool.write_text(f"#!/bin/sh\necho ran >> {marker}\necho filtered\n", encoding="utf-8")
    tool.chmod(0o755)
    _commit(repo, "c1", "a.py", "b.py")
    (repo / ".gitattributes").write_text("*.py diff=evil\n", encoding="utf-8")
    _commit(repo, "c2", "a.py", "b.py")
    hooks = repo / ".git" / "hooks"
    hooks.mkdir(parents=True, exist_ok=True)
    hook = hooks / "post-checkout"
    hook.write_text(f"#!/bin/sh\necho ran >> {marker}\n", encoding="utf-8")
    hook.chmod(0o755)
    # Configure repository-controlled programs after every setup command so
    # only the co-change walk can trigger them.
    _git(repo, "config", "diff.external", str(tool))
    _git(repo, "config", "core.fsmonitor", str(tool))
    _git(repo, "config", "diff.evil.textconv", str(tool))
    _git(repo, "config", "core.hooksPath", str(hooks))
    project = _project(repo)

    evidence = CoChangeService().evidence_for(project, "a.py")

    assert evidence.reason is None
    assert not marker.exists()


def test_promisor_remote_cannot_fetch_a_missing_object_during_the_log_walk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _init_repo(tmp_path / "repo")
    _commit(repo, "c1", "sub/a.py", "b.py")
    _commit(repo, "c2", "sub/a.py", "b.py")
    tree = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD:sub"],
        check=True,
        capture_output=True,
        text=True,
        env=GIT_ENV,
    ).stdout.strip()
    marker = tmp_path / "fetch-invoked"
    helpers = tmp_path / "bin"
    helpers.mkdir()
    helper = helpers / "git-remote-evil"
    helper.write_text(f"#!/bin/sh\necho invoked >> {marker}\nexit 1\n", encoding="utf-8")
    helper.chmod(0o755)
    monkeypatch.setenv("PATH", f"{helpers}{os.pathsep}{os.environ['PATH']}")
    _git(repo, "config", "core.repositoryformatversion", "1")
    _git(repo, "config", "extensions.partialClone", "origin")
    _git(repo, "config", "remote.origin.promisor", "true")
    _git(repo, "config", "remote.origin.partialclonefilter", "blob:none")
    _git(repo, "config", "remote.origin.url", "evil::x")
    (repo / ".git" / "objects" / tree[:2] / tree[2:]).unlink()
    project = _project(repo)

    evidence = _service().evidence_for(project, "sub/a.py")

    assert not marker.exists()
    assert evidence.files == ()
    assert evidence.reason == REASON_GIT_FAILED


def test_a_hanging_git_process_is_bounded_by_the_timeout(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo")
    _commit(repo, "c1", "a.py", "b.py")
    hang = tmp_path / "hang-git"
    hang.write_text("#!/bin/sh\nsleep 30\n", encoding="utf-8")
    hang.chmod(0o755)
    project = _project(repo)

    started = time.monotonic()
    evidence = CoChangeService(git_executable=str(hang), timeout_seconds=0.2).evidence_for(
        project, "a.py"
    )
    elapsed = time.monotonic() - started

    assert evidence.files == ()
    assert evidence.reason == REASON_GIT_FAILED
    assert elapsed < 5.0


def test_oversized_git_output_is_rejected(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo")
    _commit(repo, "c1", "a.py", "b.py")
    flood = tmp_path / "flood-git"
    flood.write_text(
        "#!/usr/bin/env python3\nimport sys\nsys.stdout.write('a' * 200000)\n",
        encoding="utf-8",
    )
    flood.chmod(0o755)
    project = _project(repo)

    started = time.monotonic()
    evidence = CoChangeService(git_executable=str(flood), max_output_bytes=1024).evidence_for(
        project, "a.py"
    )
    elapsed = time.monotonic() - started

    assert evidence.files == ()
    assert evidence.reason == REASON_GIT_FAILED
    assert elapsed < 5.0


@pytest.fixture
def client(tmp_settings: Settings) -> Iterator[TestClient]:
    app = create_app(tmp_settings)
    with TestClient(app, base_url="http://127.0.0.1") as test_client:
        yield test_client


def _committed_project(root: Path) -> Path:
    _init_repo(root)
    write_clean_project(root)
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "c1")
    for name in ("pkg/models.py", "pkg/services.py"):
        target = root / name
        target.write_text(target.read_text(encoding="utf-8") + "\n# c2\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "c2")
    return root


def test_impact_response_exposes_the_optional_co_change_block(
    client: TestClient, tmp_settings: Settings
) -> None:
    root = _committed_project(tmp_settings.database_path.parent / "cochange-src")
    register_and_index(
        client,
        project_id="cochange",
        root=root,
        languages=["python"],
    )

    response = client.get(
        "/v1/projects/cochange/code/impact",
        params={"qualified_name": "pkg.models.User", "max_depth": 1},
    )
    assert response.status_code == 200, response.text
    body = response.json()

    co_changed = body["co_changed"]
    assert co_changed["label"] == "weak"
    assert co_changed["reason"] is None
    assert co_changed["files"] == [{"path": "pkg/services.py", "commits": 2}]
    assert co_changed["inspected_commits"] == 2
    assert co_changed["skipped_bulk_commits"] == 0
    assert body["root"]["file_path"] == "pkg/models.py"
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


def test_other_graph_endpoints_keep_their_existing_response_shape(
    client: TestClient, tmp_settings: Settings
) -> None:
    root = _committed_project(tmp_settings.database_path.parent / "preserve-src")
    register_and_index(
        client,
        project_id="preserve",
        root=root,
        languages=["python"],
    )

    callees = client.get(
        "/v1/projects/preserve/code/callees",
        params={"qualified_name": "pkg.main.main", "max_depth": 1},
    )
    assert callees.status_code == 200, callees.text
    callees_body = callees.json()
    assert "co_changed" not in callees_body
    assert set(callees_body) == {
        "direction",
        "edge_kinds",
        "root",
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
    }
    assert callees_body["bounds"] == {"max_depth": 1, "max_nodes": 200, "max_edges": 500}
    assert any(item["edge_kind"] == "CALLS" for item in callees_body["relations"])


def test_impact_response_reports_a_reason_when_no_signal_is_available(
    client: TestClient, tmp_settings: Settings
) -> None:
    root = tmp_settings.database_path.parent / "plain-src"
    root.mkdir(parents=True, exist_ok=True)
    write_clean_project(root)
    register_and_index(
        client,
        project_id="plain",
        root=root,
        languages=["python"],
    )

    response = client.get(
        "/v1/projects/plain/code/impact",
        params={"qualified_name": "pkg.models.User", "max_depth": 1},
    )
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["co_changed"] == {
        "label": "weak",
        "files": [],
        "reason": REASON_NOT_A_REPOSITORY,
        "inspected_commits": 0,
        "skipped_bulk_commits": 0,
    }
