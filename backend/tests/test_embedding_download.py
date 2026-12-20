"""Manifest-driven selective model download tests without network (D2, S3)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from mnemora.embeddings.manifest import load_manifest
from mnemora.infra.embeddings import download


def _write_manifest(tmp_path: Path) -> tuple[Path, dict[str, bytes]]:
    payloads = {
        "config.json": b'{"hidden_size": 384}',
        "onnx/model.onnx": b"fake-weights",
    }
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                "model": {
                    "id": "tiny-model",
                    "repo_id": "example/tiny-model",
                    "revision": "c" * 40,
                    "dimensions": 384,
                },
                "installed_size_bytes": sum(len(value) for value in payloads.values()),
                "files": [
                    {
                        "path": path,
                        "size_bytes": len(value),
                        "sha256": hashlib.sha256(value).hexdigest(),
                        "role": "test",
                    }
                    for path, value in payloads.items()
                ],
            }
        ),
        encoding="utf-8",
    )
    return manifest_path, payloads


def test_fetch_downloads_only_manifest_files_and_verifies_sha256(tmp_path: Path) -> None:
    manifest_path, payloads = _write_manifest(tmp_path)
    manifest = load_manifest(manifest_path)
    model_root = tmp_path / "models"
    calls: list[dict[str, object]] = []

    def fake_snapshot_download(**kwargs: object) -> str:
        calls.append(kwargs)
        local_dir = Path(str(kwargs["local_dir"]))
        for relative, content in payloads.items():
            destination = local_dir / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(content)
        return str(local_dir)

    target, issues = download.fetch_manifest_files(
        manifest, model_root, snapshot_download=fake_snapshot_download
    )

    assert target == model_root / "tiny-model" / ("c" * 40)
    assert issues == ()
    assert calls == [
        {
            "repo_id": "example/tiny-model",
            "revision": "c" * 40,
            "local_dir": str(target),
            "allow_patterns": list(payloads),
        }
    ]
    assert sorted(path.name for path in target.iterdir()) == ["config.json", "onnx"]


def test_fetch_reports_sha256_mismatch_without_hiding_files(tmp_path: Path) -> None:
    manifest_path, payloads = _write_manifest(tmp_path)
    manifest = load_manifest(manifest_path)
    model_root = tmp_path / "models"

    def tampering_download(**kwargs: object) -> str:
        local_dir = Path(str(kwargs["local_dir"]))
        for relative, content in payloads.items():
            destination = local_dir / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(content if relative != "onnx/model.onnx" else b"tampered!")
        return str(local_dir)

    target, issues = download.fetch_manifest_files(
        manifest, model_root, snapshot_download=tampering_download
    )

    assert target.is_dir()
    assert len(issues) >= 1
    assert any("onnx/model.onnx" in issue for issue in issues)


def test_cli_exits_cleanly_after_verified_download(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    manifest_path, payloads = _write_manifest(tmp_path)
    model_root = tmp_path / "models"

    def fake_default(**kwargs: object) -> str:
        local_dir = Path(str(kwargs["local_dir"]))
        for relative, content in payloads.items():
            destination = local_dir / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(content)
        return str(local_dir)

    monkeypatch.setattr(download, "_default_snapshot_download", fake_default)

    exit_code = download.main(["--manifest", str(manifest_path), "--model-root", str(model_root)])

    assert exit_code == 0
    captured = capsys.readouterr()
    assert "Downloaded and verified 2 files" in captured.out
    assert "tiny-model" in captured.out


def test_cli_fails_when_downloaded_file_fails_verification(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    manifest_path, payloads = _write_manifest(tmp_path)
    model_root = tmp_path / "models"

    def bad_default(**kwargs: object) -> str:
        local_dir = Path(str(kwargs["local_dir"]))
        for relative in payloads:
            destination = local_dir / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(b"wrong")
        return str(local_dir)

    monkeypatch.setattr(download, "_default_snapshot_download", bad_default)

    exit_code = download.main(["--manifest", str(manifest_path), "--model-root", str(model_root)])

    assert exit_code == 1
    captured = capsys.readouterr()
    assert "Model verification failed" in captured.err
