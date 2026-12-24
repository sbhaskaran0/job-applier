"""The watchlist fetch must not outgrow its connection pool.

At 429 boards, starting every fetch at once left most of them queued for a
connection until they timed out, and healthy boards were logged as failed.

Standalone like the other suites: `python tests/test_fetch_concurrency.py`.
No network: the fetchers are fakes.
"""

import asyncio
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import config                              # noqa: E402
from src.providers import watchlist, workday        # noqa: E402


def _run(boards, fetchers):
    """fetch_all_with_status() over fake boards and fetchers."""
    saved = config.load_watchlist, dict(watchlist._FETCHERS)
    config.load_watchlist = lambda: boards
    watchlist._FETCHERS.update(fetchers)
    try:
        return asyncio.run(watchlist.fetch_all_with_status())
    finally:
        config.load_watchlist = saved[0]
        watchlist._FETCHERS.clear()
        watchlist._FETCHERS.update(saved[1])


def _boards(n, ats="ashby"):
    return [{"name": f"Co{i}", "ats": ats, "slug": f"co{i}"} for i in range(n)]


def test_many_boards_stay_under_the_cap_and_all_succeed():
    live = {"now": 0, "peak": 0}

    async def fake(client, co):
        live["now"] += 1
        live["peak"] = max(live["peak"], live["now"])
        await asyncio.sleep(0.001)
        live["now"] -= 1
        return [{"company": co["name"]}]

    out = _run(_boards(450), {"ashby": fake})
    assert out["errors"] == []
    assert len(out["postings"]) == 450
    assert live["peak"] == watchlist._BOARD_CONCURRENCY


def test_a_timeout_is_retried_once():
    calls = {}

    async def flaky(client, co):
        n = calls[co["name"]] = calls.get(co["name"], 0) + 1
        if co["name"] == "Co0" and n == 1:
            raise httpx.ReadTimeout("slow")
        if co["name"] == "Co1":
            raise httpx.ReadTimeout("always slow")
        return [{"company": co["name"]}]

    out = _run(_boards(3), {"ashby": flaky})
    assert calls == {"Co0": 2, "Co1": 2, "Co2": 1}
    assert [e["company"] for e in out["errors"]] == ["Co1"]
    assert "ReadTimeout" in out["errors"][0]["reason"]


def test_other_errors_are_not_retried():
    calls = []

    async def gone(client, co):
        calls.append(co["name"])
        raise ValueError("404")

    out = _run(_boards(1), {"ashby": gone})
    assert calls == ["Co0"] and len(out["errors"]) == 1


def test_slow_workday_boards_do_not_hold_up_the_rest():
    done = []

    async def slow(client, co):
        await asyncio.sleep(0.2)
        done.append("workday")
        return []

    async def quick(client, co):
        done.append("ashby")
        return []

    saved, workday.fetch_workday = workday.fetch_workday, slow
    try:
        _run(_boards(watchlist._BOARD_CONCURRENCY + 5, "workday") + _boards(1),
             {"workday": slow, "ashby": quick})
    finally:
        workday.fetch_workday = saved
    assert done[0] == "ashby"


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
