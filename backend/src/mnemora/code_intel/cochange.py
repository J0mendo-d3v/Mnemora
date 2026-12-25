"""Optional read-only co-change evidence derived from local git history (S2).

The signal answers one question about a file inside an authorized project root:
which sibling files changed together with it in at least two of the last thirty
commits? It is advisory ("weak evidence") and never participates in graph
traversal, ranking or freshness.

Safety properties, all enforced here:

- git is invoked without a shell, with a fixed argument vector, a bounded
  timeout and a bounded amount of captured output;
- the working directory is the authorized root and the root must itself be the
  repository top level, so git never discovers a parent repository;
- the path is validated and canonicalized under the authorized root before any
  process starts;
- the environment is rebuilt from scratch (no inherited `GIT_*` variables, no
  user or system git configuration, prompts and optional locks disabled, lazy
  fetching disabled), and diffs/textconv/ext-diff, every transport protocol,
  credential helpers and repository-scoped askpass/ssh commands are disabled so
  repository configuration cannot cause code execution, a network fetch or a
  credential/transport command;
- any unavailable or unusable history yields no files plus a reason code.
"""

from __future__ import annotations

import os
import signal
import subprocess
import threading
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath

from mnemora.code_intel.filesystem import LocalFileSystem, RepositoryFileSystem
from mnemora.code_intel.registration import RegisteredProject, resolve_contained_path

CO_CHANGE_LAST_COMMITS = 30
CO_CHANGE_MAX_PATHS = 64
CO_CHANGE_MIN_COMMITS = 2
CO_CHANGE_MAX_FILES = 5
CO_CHANGE_MAX_OUTPUT_BYTES = 256 * 1024
CO_CHANGE_TIMEOUT_SECONDS = 5.0
CO_CHANGE_LABEL = "weak"

REASON_GIT_UNAVAILABLE = "git_unavailable"
REASON_NOT_A_REPOSITORY = "not_a_repository"
REASON_SHALLOW_HISTORY = "shallow_history"
REASON_NO_HISTORY = "no_history"
REASON_GIT_FAILED = "git_failed"
REASON_PATH_OUTSIDE_ROOT = "path_outside_root"
REASON_NO_CHANGE = "no_co_change"

_COMMIT_SEPARATOR = b"\x1e"
_FIELD_SEPARATOR = b"\x00"
# `-c` overrides come after `-C <root>` and disable anything that could execute
# repository-controlled programs, reach the network or invoke a credential or
# transport command during a read-only history walk. `protocol.allow=never`
# blocks every transport (so a promisor remote cannot fetch a missing object),
# and the empty values clear credential helpers plus repository-scoped askpass
# and ssh commands.
_HARDENING_ARGS: tuple[str, ...] = (
    "-c",
    "core.fsmonitor=false",
    "-c",
    "core.hooksPath=/dev/null",
    "-c",
    "diff.external=",
    "-c",
    "protocol.allow=never",
    "-c",
    "credential.helper=",
    "-c",
    "core.askPass=",
    "-c",
    "core.sshCommand=",
    "-c",
    "transfer.credentialsInUrl=die",
)


class _GitUnavailableError(Exception):
    """The git executable could not be started at all."""


class _GitFailedError(Exception):
    """git started but timed out, failed or produced too much output."""


@dataclass(frozen=True, slots=True)
class CoChangedFile:
    """One sibling file and the number of commits it shared with the anchor."""

    path: str
    commits: int


@dataclass(frozen=True, slots=True)
class CoChangeEvidence:
    """Co-change answer for one file: weak files plus a reason code when empty."""

    files: tuple[CoChangedFile, ...] = ()
    reason: str | None = None
    inspected_commits: int = 0
    skipped_bulk_commits: int = 0
    label: str = CO_CHANGE_LABEL


def _sanitized_env(canonical_root: str) -> dict[str, str]:
    """Build a minimal environment for git: no inherited `GIT_*` or user config."""
    env: dict[str, str] = {}
    for key in ("PATH", "SYSTEMROOT", "COMSPEC"):
        value = os.environ.get(key)
        if value:
            env[key] = value
    env.update(
        {
            "HOME": canonical_root,
            "LC_ALL": "C",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_OPTIONAL_LOCKS": "0",
            "GIT_NO_LAZY_FETCH": "1",
            "GIT_PAGER": "cat",
            "GIT_CEILING_DIRECTORIES": str(PurePosixPath(canonical_root).parent),
        }
    )
    return env


def _run_git(
    executable: str,
    args: Sequence[str],
    *,
    canonical_root: str,
    env: dict[str, str],
    timeout_seconds: float,
    max_output_bytes: int,
) -> tuple[int, bytes]:
    """Run one bounded git command without a shell; raise on timeout or overflow."""
    argv = [
        executable,
        "--no-pager",
        "-C",
        canonical_root,
        *_HARDENING_ARGS,
        *args,
    ]
    try:
        process = subprocess.Popen(
            argv,
            cwd=canonical_root,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            shell=False,
            start_new_session=True,
        )
    except (FileNotFoundError, PermissionError) as exc:
        raise _GitUnavailableError(str(exc)) from exc
    except OSError as exc:
        raise _GitFailedError(str(exc)) from exc

    collected: list[bytes] = []
    state = {"total": 0, "overflow": False}

    def _kill() -> None:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except (OSError, AttributeError):
            process.kill()

    def _drain() -> None:
        stream = process.stdout
        if stream is None:
            return
        try:
            while True:
                chunk = stream.read(65536)
                if not chunk:
                    break
                if state["total"] + len(chunk) > max_output_bytes:
                    state["overflow"] = True
                    _kill()
                    break
                collected.append(chunk)
                state["total"] += len(chunk)
        except (OSError, ValueError):
            return

    reader = threading.Thread(target=_drain, daemon=True)
    reader.start()
    try:
        exit_code = process.wait(timeout=timeout_seconds)
    except subprocess.TimeoutExpired as exc:
        _kill()
        process.wait()
        raise _GitFailedError("git timed out") from exc
    finally:
        reader.join(timeout=1.0)
    if state["overflow"]:
        raise _GitFailedError("git output exceeded the configured bound")
    return exit_code, b"".join(collected)


