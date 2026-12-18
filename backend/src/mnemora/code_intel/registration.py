"""Authorized project root registration and path containment (S12, D5)."""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from mnemora.code_intel.filesystem import RepositoryFileSystem
from mnemora.code_intel.kinds import Language
from mnemora.code_intel.paths import validate_relative_path

SYSTEM_ROOT_PATHS: tuple[str, ...] = (
    "/etc",
    "/proc",
    "/sys",
    "/dev",
    "/boot",
    "/run",
    "/var",
    "/usr",
    "/bin",
    "/sbin",
    "/lib",
    "/lib64",
    "/root",
)
SENSITIVE_HOME_RELATIVE_PATHS: tuple[str, ...] = (
    ".ssh",
    ".gnupg",
    ".aws",
    ".config",
    ".local/share/mnemora",
)


class ProjectRootNotAllowedError(ValueError):
    """Raised when a canonical root violates the authorized-root policy (S12)."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(f"project root not allowed: {reason}")


class PathContainmentError(ValueError):
    """Raised when a path resolves outside the authorized project root."""


@dataclass(frozen=True, slots=True)
class RegisteredProject:
    """A project whose root is canonicalized and authorized for read-only access."""

    tenant_id: str
    project_id: str
    canonical_root: str
    languages: tuple[Language, ...] = ()
    extra_ignores: tuple[str, ...] = ()


def _has_relative_segment(path: str) -> bool:
    return any(segment in (".", "..") for segment in path.split("/"))


def is_within_root(canonical_root: str, candidate: str) -> bool:
    """Return True when `candidate` is a clean absolute path inside `canonical_root`."""
    root_path = PurePosixPath(canonical_root)
    candidate_path = PurePosixPath(candidate)
    if not root_path.is_absolute() or not candidate_path.is_absolute():
        return False
    if _has_relative_segment(canonical_root) or _has_relative_segment(candidate):
        return False
    return candidate_path.is_relative_to(root_path)


def resolve_contained_path(
    canonical_root: str,
    relative_path: str,
    file_system: RepositoryFileSystem,
) -> str:
    """Resolve a repository-relative path and prove it stays under the root.

    Rejects `..` and absolute inputs through `validate_relative_path`, then
    canonicalizes the joined path so symlink escapes outside the authorized
    root are rejected before any read.
    """
    checked = validate_relative_path(relative_path)
    if not PurePosixPath(canonical_root).is_absolute() or _has_relative_segment(canonical_root):
        raise ValueError("canonical_root must be a clean absolute path")
    candidate = str(PurePosixPath(canonical_root) / checked)
    resolved = file_system.canonicalize(candidate)
    if not is_within_root(canonical_root, resolved):
        raise PathContainmentError(
            f"path {relative_path!r} resolves outside the authorized root {canonical_root!r}"
        )
    return resolved


def _is_same_or_within(base: PurePosixPath, candidate: PurePosixPath) -> bool:
    return candidate == base or candidate.is_relative_to(base)


class ProjectRegistration:
    """Registers authorized project roots with realpath canonicalization (D5)."""

    def __init__(
        self,
        file_system: RepositoryFileSystem,
        *,
        allowed_roots: Sequence[str | Path] = (),
        home_directory: str | Path | None = None,
        database_path: str | Path | None = None,
    ) -> None:
        self._file_system = file_system
        self._allowed_roots = tuple(str(item) for item in allowed_roots)
        self._home_directory = (
            str(home_directory) if home_directory is not None else str(Path.home())
        )
        self._database_path = None if database_path is None else str(database_path)

    def _canonical_pure(self, value: str) -> PurePosixPath:
        return PurePosixPath(self._file_system.canonicalize(value))

    def _check_root_policy(self, canonical_root: str) -> None:
        root_path = PurePosixPath(canonical_root)
        if root_path == PurePosixPath("/"):
            raise ProjectRootNotAllowedError("filesystem root")
        for blocked in SYSTEM_ROOT_PATHS:
            if _is_same_or_within(PurePosixPath(blocked), root_path):
                raise ProjectRootNotAllowedError("system directory")
        home_path = self._canonical_pure(self._home_directory)
        if root_path == home_path:
            raise ProjectRootNotAllowedError("home directory")
        for relative in SENSITIVE_HOME_RELATIVE_PATHS:
            sensitive = self._canonical_pure(str(home_path / relative))
            if _is_same_or_within(sensitive, root_path):
                raise ProjectRootNotAllowedError("sensitive directory")
        if self._database_path is not None:
            database_dir = self._canonical_pure(str(Path(self._database_path).parent))
            if root_path == database_dir:
                raise ProjectRootNotAllowedError("database directory")
        if self._allowed_roots:
            allowed = [self._canonical_pure(item) for item in self._allowed_roots]
            if not any(_is_same_or_within(entry, root_path) for entry in allowed):
                raise ProjectRootNotAllowedError("outside allowed roots")

    def register(
        self,
        *,
        tenant_id: str,
        project_id: str,
        root: str,
        languages: Sequence[Language] = (),
        extra_ignores: Sequence[str] = (),
    ) -> RegisteredProject:
        if not tenant_id:
            raise ValueError("tenant_id must be non-empty")
        if not project_id:
            raise ValueError("project_id must be non-empty")
        if not root:
            raise ValueError("authorized root must be non-empty")

        canonical_root = self._file_system.canonicalize(root)
        if not PurePosixPath(canonical_root).is_absolute() or _has_relative_segment(canonical_root):
            raise ValueError(f"authorized root {root!r} does not canonicalize to an absolute path")
        self._check_root_policy(canonical_root)
        if not self._file_system.is_directory(canonical_root):
            raise ValueError(f"authorized root {root!r} does not exist or is not a directory")

        deduped_languages = tuple(dict.fromkeys(languages))
        deduped_ignores: list[str] = []
        for pattern in extra_ignores:
            if not isinstance(pattern, str) or not pattern.strip() or "\x00" in pattern:
                raise ValueError("extra ignore patterns must be non-empty strings")
            if pattern not in deduped_ignores:
                deduped_ignores.append(pattern)

        return RegisteredProject(
            tenant_id=tenant_id,
            project_id=project_id,
            canonical_root=canonical_root,
            languages=deduped_languages,
            extra_ignores=tuple(deduped_ignores),
        )

    def resolve_contained_path(self, project: RegisteredProject, relative_path: str) -> str:
        """Re-check containment for one file access under an already registered root."""
        return resolve_contained_path(project.canonical_root, relative_path, self._file_system)
