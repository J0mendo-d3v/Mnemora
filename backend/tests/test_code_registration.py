"""Tests for authorized project registration and path containment (S12, D5)."""

import os
from pathlib import Path

import pytest

from mnemora.code_intel import Language
from mnemora.code_intel.filesystem import LocalFileSystem
from mnemora.code_intel.registration import (
    PathContainmentError,
    ProjectRegistration,
    is_within_root,
    resolve_contained_path,
)

TENANT = "default"
PROJECT = "proj-1"


def test_register_canonicalizes_root_and_validates_directory(tmp_path: Path) -> None:
    project_root = tmp_path / "project"
    project_root.mkdir()
    (project_root / "app").mkdir()
    alias = tmp_path / "alias"
    os.symlink(project_root, alias)
    registry = ProjectRegistration(LocalFileSystem())

    registered = registry.register(
        tenant_id=TENANT,
        project_id=PROJECT,
        root=str(alias),
        languages=(Language.PYTHON, Language.TYPESCRIPT, Language.PYTHON),
        extra_ignores=("generated/**", "snapshots/", "snapshots/"),
    )

    assert registered.tenant_id == TENANT
    assert registered.project_id == PROJECT
    assert registered.canonical_root == str(project_root.resolve())
    assert registered.languages == (Language.PYTHON, Language.TYPESCRIPT)
    assert registered.extra_ignores == ("generated/**", "snapshots/")

    defaults = registry.register(tenant_id=TENANT, project_id=PROJECT, root=str(project_root))
    assert defaults.languages == ()
    assert defaults.extra_ignores == ()


def test_register_rejects_missing_file_root_and_invalid_identity(tmp_path: Path) -> None:
    registry = ProjectRegistration(LocalFileSystem())
    root = tmp_path / "project"
    root.mkdir()
    file_path = tmp_path / "not-a-dir.py"
    file_path.write_text("x = 1\n", encoding="utf-8")

    with pytest.raises(ValueError, match="directory"):
        registry.register(tenant_id=TENANT, project_id=PROJECT, root=str(tmp_path / "missing"))
    with pytest.raises(ValueError, match="directory"):
        registry.register(tenant_id=TENANT, project_id=PROJECT, root=str(file_path))
    with pytest.raises(ValueError):
        registry.register(tenant_id="", project_id=PROJECT, root=str(root))
    with pytest.raises(ValueError):
        registry.register(tenant_id=TENANT, project_id="", root=str(root))
    with pytest.raises(ValueError):
        registry.register(tenant_id=TENANT, project_id=PROJECT, root="")
    with pytest.raises(ValueError):
        registry.register(
            tenant_id=TENANT,
            project_id=PROJECT,
            root=str(root),
            extra_ignores=("",),
        )


def test_is_within_root_compares_canonical_absolute_paths() -> None:
    root = "/tmp/authorized-root"
    assert is_within_root(root, "/tmp/authorized-root") is True
    assert is_within_root(root, "/tmp/authorized-root/app/main.py") is True
    assert is_within_root(root, "/tmp/authorized-root2/app/main.py") is False
    assert is_within_root(root, "/tmp/authorized-root/../etc/passwd") is False
    assert is_within_root(root, "/tmp/authorized-root/./app/main.py") is False
    assert is_within_root(root, "app/main.py") is False
    assert is_within_root("relative-root", "/tmp/relative-root/app.py") is False


def test_resolve_contained_path_rejects_traversal_absolute_and_symlink_escape(
    tmp_path: Path,
) -> None:
    root = tmp_path / "root"
    (root / "app").mkdir(parents=True)
    main = root / "app" / "main.py"
    main.write_text("x = 1\n", encoding="utf-8")
    outside = tmp_path / "outside.py"
    outside.write_text("secret = 1\n", encoding="utf-8")
    os.symlink(outside, root / "escape.py")
    os.symlink(main, root / "inside_link.py")
    file_system = LocalFileSystem()
    canonical_root = file_system.canonicalize(str(root))

    assert resolve_contained_path(
        canonical_root, "app/main.py", file_system
    ) == file_system.canonicalize(str(main))
    assert resolve_contained_path(
        canonical_root, "inside_link.py", file_system
    ) == file_system.canonicalize(str(main))

    for bad_path in (
        "",
        "..",
        "../outside.py",
        "app/../app/main.py",
        "app/../../outside.py",
        "/etc/passwd",
        "app\\main.py",
    ):
        with pytest.raises(ValueError):
            resolve_contained_path(canonical_root, bad_path, file_system)

    with pytest.raises(PathContainmentError):
        resolve_contained_path(canonical_root, "escape.py", file_system)
