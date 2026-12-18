"""Standalone migration script using a package re-export."""

from app import build_user


def run_migration() -> None:
    """Create the system user through the package re-export."""
    build_user("system")
