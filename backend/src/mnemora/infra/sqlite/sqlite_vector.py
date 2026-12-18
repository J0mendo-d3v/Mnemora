"""Lazy loader for the SQLite-Vector native extension (spec 9.3)."""

import sqlite3
from importlib.resources import files

MODULE_NAME = "sqlite_vector"


def vector_extension_path() -> str:
    """Return the packaged extension path.

    The filename carries no suffix; SQLite appends the platform suffix (`.so`).
    """
    return str(files(MODULE_NAME).joinpath("binaries", "vector"))


def load_vector_extension(connection: sqlite3.Connection) -> None:
    """Enable and load the SQLite-Vector extension on one connection."""
    connection.enable_load_extension(True)
    try:
        connection.load_extension(vector_extension_path())
    finally:
        connection.enable_load_extension(False)


def vector_version(connection: sqlite3.Connection) -> str:
    """Return the loaded SQLite-Vector version string."""
    row = connection.execute("SELECT vector_version()").fetchone()
    if row is None:
        raise sqlite3.OperationalError("vector_version() returned no rows")
    return str(row[0])
