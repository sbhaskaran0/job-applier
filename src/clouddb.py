"""Connection settings for the hosted database.

Values come from the environment, else the gitignored `.env` at the repo root:
  APPLYER_APP_URL      this machine: `sourcing` + `applying`
  APPLYER_INGEST_URL   the scheduled refresh: `sourcing` only
  APPLYER_OWNER_URL    migrations only
None of them is ever printed or committed. psycopg is imported on use, so
file-only installs and CI's light test step do not need it.
"""

import os
from pathlib import Path

_ENV_PATH = Path(__file__).resolve().parent.parent / ".env"


def setting(name: str, default: str | None = None) -> str | None:
    value = os.environ.get(name)
    if value:
        return value.strip()
    try:
        lines = _ENV_PATH.read_text(encoding="utf-8").splitlines()
    except OSError:
        return default
    for line in lines:
        key, sep, val = line.partition("=")
        if sep and key.strip() == name:
            return val.strip().strip("'\"") or default
    return default


def enabled() -> bool:
    """True when this checkout uses the hosted database."""
    return (setting("JOB_APPLIER_DATASTORE", "file") or "").lower() == "cloud"


def connect(which: str = "APPLYER_APP_URL", timeout: int = 10):
    """A psycopg connection, rows as dicts. The caller commits."""
    import psycopg
    from psycopg.rows import dict_row

    url = setting(which)
    if not url:
        raise RuntimeError(f"{which} is not set (environment or .env)")
    return psycopg.connect(url, row_factory=dict_row, connect_timeout=timeout)
