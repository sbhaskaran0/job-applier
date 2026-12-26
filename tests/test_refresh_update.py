"""The web app's Refresh button and its background check for cloud results.
Nothing here touches the network, the hosted database or gcloud."""

import asyncio
import subprocess
import sys
import threading
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import cloudjob, clouddb, refresh, store, sync             # noqa: E402


def stamp(hours_ago):
    return (datetime.now(timezone.utc) - timedelta(hours=hours_ago)).isoformat(timespec="seconds")


class DatabaseDown(Exception):
    pass


@pytest.fixture
def world(monkeypatch):
    """A fake cloud. `arrivals` holds one item per sync: None, or the age in
    hours of the refresh it brings."""
    w = types.SimpleNamespace(last=stamp(44), arrivals=[], started=0, local=0, checks=[])

    def run_sync():
        got = w.arrivals.pop(0) if w.arrivals else None
        if isinstance(got, Exception):
            raise got
        if got is None:
            return None
        w.last = stamp(got)
        return last_run()

    def last_run(conn=None):
        return {"run_at": w.last, "total_scanned": 9, "new_count": 1, "removed_count": 0,
                "relisted_count": 0, "companies_failed": "[]"}

    async def local_run():
        w.local += 1
        return {**last_run(), "companies_failed": []}

    async def no_wait(_):
        pass

    def start():
        w.started += 1
    monkeypatch.setitem(sys.modules, "psycopg", types.SimpleNamespace(OperationalError=DatabaseDown))
    monkeypatch.setattr(clouddb, "enabled", lambda: True)
    monkeypatch.setattr(sync, "run", run_sync)
    monkeypatch.setattr(sync, "check_in", w.checks.append)
    monkeypatch.setattr(store, "last_run", last_run)
    monkeypatch.setattr(store, "store_age_hours", lambda: (
        datetime.now(timezone.utc) - datetime.fromisoformat(w.last)).total_seconds() / 3600)
    monkeypatch.setattr(refresh, "run", local_run)
    monkeypatch.setattr(refresh.asyncio, "sleep", no_wait)
    monkeypatch.setattr(cloudjob, "start", start)
    return w


def update():
    return asyncio.run(refresh.update())


def test_a_recent_cloud_run_is_only_downloaded(world):
    world.arrivals = [0.5]
    assert update()["how"] == "current"
    assert (world.started, world.local) == (0, 0)


def test_an_old_one_starts_a_cloud_run_and_waits_for_it(world):
    # downloaded, still too old; then nothing, a dropped connection, the result
    world.arrivals = [9, None, DatabaseDown(), 0]
    assert update()["how"] == "cloud"
    assert (world.started, world.local) == (1, 0)


def test_a_slow_cloud_run_is_left_to_the_background_check(world, monkeypatch):
    monkeypatch.setattr(refresh, "_CLOUD_WAIT", 0.05)
    assert update()["how"] == "pending"
    assert world.checks == [2] and world.local == 0


def test_this_computer_reads_the_boards_only_when_no_cloud_run_can_start(world, monkeypatch):
    def refuse():
        raise RuntimeError("the Google login has expired")
    monkeypatch.setattr(cloudjob, "start", refuse)
    out = update()
    assert (out["how"], out["why"], world.local) == ("local", "the Google login has expired", 1)


def test_an_unreachable_database_says_so(world):
    world.arrivals = [DatabaseDown("host ep-secret")]
    with pytest.raises(RuntimeError, match="cannot be reached") as err:
        update()
    assert "ep-secret" not in str(err.value) and world.local == 0


def test_without_the_hosted_database_it_reads_the_boards_here(world, monkeypatch):
    monkeypatch.setattr(clouddb, "enabled", lambda: False)
    out = update()
    assert out["how"] == "local" and "why" not in out and world.started == 0


# --- starting the job ------------------------------------------------------ #
@pytest.fixture
def gcloud(monkeypatch):
    calls = []
    reply = types.SimpleNamespace(returncode=0, stderr="", stdout="")
    monkeypatch.setattr(cloudjob, "_started", None)
    monkeypatch.setattr(cloudjob, "_gcloud", lambda: "gcloud")
    monkeypatch.setenv("APPLYER_CLOUD_JOB", "proj/us-east4/job")

    def run(cmd, **kw):
        calls.append(cmd)
        return reply
    monkeypatch.setattr(subprocess, "run", run)
    return calls, reply


def test_a_second_click_does_not_start_a_second_run(gcloud):
    calls, _ = gcloud
    cloudjob.start()
    cloudjob.start()
    assert len(calls) == 1 and "--region=us-east4" in calls[0] and "--project=proj" in calls[0]
    cloudjob.finished()
    cloudjob.start()
    assert len(calls) == 2


def test_a_refusal_gives_a_reason_without_account_details(gcloud):
    calls, reply = gcloud
    reply.returncode, reply.stderr = 1, "me@example.com: Reauthentication failed. gcloud auth login"
    with pytest.raises(RuntimeError, match="login has expired") as err:
        cloudjob.start()
    assert "me@example.com" not in str(err.value)
    reply.stderr = "PERMISSION_DENIED on projects/proj"
    with pytest.raises(RuntimeError, match="^Google Cloud refused to start it$"):
        cloudjob.start()
    assert len(calls) == 2                  # a failed start does not block the next


def test_an_unnamed_job_is_reported(gcloud, monkeypatch):
    monkeypatch.delenv("APPLYER_CLOUD_JOB")
    with pytest.raises(RuntimeError, match="APPLYER_CLOUD_JOB is not set"):
        cloudjob.start()


# --- the background check -------------------------------------------------- #
class Ticks:
    """Stands in for the stop event: `n` minutes pass, then it is set."""
    def __init__(self, clock, n):
        self.clock, self.n = clock, n

    def wait(self, seconds):
        self.clock[0] += seconds
        self.n -= 1
        return self.n < 0


@pytest.mark.parametrize("error, syncs", [(None, 3), (OSError("offline"), 13)])
def test_the_running_app_keeps_checking(monkeypatch, error, syncs):
    clock, done, after = [1000.0], [], []

    def run():
        done.append(clock[0])
        if error:
            raise error
    monkeypatch.setattr(sync, "time", types.SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(sync, "_next_try", 0.0)
    monkeypatch.setattr(clouddb, "enabled", lambda: True)
    monkeypatch.setattr(sync, "run", run)
    sync.refresh_if_stale()                 # app start, then one hour
    sync.keep_fresh(Ticks(clock, 60), lambda: after.append(1))
    assert len(done) == syncs and len(after) == syncs - 1


def test_the_check_stops_with_the_app(monkeypatch):
    stop = threading.Event()
    stop.set()
    sync.keep_fresh(stop, lambda: pytest.fail("ran after stop"))
