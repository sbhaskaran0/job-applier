"""server/data_api.py: the postings feed is built once however many requests
ask for it, and rebuilt as soon as anything it reads changes."""

import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
pytest.importorskip("fastapi")

from fastapi import FastAPI
from fastapi.testclient import TestClient

from server import data_api
from src import config, store


@pytest.fixture
def feed(tmp_path, monkeypatch):
    """(client, list of builds so far, input files); each build is slow."""
    files = {name: tmp_path / name for name in ("postings.db", "criteria", "apps")}
    for f in files.values():
        f.write_text("x")
    monkeypatch.setattr(config, "POSTINGS_DB_PATH", files["postings.db"], raising=False)
    monkeypatch.setattr(config, "JOB_CRITERIA_PATH", files["criteria"], raising=False)
    monkeypatch.setattr(config, "APPLICATIONS_PATH", files["apps"], raising=False)
    monkeypatch.setattr(data_api, "_cache", {})
    builds = []

    def build(**_):
        builds.append(1)
        time.sleep(0.1)
        return {"postings": [{"url": "https://jobs.lever.co/acme/1", "title": "Café lead",
                              "is_new": True}], "last_refresh": f"run {len(builds)}"}
    monkeypatch.setattr(store, "list_postings_from_store", build)
    monkeypatch.setattr(store, "last_run", lambda: {"run_at": "r"})
    monkeypatch.setattr(store, "store_age_hours", lambda: 1.0)
    app = FastAPI()
    app.include_router(data_api.router)
    return TestClient(app), builds, files


def test_requests_at_the_same_time_share_one_build(feed):
    client, builds, _ = feed
    got = []
    threads = [threading.Thread(target=lambda: got.append(client.get("/api/postings").json()))
               for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(builds) == 1 and len(got) == 6
    assert got[0]["postings"][0]["ats"] == "lever"
    assert got[0]["postings"][0]["title"] == "Café lead"


def test_status_counts_new_roles_from_the_same_build(feed):
    client, builds, _ = feed
    client.get("/api/postings")
    assert client.get("/api/status").json()["new_qualifying"] == 1
    assert len(builds) == 1


@pytest.mark.parametrize("name", ["postings.db", "criteria", "apps"])
def test_a_changed_input_rebuilds(feed, name):
    client, builds, files = feed
    client.get("/api/postings")
    files[name].write_text("changed")
    assert client.get("/api/postings").json()["last_refresh"] == "run 2"
    client.get("/api/postings")
    assert len(builds) == 2


def test_writes_still_in_the_wal_rebuild_but_an_empty_wal_does_not(feed):
    client, builds, files = feed
    wal = Path(f"{files['postings.db']}-wal")
    client.get("/api/postings")
    wal.write_bytes(b"")
    client.get("/api/postings")
    assert len(builds) == 1
    wal.write_bytes(b"a committed row")
    client.get("/api/postings")
    assert len(builds) == 2


def test_warm_never_raises(feed, monkeypatch, capsys):
    monkeypatch.setattr(store, "list_postings_from_store",
                        lambda **_: (_ for _ in ()).throw(RuntimeError("locked")))
    data_api.warm()
    assert "locked" in capsys.readouterr().err
