"""Shared fixtures. `db` is for the suites that need a real Postgres.

Set APPLYER_TEST_DATABASE_URL to a throwaway database whose name contains
"test"; without it those suites skip. Every test starts from empty tables, so
the name check is what keeps this away from real data.
"""

import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# Several suites put a stub playwright in sys.modules when it is missing. Load
# the real one first where there is one, so the browser tests can use it.
try:
    import playwright.async_api  # noqa: E402,F401
except ImportError:
    pass

from src import config as _config  # noqa: E402

# test_profile_aliases.py replaces this at import time; keep the real one.
_LOAD_USER_PROFILE = _config.load_user_profile

URL = os.environ.get("APPLYER_TEST_DATABASE_URL", "")
_ready = False


def pg_connect():
    import psycopg
    from psycopg.rows import dict_row
    return psycopg.connect(URL, row_factory=dict_row)


@pytest.fixture
def profile(tmp_path, monkeypatch):
    """A throwaway active profile and postings store."""
    from src import config, datastore, profiles
    p = profiles.ActiveProfile(profile_id="tester", root=tmp_path / "tester")
    p.data_dir.mkdir(parents=True)
    p.profile_yaml.write_text("city: Austin\nemail: t@example.test\n", encoding="utf-8")
    p.eeo_yaml.write_text("race_ethnicity: Decline\n", encoding="utf-8")
    monkeypatch.setattr(profiles, "active", lambda: p)
    monkeypatch.setattr(config, "load_user_profile", _LOAD_USER_PROFILE)
    monkeypatch.setattr(config, "POSTINGS_DB_PATH", tmp_path / "postings.db")
    monkeypatch.setattr(config, "DIGEST_PATH", tmp_path / "digest.md")
    monkeypatch.setattr(config, "load_search_criteria", lambda: {"baseline": {
        "acceptable_titles": ["product manager"], "excluded_seniority": ["Intern"],
        "locations_allowed": ["New York"], "remote_allowed": True}})
    monkeypatch.setenv("JOB_APPLIER_DATASTORE", "file")
    datastore.reset_backend()
    yield p
    datastore.reset_backend()


@pytest.fixture
def db():
    global _ready
    if not URL:
        pytest.skip("APPLYER_TEST_DATABASE_URL not set")
    assert "test" in urlsplit(URL).path, "refusing to empty a non-test database"
    if not _ready:
        subprocess.run([sys.executable, "-m", "alembic", "-c", "cloud/alembic.ini",
                        "-x", f"url={URL}", "upgrade", "head"], cwd=ROOT, check=True)
        _ready = True
    with pg_connect() as conn:
        tables = conn.execute(
            "SELECT format('%I.%I', schemaname, tablename) AS t FROM pg_tables "
            "WHERE schemaname IN ('sourcing', 'applying')").fetchall()
        conn.execute("TRUNCATE " + ", ".join(r["t"] for r in tables)
                     + " RESTART IDENTITY CASCADE")
        conn.commit()
        yield conn


@pytest.fixture
def connect_pg(db):
    """What src modules are handed in place of clouddb.connect."""
    db.commit()
    return lambda *_a, **_k: pg_connect()