def _parse_log_records(payload: bytes) -> list[tuple[str, ...]]:
    """Split `--format=%x1e --name-only -z` output into per-commit path tuples."""
    commits: list[tuple[str, ...]] = []
    for record in payload.split(_COMMIT_SEPARATOR)[1:]:
        raw_fields = [item for item in record.split(_FIELD_SEPARATOR) if item]
        paths: list[str] = []
        for index, raw in enumerate(raw_fields):
            decoded = raw.decode("utf-8", errors="replace")
            if index == 0 and decoded.startswith("\n"):
                # git separates the format line from the file list with one
                # newline, so the first path keeps its own leading newline only.
                decoded = decoded[1:]
                if not decoded:
                    continue
            paths.append(decoded)
        commits.append(tuple(paths))
    return commits


class CoChangeService:
    """Read-only co-change evidence over the last commits of an authorized root."""

    def __init__(
        self,
        *,
        file_system: RepositoryFileSystem | None = None,
        git_executable: str = "git",
        timeout_seconds: float = CO_CHANGE_TIMEOUT_SECONDS,
        max_output_bytes: int = CO_CHANGE_MAX_OUTPUT_BYTES,
    ) -> None:
        self._file_system = file_system or LocalFileSystem()
        self._git_executable = git_executable
        self._timeout_seconds = timeout_seconds
        self._max_output_bytes = max_output_bytes

    def _git(
        self,
        project: RegisteredProject,
        args: Sequence[str],
        env: dict[str, str],
    ) -> tuple[int, bytes]:
        return _run_git(
            self._git_executable,
            args,
            canonical_root=project.canonical_root,
            env=env,
            timeout_seconds=self._timeout_seconds,
            max_output_bytes=self._max_output_bytes,
        )

    def _empty(self, reason: str) -> CoChangeEvidence:
        return CoChangeEvidence(reason=reason)

    def evidence_for(self, project: RegisteredProject, relative_path: str) -> CoChangeEvidence:
        """Return co-change evidence for one file, or empty evidence with a reason."""
        try:
            resolve_contained_path(project.canonical_root, relative_path, self._file_system)
        except ValueError:
            return self._empty(REASON_PATH_OUTSIDE_ROOT)

        env = _sanitized_env(project.canonical_root)
        try:
            exit_code, output = self._git(
                project,
                ("rev-parse", "--is-shallow-repository", "--show-toplevel"),
                env,
            )
            if exit_code != 0:
                return self._empty(REASON_NOT_A_REPOSITORY)
            lines = output.decode("utf-8", errors="replace").splitlines()
            if len(lines) < 2 or lines[1] != project.canonical_root:
                return self._empty(REASON_NOT_A_REPOSITORY)
            if lines[0].strip() == "true":
                return self._empty(REASON_SHALLOW_HISTORY)

            head_code, _ = self._git(project, ("rev-parse", "--verify", "--quiet", "HEAD"), env)
            if head_code != 0:
                return self._empty(REASON_NO_HISTORY)

            log_code, log_output = self._git(
                project,
                (
                    "log",
                    f"-n{CO_CHANGE_LAST_COMMITS}",
                    "--no-color",
                    "--no-show-signature",
                    "--no-ext-diff",
                    "--no-textconv",
                    "--no-renames",
                    "--name-only",
                    "-z",
                    "--format=%x1e",
                ),
                env,
            )
        except _GitUnavailableError:
            return self._empty(REASON_GIT_UNAVAILABLE)
        except _GitFailedError:
            return self._empty(REASON_GIT_FAILED)
        if log_code != 0:
            return self._empty(REASON_GIT_FAILED)

        return _summarize(relative_path, _parse_log_records(log_output))


def _summarize(anchor: str, commits: Sequence[tuple[str, ...]]) -> CoChangeEvidence:
    """Count sibling files per commit, skipping bulk commits and the anchor."""
    inspected = 0
    skipped_bulk = 0
    counts: dict[str, int] = {}
    for paths in commits:
        unique = tuple(dict.fromkeys(paths))
        if len(unique) > CO_CHANGE_MAX_PATHS:
            skipped_bulk += 1
            continue
        inspected += 1
        if anchor not in unique:
            continue
        for path in unique:
            if path == anchor:
                continue
            counts[path] = counts.get(path, 0) + 1
    ranked = sorted(
        (
            CoChangedFile(path=path, commits=count)
            for path, count in counts.items()
            if count >= CO_CHANGE_MIN_COMMITS
        ),
        key=lambda item: (-item.commits, item.path),
    )
    files = tuple(ranked[:CO_CHANGE_MAX_FILES])
    if not files:
        return CoChangeEvidence(
            files=(),
            reason=REASON_NO_CHANGE,
            inspected_commits=inspected,
            skipped_bulk_commits=skipped_bulk,
        )
    return CoChangeEvidence(
        files=files,
        reason=None,
        inspected_commits=inspected,
        skipped_bulk_commits=skipped_bulk,
    )
