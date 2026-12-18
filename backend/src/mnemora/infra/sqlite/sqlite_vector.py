"""Lazy loader for the SQLite-Vector native extension (spec 9.3).

Frozen contract of the tested extension version (`sqlite_vector` 1.2.0):

- `vector_version()` returns the loaded extension version string.
- `vector_init(table, column, 'type=FLOAT32,dimension=<n>,distance=COSINE')`
  registers the vector context for one connection and creates the
  `_sqliteai_vector` metadata table. The context is per connection, so it must
  be re-initialized after reopening the database or dropping that metadata
  table to rebuild the vector index from the stored BLOBs.
- `vector_full_scan(table, column, query_blob)` is an eponymous virtual table
  yielding `(id, distance)` where `id` is the source table's `rowid` and
  `distance` is the cosine distance (`1 - cosine similarity`) for the
  `distance=COSINE` option; callers join on `rowid` and order by `distance`.

`vector_quantize*`, `vector_full_scan_stream*` and the other helpers existing in
1.2.0 are intentionally not used by the exact-search adapter.
"""

import sqlite3
from importlib.resources import files

MODULE_NAME = "sqlite_vector"
TESTED_EXTENSION_VERSION = "1.2.0"
VERSION_FUNCTION = "vector_version"
INIT_FUNCTION = "vector_init"
FULL_SCAN_MODULE = "vector_full_scan"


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
    row = connection.execute(f"SELECT {VERSION_FUNCTION}()").fetchone()
    if row is None:
        raise sqlite3.OperationalError(f"{VERSION_FUNCTION}() returned no rows")
    return str(row[0])
