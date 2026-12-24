"""Storage seam for per-user domain data (answer history + application log).

`src/config.py`'s four public loaders
(`load_history`, `save_history`, `load_applications`, `save_applications`)
delegate to `get_backend()` here; their signatures and behavior don't change.

Backend selection is config-driven via `JOB_APPLIER_DATASTORE` (environment,
else .env):
  - "file" (default, and the fallback for anything unset or unrecognized —
    a typo must not take the MCP server down)
  - "cloud": the same files, uploaded to the hosted database after each save

Selection is resolved lazily (never at import time) and memoized per process
via `get_backend()`; `reset_backend()` drops the memo for tests.
"""

from .. import clouddb
from .protocol import Repository
from .cloud_backend import CloudBackend
from .file_backend import FileBackend

_BACKENDS = {
    "file": FileBackend,
    "cloud": CloudBackend,
}

_backend: Repository | None = None


def get_backend() -> Repository:
    """Return the active Repository, resolved from JOB_APPLIER_DATASTORE and
    memoized for the life of the process (see `reset_backend`)."""
    global _backend
    if _backend is None:
        name = clouddb.setting("JOB_APPLIER_DATASTORE", "file").lower()
        _backend = _BACKENDS.get(name, FileBackend)()
    return _backend


def reset_backend() -> None:
    """Drop the memoized backend so the next `get_backend()` call re-resolves
    JOB_APPLIER_DATASTORE. Tests only."""
    global _backend
    _backend = None


__all__ = ["Repository", "FileBackend", "get_backend", "reset_backend"]
