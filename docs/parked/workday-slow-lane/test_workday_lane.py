"""Workday slow lane: pacing, rate-limit challenges, deferral, family scoping,
scoped removals, and the fast (button) refresh that skips Workday.

Since 2026-11-16 the edge in front of most Workday tenants answers a burst of
requests with a rate-limit challenge (HTTP 429, `cf-mitigated: challenge`), and
the old fetcher turned one challenged list page into a failed board. The lane
replaces that with: one process-wide pacer, a bounded wait-and-retry on a
challenge, deferral instead of failure when a board cannot be finished, paging
only the job families that can hold the target roles, and a removal pass that
knows the difference between "left a family we page" and "sits in a family we
do not page".

Nothing here sleeps, touches the network, or opens the real postings DB: the
pacer runs on an injected clock, HTTP goes to fakes or httpx.MockTransport, and
every store call is pinned to an in-memory or temp-file database.

Standalone, like the rest of tests/ -- `python tests/test_workday_lane.py`.
"""

import asyncio
import json
import sqlite3
import sys
import tempfile
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import config, refresh, store                # noqa: E402
from src.providers import watchlist as wl              # noqa: E402
from src.providers import workday                      # noqa: E402

BASELINE = {
    "acceptable_titles": ["Product Manager"],
    "excluded_seniority": ["Director"],
    "locations_allowed": ["Los Angeles", "Remote"],
    "relocation_targets": [],
    "remote_allowed": True,
    "salary_floor": 130000,
}
STAMP = "2026-11-15T00:00:00+00:00"

ACME = {"name": "Acme", "ats": "workday", "slug": "acme:wd5:External"}
BETA = {"name": "Beta", "ats": "workday", "slug": "beta:wd1:Careers"}
GAMMA = {"name": "Gamma", "ats": "workday", "slug": "gamma:wd5:Jobs"}
GH = {"name": "Greenhouse Co", "ats": "greenhouse", "slug": "ghco"}


# --------------------------------------------------------------------------- #
# fakes
# --------------------------------------------------------------------------- #
class _Clock:
    """A monotonic clock that only moves when something sleeps on it."""

    def __init__(self):
        self.now = 1000.0
        self.sleeps = []

    def __call__(self):
        return self.now

    async def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


class _Resp:
    def __init__(self, payload=None, status_code=200, headers=None):
        self._payload = payload or {}
        self.status_code = status_code
        self.headers = headers or {}

    def json(self):
        return self._payload


def _challenge():
    return _Resp({}, 429, {"cf-mitigated": "challenge", "server": "cloudflare"})


def _rows(n, start=0, title="Product Manager"):
    return [{"title": "%s %d" % (title, i),
             "externalPath": "/job/Loc/Role-%d_JR%d" % (i, i),
             "locationsText": "Remote - USA",
             "bulletFields": ["JR%d" % i]}
            for i in range(start, start + n)]


def _facets(*families):
    """A jobFamilyGroup facet from (descriptor, id, count) triples."""
    return [{"facetParameter": "jobFamilyGroup", "descriptor": "Job Category",
             "values": [{"descriptor": d, "id": i, "count": c}
                        for d, i, c in families]}]


class _Site:
    """One tenant's canned board."""

    def __init__(self, rows=None, facets=None, families=None, total=None):
        self.rows = rows or []
        self.facets = facets or []
        self.families = families or {}       # facet id -> rows
        self.total = total


class _Client:
    """Fake async client for several tenants at once. `challenge` decides, per
    request, whether to answer with a challenge: a set of 1-based request
    numbers, or a callable (n, url, clock_now) -> bool."""

    def __init__(self, sites, clock=None, challenge=None):
        self.sites = sites                   # tenant -> _Site
        self.clock = clock
        self.challenge = challenge
        self.log = []                        # (time, method, url, body)

    def _challenged(self, url):
        n = len(self.log)
        if self.challenge is None:
            return False
        if callable(self.challenge):
            return bool(self.challenge(n, url, self.clock() if self.clock else 0))
        return n in self.challenge

    def _site(self, url):
        return self.sites[url.split("//", 1)[1].split(".", 1)[0]]

    async def post(self, url, json=None, headers=None):
        self.log.append((self.clock() if self.clock else 0, "post", url, json))
        if self._challenged(url):
            return _challenge()
        site = self._site(url)
        fids = ((json or {}).get("appliedFacets") or {}).get("jobFamilyGroup")
        rows = site.families.get(fids[0], []) if fids else site.rows
        offset = (json or {}).get("offset", 0)
        body = {"jobPostings": rows[offset:offset + 20]}
        if offset == 0:
            body["total"] = len(rows) if (fids or site.total is None) \
                else site.total
            body["facets"] = site.facets
        else:
            body["total"] = 0
        return _Resp(body)

    async def get(self, url, headers=None):
        self.log.append((self.clock() if self.clock else 0, "get", url, None))
        if self._challenged(url):
            return _challenge()
        return _Resp({"jobPostingInfo": {
            "title": "", "jobDescription": "<p>Body text.</p>",
            "location": "Remote - USA", "startDate": "2026-12-01"}})

    def tenants(self):
        return [u.split("//", 1)[1].split(".", 1)[0] for _, _, u, _ in self.log]

    def posts(self):
        return [e for e in self.log if e[1] == "post"]

    def gets(self):
        return [e for e in self.log if e[1] == "get"]


class _env:
    """Pin everything the lane touches to fixtures: a fake-clock pacer, no lane
    lock file, a stubbed store seam, fixed criteria. Restores on exit."""

    def __init__(self, interval=5.0, stored=None, ages=None, **tuning):
        self.clock = _Clock()
        self.interval = interval
        self.stored = stored or {}
        self.ages = ages or {}
        self.tuning = tuning

    def __enter__(self):
        self._saved = {
            "pacer": workday._PACER, "lock": workday.LANE_LOCK_PATH,
            "details": store.stored_detail_fields,
            "ages": store.board_last_seen,
            "criteria": config.load_search_criteria,
            "tuning": {k: getattr(workday, k) for k in self.tuning},
        }
        workday._PACER = workday.Pacer(interval=self.interval, clock=self.clock,
                                       sleep=self.clock.sleep)
        workday.LANE_LOCK_PATH = False
        store.stored_detail_fields = \
            lambda ats, slug: dict(self.stored.get(slug, {}))
        store.board_last_seen = lambda ats: dict(self.ages)
        config.load_search_criteria = lambda: {"baseline": BASELINE}
        for k, v in self.tuning.items():
            setattr(workday, k, v)
        workday.LAST_RUN_NOTES.clear()
        return self

    def __exit__(self, *exc):
        workday._PACER = self._saved["pacer"]
        workday.LANE_LOCK_PATH = self._saved["lock"]
        store.stored_detail_fields = self._saved["details"]
        store.board_last_seen = self._saved["ages"]
        config.load_search_criteria = self._saved["criteria"]
        for k, v in self._saved["tuning"].items():
            setattr(workday, k, v)
        return False


def _text_for(rows):
    """A stored-details map that makes every row look already hydrated."""
    return {"JR%d" % i: {"description": "kept", "location": "Remote - USA",
                         "posted": "2026-11-01"}
            for i in range(rows)}


# --------------------------------------------------------------------------- #
# pacing
# --------------------------------------------------------------------------- #
def test_requests_are_spaced_by_the_pacer_without_real_sleeping():
    # 45 rows = 3 list POSTs, all already hydrated: three requests, 5s apart,
    # on a clock that only the pacer moves.
    with _env(interval=5.0, stored={ACME["slug"]: _text_for(45)}) as env:
        client = _Client({"acme": _Site(_rows(45))}, env.clock)
        rows = asyncio.run(workday.fetch_workday(client, ACME))
        times = [t for t, *_ in client.log]
    assert len(rows) == 45 and len(client.log) == 3, client.log
    assert times == [1000.0, 1005.0, 1010.0], times
    assert env.clock.sleeps == [5.0, 5.0], env.clock.sleeps


def test_the_pacer_is_shared_across_tenants_and_request_kinds():
    # Two boards, list POSTs and detail GETs: one queue, never two requests
    # closer together than the interval, whatever host they go to.
    with _env(interval=4.0, _RETRY_BASE_DELAY=0) as env:
        client = _Client({"acme": _Site(_rows(3)), "beta": _Site(_rows(2, 50))},
                         env.clock)
        out = asyncio.run(workday.run_lane(client, [ACME, BETA]))
        times = sorted(t for t, *_ in client.log)
    assert len(out["postings"]) == 5 and not out["deferred"], out
    assert len(client.posts()) == 2 and len(client.gets()) == 5, client.log
    gaps = [b - a for a, b in zip(times, times[1:])]
    assert min(gaps) >= 4.0, gaps
    assert set(client.tenants()) == {"acme", "beta"}


def test_concurrent_waiters_each_get_their_own_slot():
    with _env(interval=3.0) as env:
        async def go():
            starts = []

            async def one():
                await workday._PACER.wait()
                starts.append(env.clock())
            await asyncio.gather(*(one() for _ in range(5)))
            return starts
        starts = asyncio.run(go())
    assert sorted(starts) == [1000.0, 1003.0, 1006.0, 1009.0, 1012.0], starts


# --------------------------------------------------------------------------- #
# challenge handling
# --------------------------------------------------------------------------- #
def test_a_challenge_in_the_lane_cools_down_and_retries_the_same_request():
    with _env(interval=5.0, stored={ACME["slug"]: _text_for(45)},
              _CHALLENGE_PAUSES=(60.0, 300.0)) as env:
        # request 2 (the offset-20 page) is challenged once
        client = _Client({"acme": _Site(_rows(45))}, env.clock, challenge={2})
        out = asyncio.run(workday.run_lane(client, [ACME]))
        lane = dict(workday.LAST_LANE_NOTES)
    offsets = [(t, body["offset"]) for t, _, _, body in client.posts()]
    # the challenged page is asked again, 60s after the challenge, and the
    # board then finishes: nothing failed, nothing deferred
    assert offsets == [(1000.0, 0), (1005.0, 20), (1065.0, 20), (1070.0, 40)], \
        offsets
    assert len(out["postings"]) == 45, len(out["postings"])
    assert out["errors"] == [] and out["deferred"] == [], out
    assert lane["challenges"] == 1 and lane["requests"] == 4, lane
    assert lane["boards"] == {ACME["slug"]: "fetched"}, lane


def test_challenge_retries_are_bounded_and_escalate():
    with _env(interval=5.0, _CHALLENGE_PAUSES=(60.0, 300.0)) as env:
        client = _Client({"acme": _Site(_rows(45))}, env.clock,
                         challenge=lambda n, url, now: True)
        out = asyncio.run(workday.run_lane(client, [ACME]))
    times = [t for t, *_ in client.log]
    # one try + one retry per pause, then it stops asking
    assert times == [1000.0, 1060.0, 1360.0], times
    assert out["postings"] == [] and out["errors"] == [], out
    assert [d["company"] for d in out["deferred"]] == ["Acme"], out


def test_a_challenged_board_is_deferred_not_failed():
    with _env(interval=5.0, _CHALLENGE_PAUSES=(60.0,), _LANE_STRIKES=5) as env:
        # Acme is blocked for good; Beta behind it is fine.
        client = _Client(
            {"acme": _Site(_rows(3)), "beta": _Site(_rows(2, 50))}, env.clock,
            challenge=lambda n, url, now: "//acme." in url)
        out = asyncio.run(workday.run_lane(client, [ACME, BETA]))
    assert out["errors"] == [], out["errors"]          # not a failed board
    (d,) = out["deferred"]
    assert d["company"] == "Acme" and d["attempted"] and d["counts"], d
    assert "challenged" in d["reason"], d
    # no partial rows from the board that did not finish; Beta is unaffected
    assert {p["company"] for p in out["postings"]} == {"Beta"}, out["postings"]


def test_the_lane_stops_after_two_boards_in_a_row_end_challenged():
    with _env(interval=5.0, _CHALLENGE_PAUSES=(60.0,), _LANE_STRIKES=2) as env:
        sites = {"acme": _Site(_rows(3)), "beta": _Site(_rows(3, 50)),
                 "gamma": _Site(_rows(3, 90))}
        client = _Client(sites, env.clock, challenge=lambda n, url, now: True)
        out = asyncio.run(workday.run_lane(client, [ACME, BETA, GAMMA]))
        lane = dict(workday.LAST_LANE_NOTES)
    by_name = {d["company"]: d for d in out["deferred"]}
    assert sorted(by_name) == ["Acme", "Beta", "Gamma"], by_name
    assert by_name["Acme"]["attempted"] and by_name["Beta"]["attempted"]
    # the third board is never asked: the block is ours, not the board's
    assert by_name["Gamma"]["attempted"] is False, by_name["Gamma"]
    assert by_name["Gamma"]["counts"] is True, by_name["Gamma"]
    assert "gamma" not in client.tenants(), client.tenants()
    # 2 boards x (1 try + 1 retry) and not one request more
    assert len(client.log) == 4, client.log
    assert "challenged" in lane["stopped"], lane


def test_outside_the_lane_a_challenge_is_never_retried():
    # get_posting is the single deep read used at apply time: it must fail
    # fast (the caller falls back to reading the page), not sit in cool-downs.
    with _env(interval=5.0) as env:
        client = _Client({"acme": _Site(_rows(3))}, env.clock,
                         challenge=lambda n, url, now: True)
        got = asyncio.run(workday.get_posting(
            client, "https://acme.wd5.myworkdayjobs.com/External/job/Loc/PM_JR1"))
    assert got is None
    assert len(client.log) == 1 and env.clock.sleeps == [], client.log


def test_get_posting_still_reads_one_posting():
    with _env(interval=5.0) as env:
        client = _Client({"acme": _Site(_rows(3))}, env.clock)
        got = asyncio.run(workday.get_posting(
            client, "https://acme.wd5.myworkdayjobs.com/External/job/Loc/PM_JR1"))
    assert got and got["found"] and got["description"] == "Body text.", got
    assert len(client.gets()) == 1


def test_a_challenge_during_hydration_stops_hydrating_without_hammering():
    # The listing is complete, so the board is returned; the detail GETs stop
    # at the first challenge that does not clear instead of each retrying.
    with _env(interval=5.0, _CHALLENGE_PAUSES=(60.0,), _RETRY_BASE_DELAY=0,
              _TENANT_CONCURRENCY=1, _GLOBAL_CONCURRENCY=1) as env:
        client = _Client({"acme": _Site(_rows(10))}, env.clock,
                         challenge=lambda n, url, now: "/job/" in url and n >= 4)
        out = asyncio.run(workday.run_lane(client, [ACME]))
        note = dict(workday.LAST_RUN_NOTES[ACME["slug"]])
    assert len(out["postings"]) == 10 and out["deferred"] == [], out
    assert note["hydrated_fetched"] == 2, note        # requests 2 and 3
    assert note["hydrate_challenged"] is True and note["hydrate_breaker"], note
    assert note["hydrate_deferred"] == 8, note
    # 1 list + 2 good details + the challenged detail and its single retry
    assert len(client.log) == 5, client.log


def test_a_plain_429_counts_as_a_challenge_too():
    assert workday._is_challenge(_Resp({}, 429)) is True
    assert workday._is_challenge(_Resp({}, 403, {"cf-mitigated": "challenge"}))
    assert workday._is_challenge(_Resp({}, 403)) is False
    assert workday._is_challenge(_Resp({}, 200)) is False
    assert workday._retryable(workday.WorkdayChallenged("challenged", 429)) \
        is False


def test_retry_after_lengthens_the_cool_down():
    with _env(interval=5.0, stored={ACME["slug"]: _text_for(3)},
              _CHALLENGE_PAUSES=(60.0,)) as env:
        class _Slow(_Client):
            async def post(self, url, json=None, headers=None):
                if not self.log:
                    self.log.append((self.clock(), "post", url, json))
                    return _Resp({}, 429, {"retry-after": "200"})
                return await super().post(url, json=json, headers=headers)
        client = _Slow({"acme": _Site(_rows(3))}, env.clock)
        out = asyncio.run(workday.run_lane(client, [ACME]))
    assert [t for t, *_ in client.log] == [1000.0, 1200.0], client.log
    assert len(out["postings"]) == 3


# --------------------------------------------------------------------------- #
# time budget, ordering, lock
# --------------------------------------------------------------------------- #
def test_boards_past_the_time_budget_are_deferred_untouched():
    # 45s of budget at 25s per request: Acme's 3 pages (t=0, 25, 50) use it
    # up, so Beta and Gamma are never started.
    with _env(interval=25.0, stored={ACME["slug"]: _text_for(45)}) as env:
        sites = {"acme": _Site(_rows(45)), "beta": _Site(_rows(3, 50)),
                 "gamma": _Site(_rows(3, 90))}
        client = _Client(sites, env.clock)
        out = asyncio.run(workday.run_lane(client, [ACME, BETA, GAMMA],
                                           budget_s=45))
        lane = dict(workday.LAST_LANE_NOTES)
    assert len(out["postings"]) == 45, len(out["postings"])
    assert out["errors"] == [], out["errors"]
    assert sorted(d["company"] for d in out["deferred"]) == ["Beta", "Gamma"]
    assert all(d["attempted"] is False and d["counts"] is True
               and "time budget" in d["reason"] for d in out["deferred"]), out
    assert set(client.tenants()) == {"acme"}, client.tenants()
    assert lane["boards"][BETA["slug"]] == "deferred", lane


def test_hydration_stops_at_the_deadline_and_the_board_still_lands():
    with _env(interval=10.0, _RETRY_BASE_DELAY=0, _TENANT_CONCURRENCY=1,
              _GLOBAL_CONCURRENCY=1) as env:
        client = _Client({"acme": _Site(_rows(10))}, env.clock)
        out = asyncio.run(workday.run_lane(client, [ACME], budget_s=35))
        note = dict(workday.LAST_RUN_NOTES[ACME["slug"]])
    assert len(out["postings"]) == 10 and out["deferred"] == [], out
    assert 0 < note["hydrated_fetched"] < 10, note
    assert note["hydrated_fetched"] + note["hydrate_deferred"] == 10, note
    assert note["truncated"] is False, note      # the LISTING was complete


def test_the_lane_takes_the_board_seen_longest_ago_first():
    ages = {ACME["slug"]: "2026-12-10T00:00:00+00:00",
            BETA["slug"]: "2026-11-15T00:00:00+00:00"}     # Gamma: never seen
    with _env(interval=1.0, ages=ages, _RETRY_BASE_DELAY=0) as env:
        sites = {"acme": _Site(_rows(1)), "beta": _Site(_rows(1, 50)),
                 "gamma": _Site(_rows(1, 90))}
        client = _Client(sites, env.clock)
        asyncio.run(workday.run_lane(client, [ACME, BETA, GAMMA]))
    order = []
    for tenant in client.tenants():
        if tenant not in order:
            order.append(tenant)
    assert order == ["gamma", "beta", "acme"], order


def test_hydration_cap_in_the_lane_takes_title_matches_first():
    rows = _rows(6, 0, "Warehouse Associate") + _rows(2, 100)   # 2 PM rows last
    with _env(interval=1.0, _LANE_HYDRATE_PER_BOARD=3, _RETRY_BASE_DELAY=0,
              _TENANT_CONCURRENCY=1, _GLOBAL_CONCURRENCY=1) as env:
        client = _Client({"acme": _Site(rows)}, env.clock)
        out = asyncio.run(workday.run_lane(client, [ACME]))
        note = dict(workday.LAST_RUN_NOTES[ACME["slug"]])
    assert len(client.gets()) == 3 and note["hydrate_deferred"] == 5, note
    with_text = {p["job_id"] for p in out["postings"] if p["description"]}
    assert {"JR100", "JR101"} <= with_text, with_text


def test_a_held_lane_lock_defers_every_board_without_a_request():
    with tempfile.TemporaryDirectory() as tmp:
        lock = Path(tmp) / "workday-lane.lock"
        lock.write_text("999999 0\n")
        with _env(interval=1.0) as env:
            workday.LANE_LOCK_PATH = lock
            client = _Client({"acme": _Site(_rows(3))}, env.clock)
            out = asyncio.run(workday.run_lane(client, [ACME]))
        assert client.log == [], client.log
        (d,) = out["deferred"]
        # counts False: the lane did not run, so this says nothing about Acme
        assert d["counts"] is False and "holds" in d["reason"], d
        assert lock.exists()                      # not ours to remove


def test_the_lane_lock_is_released_when_the_lane_ends():
    with tempfile.TemporaryDirectory() as tmp:
        lock = Path(tmp) / "workday-lane.lock"
        with _env(interval=1.0, stored={ACME["slug"]: _text_for(3)}) as env:
            workday.LANE_LOCK_PATH = lock
            client = _Client({"acme": _Site(_rows(3))}, env.clock)
            out = asyncio.run(workday.run_lane(client, [ACME]))
        assert len(out["postings"]) == 3 and not lock.exists()


# --------------------------------------------------------------------------- #
# family selection
# --------------------------------------------------------------------------- #
FAMILIES = [
    {"id": "f-prod", "descriptor": "Product Management", "count": 40},
    {"id": "f-strat", "descriptor": "Strategy & Corporate Development", "count": 12},
    {"id": "f-ops", "descriptor": "Business Operations", "count": 30},
    {"id": "f-eng", "descriptor": "Engineering", "count": 1700},
    {"id": "f-production", "descriptor": "Production", "count": 300},
    {"id": "f-sales", "descriptor": "Sales", "count": 200},
    {"id": "f-legal", "descriptor": "Legal", "count": 20},
]


def _names(fams):
    return sorted(f["descriptor"] for f in fams)


def test_default_keywords_pick_the_product_strategy_and_operations_families():
    got = workday.select_families(FAMILIES)
    assert _names(got["selected"]) == [
        "Business Operations", "Product Management",
        "Strategy & Corporate Development"], _names(got["selected"])
    assert _names(got["skipped"]) == ["Engineering", "Legal", "Production",
                                      "Sales"], _names(got["skipped"])
    assert got["source"] == "default"


def test_family_keywords_match_whole_words_not_substrings():
    assert workday._family_matches("Product Management", ["product"])
    assert workday._family_matches("Products", ["product"])          # plural
    assert workday._family_matches("Sales Operations", ["operations"])
    assert workday._family_matches("Strategy/Planning", ["strategy"])
    assert not workday._family_matches("Production", ["product"])
    assert not workday._family_matches("Reproductive Health", ["product"])
    assert workday._family_matches("Chief of Staff Office", ["chief of staff"])
    assert not workday._family_matches("", ["product"])


def test_a_watchlist_override_replaces_the_default_keywords():
    got = workday.select_families(FAMILIES, ["engineering", "legal"])
    assert _names(got["selected"]) == ["Engineering", "Legal"]
    assert got["source"] == "watchlist"


def test_an_override_can_widen_the_defaults_instead_of_replacing_them():
    got = workday.select_families(FAMILIES, ["default", "Engineering"])
    assert "Engineering" in _names(got["selected"])
    assert "Product Management" in _names(got["selected"])
    assert "Sales" in _names(got["skipped"])


def test_families_all_switches_scoping_off():
    assert workday.select_families(FAMILIES, "all") is None
    assert workday.select_families(FAMILIES, "ALL") is None


def _scoped_site():
    """300-row board, three families; only Product matches the defaults."""
    return _Site(
        rows=_rows(300, 1000, "Hardware Engineer"), total=300,
        facets=_facets(("Product Management", "f-prod", 25),
                       ("Engineering", "f-eng", 255),
                       ("Legal", "f-legal", 20)),
        families={"f-prod": _rows(25, 0),
                  "f-eng": _rows(255, 1000, "Hardware Engineer"),
                  "f-legal": _rows(20, 2000, "Counsel")})


def test_a_board_with_a_family_facet_pages_only_the_selected_families():
    stored = {ACME["slug"]: _text_for(25)}
    with _env(interval=0, stored=stored):
        client = _Client({"acme": _scoped_site()})
        rows = asyncio.run(workday.fetch_workday(client, ACME))
        note = dict(workday.LAST_RUN_NOTES[ACME["slug"]])
    asked = [b["appliedFacets"].get("jobFamilyGroup") for *_, b in client.posts()]
    assert asked == [None, ["f-prod"], ["f-prod"]], asked   # probe + 2 pages
    assert len(rows) == 25 and note["requests"] == 3, note
    assert note["strategy"] == "scoped" and note["truncated"] is False, note
    assert all(r["family"] == "Product Management" for r in rows), rows[:2]
    # the choice is auditable: what was paged, what was skipped, with counts
    assert note["families"] == {
        "Product Management": {"count": 25, "rows": 25},
        "Engineering": {"count": 255, "rows": 0, "skipped": "out of scope"},
        "Legal": {"count": 20, "rows": 0, "skipped": "out of scope"},
    }, note["families"]
    scope = note["scope"]
    assert scope["mode"] == "scoped" and scope["source"] == "default", scope
    assert scope["paged"] == ["Product Management"], scope
    assert scope["paged_count"] == 25 and scope["skipped_count"] == 275, scope
    assert scope["skipped"] == ["Engineering", "Legal"], scope


def test_the_watchlist_entry_overrides_the_families_for_one_board():
    board = {**ACME, "families": ["legal"]}
    with _env(interval=0, _RETRY_BASE_DELAY=0):
        client = _Client({"acme": _scoped_site()})
        rows = asyncio.run(workday.fetch_workday(client, board))
        note = dict(workday.LAST_RUN_NOTES[ACME["slug"]])
    assert {r["family"] for r in rows} == {"Legal"} and len(rows) == 20
    assert note["scope"]["source"] == "watchlist", note["scope"]
    assert note["scope"]["paged"] == ["Legal"], note["scope"]


def test_families_all_fetches_the_whole_board():
    board = {**ACME, "families": "all"}
    with _env(interval=0, _RETRY_BASE_DELAY=0, _LANE_HYDRATE_PER_BOARD=0):
        client = _Client({"acme": _scoped_site()})
        rows = asyncio.run(workday.fetch_workday(client, board))
        note = dict(workday.LAST_RUN_NOTES[ACME["slug"]])
    assert len(rows) == 300 and note["strategy"] == "full", note
    assert note["scope"]["mode"] == "all", note["scope"]


def test_a_board_with_no_family_facet_falls_back_to_full_paging():
    with _env(interval=0, stored={ACME["slug"]: _text_for(0)},
              _RETRY_BASE_DELAY=0):
        client = _Client({"acme": _Site(_rows(150))})
        rows = asyncio.run(workday.fetch_workday(client, ACME))
        note = dict(workday.LAST_RUN_NOTES[ACME["slug"]])
    assert len(rows) == 150 and note["strategy"] == "full", note
    assert note["scope"]["mode"] == "full", note["scope"]
    assert note["scope"]["why"] == "no jobFamilyGroup facet", note["scope"]
    assert all("family" not in r for r in rows)


def test_a_board_where_no_family_matches_is_paged_in_full_and_says_so():
    site = _Site(rows=_rows(150, 0, "Counsel"), total=150,
                 facets=_facets(("Legal", "f-legal", 150)),
                 families={"f-legal": _rows(150, 0, "Counsel")})
    with _env(interval=0, _RETRY_BASE_DELAY=0):
        client = _Client({"acme": site})
        rows = asyncio.run(workday.fetch_workday(client, ACME))
        note = dict(workday.LAST_RUN_NOTES[ACME["slug"]])
    assert len(rows) == 150 and note["strategy"] == "full", note
    assert note["scope"]["why"] == "no family matched the keywords", note


def test_a_small_board_is_paged_in_full_even_with_a_family_facet():
    site = _Site(rows=_rows(40), total=40,
                 facets=_facets(("Product Management", "f-prod", 10),
                                ("Engineering", "f-eng", 30)),
                 families={"f-prod": _rows(10)})
    with _env(interval=0, _RETRY_BASE_DELAY=0):
        client = _Client({"acme": site})
        rows = asyncio.run(workday.fetch_workday(client, ACME))
        note = dict(workday.LAST_RUN_NOTES[ACME["slug"]])
    assert len(rows) == 40 and note["strategy"] == "full", note
    assert note["requests"] == 2, note            # complete board, 2 POSTs
    assert "at or under" in note["scope"]["why"], note["scope"]


# --------------------------------------------------------------------------- #
# store: scoped removals, deferral, board health
# --------------------------------------------------------------------------- #
class _KeepOpen:
    def __init__(self, conn):
        self._conn = conn

    def __getattr__(self, name):
        return getattr(self._conn, name)

    def close(self):
        pass


def _db():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(store._SCHEMA)
    store._migrate(conn)
    return conn


def _seed(conn, board, job_id, family=None, title="Product Manager",
          location="Remote - USA"):
    conn.execute(
        "INSERT INTO postings (ats, slug, job_id, company, title, location,"
        " remote, url, first_seen, last_seen, family) VALUES"
        " (?,?,?,?,?,?,?,?,?,?,?)",
        (board["ats"], board["slug"], job_id, board["name"], title, location,
         1, "https://x.test/" + job_id, STAMP, STAMP, family))
    conn.commit()


def _post(board, job_id, family=None, title="Product Manager"):
    row = {"company": board["name"], "ats": board["ats"], "slug": board["slug"],
           "job_id": job_id, "title": title, "location": "Remote - USA",
           "remote": True, "salary_min": None, "salary_max": None,
           "posted": "2026-12-01", "url": "https://x.test/" + job_id,
           "description": ""}
    if family:
        row["family"] = family
    return row


def _ingest(conn, fetches, watchlist):
    """refresh_from_fetch once per fetch result against one in-memory store."""
    real = (store.connect, config.load_watchlist, config.load_search_criteria)
    store.connect = lambda: _KeepOpen(conn)
    config.load_watchlist = lambda: list(watchlist)
    config.load_search_criteria = lambda: {"baseline": BASELINE}
    try:
        return [store.refresh_from_fetch(f) for f in fetches]
    finally:
        store.connect, config.load_watchlist, config.load_search_criteria = real


def _state(conn, job_id):
    r = conn.execute("SELECT removed_at, removed_reason, missed_runs, family "
                     "FROM postings WHERE job_id=?", (job_id,)).fetchone()
    return dict(r)


def _scoped(postings, selected=("Product",)):
    return {"postings": postings, "errors": [],
            "scopes": {ACME["slug"]: {"selected": list(selected)}}}


def test_a_row_that_leaves_a_paged_family_takes_the_usual_grace():
    conn = _db()
    _seed(conn, ACME, "P1", "Product")
    _seed(conn, ACME, "P2", "Product")
    fetch = _scoped([_post(ACME, "P1", "Product")])
    first, second = _ingest(conn, [fetch, fetch], [ACME])
    assert first["removed_count"] == 0 and first["pending_removal"] == 1, first
    assert second["removed_count"] == 1, second
    gone = _state(conn, "P2")
    assert gone["removed_at"] and gone["removed_reason"] is None, gone
    assert first["out_of_scope_count"] == 0 == second["out_of_scope_count"]
    conn.close()


def test_rows_outside_the_paged_families_are_retired_as_out_of_scope():
    conn = _db()
    _seed(conn, ACME, "P1", "Product")
    _seed(conn, ACME, "E1", "Engineering", title="Hardware Engineer")
    _seed(conn, ACME, "OLD", None, title="Hardware Engineer")   # pre-scoping
    (s,) = _ingest(conn, [_scoped([_post(ACME, "P1", "Product")])], [ACME])
    for jid in ("E1", "OLD"):
        got = _state(conn, jid)
        # retired on the FIRST scoped fetch, no grace: nothing will ever look
        # for these again, so waiting would only leave them active for longer
        assert got["removed_at"] and got["removed_reason"] == "out_of_scope", got
    assert _state(conn, "P1")["removed_at"] is None
    # ...and kept out of removed_count, which means "the employer took it down"
    assert s["removed_count"] == 0 and s["out_of_scope_count"] == 2, s
    run = conn.execute("SELECT removed_count, out_of_scope_count "
                       "FROM refresh_runs").fetchone()
    assert tuple(run) == (0, 2), tuple(run)
    conn.close()


def test_no_active_row_is_left_unseen_after_a_complete_scoped_fetch():
    conn = _db()
    for i in range(6):
        _seed(conn, ACME, "X%d" % i, None if i % 2 else "Sales", title="Rep")
    _seed(conn, ACME, "P1", "Product")
    fetch = _scoped([_post(ACME, "P1", "Product")])
    _ingest(conn, [fetch], [ACME])
    stale = [r["job_id"] for r in conn.execute(
        "SELECT job_id FROM postings WHERE removed_at IS NULL "
        "AND last_seen=?", (STAMP,))]
    assert stale == [], stale
    conn.close()


def test_the_transition_reports_baseline_passing_rows_left_out_of_scope():
    conn = _db()
    _seed(conn, ACME, "P1", "Product")
    _seed(conn, ACME, "E1", None, title="Product Manager, Silicon")  # passes
    _seed(conn, ACME, "E2", None, title="Hardware Engineer")         # does not
    _seed(conn, ACME, "E3", None, title="Product Manager, GPU",
          location="Bengaluru, India")                               # location
    conn.execute("UPDATE postings SET remote=0 WHERE job_id='E3'")
    (s,) = _ingest(conn, [_scoped([_post(ACME, "P1", "Product")])], [ACME])
    (r,) = s["scope_retired"]
    assert r["company"] == "Acme" and r["retired"] == 3, r
    assert r["baseline_passing"] == 1, r
    assert r["titles"] == ["Product Manager, Silicon"], r
    conn.close()


def test_an_out_of_scope_row_seen_again_is_relisted_and_loses_the_reason():
    conn = _db()
    _seed(conn, ACME, "P1", "Product")
    _seed(conn, ACME, "E1", "Engineering")
    narrow = _scoped([_post(ACME, "P1", "Product")])
    wide = _scoped([_post(ACME, "P1", "Product"),
                    _post(ACME, "E1", "Engineering")],
                   selected=("Product", "Engineering"))
    first, second = _ingest(conn, [narrow, wide], [ACME])
    got = _state(conn, "E1")
    assert got["removed_at"] is None and got["removed_reason"] is None, got
    assert second["relisted_count"] == 1, second
    conn.close()


def test_the_family_is_recorded_and_follows_a_refiled_posting():
    conn = _db()
    (s,) = _ingest(conn, [_scoped([_post(ACME, "N1", "Product")])], [ACME])
    assert _state(conn, "N1")["family"] == "Product" and s["new_count"] == 1
    _ingest(conn, [_scoped([_post(ACME, "N1", "Strategy")],
                           selected=("Product", "Strategy"))], [ACME])
    assert _state(conn, "N1")["family"] == "Strategy"
    # a fetch that does not know the family leaves the stored one alone
    _ingest(conn, [{"postings": [_post(ACME, "N1")], "errors": []}], [ACME])
    assert _state(conn, "N1")["family"] == "Strategy"
    conn.close()


def test_an_unscoped_fetch_keeps_the_old_removal_rule():
    # No scope for the board (full paging): every absent row takes the grace,
    # whatever its family, and nothing is called out of scope.
    conn = _db()
    _seed(conn, ACME, "P1", "Product")
    _seed(conn, ACME, "E1", None)
    fetch = {"postings": [_post(ACME, "P1")], "errors": []}
    first, second = _ingest(conn, [fetch, fetch], [ACME])
    assert first["removed_count"] == 0 and second["removed_count"] == 1
    assert _state(conn, "E1")["removed_reason"] is None
    assert second["out_of_scope_count"] == 0
    conn.close()


def _deferred(board, counts, attempted=None, reason="deferred"):
    return {"company": board["name"], "reason": reason, "counts": counts,
            "attempted": counts if attempted is None else attempted}


def test_a_deferred_board_removes_nothing_and_is_not_a_failure():
    conn = _db()
    _seed(conn, ACME, "P1", "Product")
    _seed(conn, ACME, "E1", None)
    # even with a scope on record: a deferred board proves nothing
    fetch = {"postings": [], "errors": [],
             "deferred": [_deferred(ACME, True, reason="challenged")],
             "scopes": {ACME["slug"]: {"selected": ["Product"]}}}
    (s,) = _ingest(conn, [fetch], [ACME])
    assert s["removed_count"] == 0 and s["out_of_scope_count"] == 0, s
    assert s["companies_failed"] == [], s["companies_failed"]
    assert [d["company"] for d in s["companies_deferred"]] == ["Acme"], s
    assert s["companies_ok"] == 0, s            # not fetched clean either
    for jid in ("P1", "E1"):
        got = _state(conn, jid)
        assert got["removed_at"] is None and got["missed_runs"] == 0, got
    conn.close()


def test_a_partial_scoped_fetch_removes_nothing():
    conn = _db()
    _seed(conn, ACME, "P1", "Product")
    _seed(conn, ACME, "E1", None)
    fetch = {"postings": [_post(ACME, "P1", "Product")], "errors": [],
             "incomplete": [{"company": "Acme", "reason": "family wall"}],
             "scopes": {ACME["slug"]: {"selected": ["Product"]}}}
    (s,) = _ingest(conn, [fetch], [ACME])
    assert s["removed_count"] == 0 and s["out_of_scope_count"] == 0, s
    assert _state(conn, "E1")["removed_at"] is None
    conn.close()


def test_a_board_deferred_run_after_run_surfaces_as_dark():
    conn = _db()
    _seed(conn, ACME, "P1", "Product")
    fetch = {"postings": [], "errors": [],
             "deferred": [_deferred(ACME, True, reason="challenged")]}
    runs = _ingest(conn, [fetch] * store._DARK_RUNS, [ACME])
    # runs before the threshold: deferred, never failed
    for s in runs[:-1]:
        assert s["companies_failed"] == [], s["companies_failed"]
    assert [d["streak"] for s in runs[:-1] for d in s["companies_deferred"]] \
        == list(range(1, store._DARK_RUNS)), runs
    # at the threshold it is a failed board with the whole streak behind it
    (f,) = runs[-1]["companies_failed"]
    assert f["company"] == "Acme" and f["consecutive"] == store._DARK_RUNS, f
    assert runs[-1]["companies_deferred"] == [], runs[-1]
    real = store.connect
    store.connect = lambda: _KeepOpen(conn)
    try:
        assert store.dark_boards() == {"Acme"}, store.dark_boards()
    finally:
        store.connect = real
    conn.close()


def test_a_clean_fetch_resets_the_deferral_streak():
    conn = _db()
    _seed(conn, ACME, "P1", "Product")
    blocked = {"postings": [], "errors": [],
               "deferred": [_deferred(ACME, True)]}
    clean = {"postings": [_post(ACME, "P1", "Product")], "errors": []}
    runs = _ingest(conn, [blocked, blocked, clean, blocked], [ACME])
    assert runs[2]["companies_deferred"] == [] and runs[2]["companies_ok"] == 1
    assert runs[3]["companies_deferred"][0]["streak"] == 1, runs[3]
    conn.close()


def test_a_board_already_failing_keeps_its_streak_through_the_lane():
    # The 15 boards that had failed 31 runs when the lane shipped: a lane run
    # that still cannot reach one extends the streak under the new reason.
    conn = _db()
    _seed(conn, ACME, "P1", None)
    conn.execute(
        "INSERT INTO refresh_runs (run_at, total_scanned, new_count, "
        "removed_count, relisted_count, companies_ok, companies_failed) "
        "VALUES (?,0,0,0,0,0,?)", (STAMP, json.dumps(
            [{"company": "Acme", "reason": "WorkdayError: http_429",
              "consecutive": 31}])))
    conn.commit()
    fetch = {"postings": [], "errors": [],
             "deferred": [_deferred(ACME, True, reason="challenged")]}
    (s,) = _ingest(conn, [fetch], [ACME])
    (f,) = s["companies_failed"]
    assert f["consecutive"] == 32 and f["reason"] == "challenged", f
    assert "carried" not in f, f
    conn.close()


def test_a_fast_refresh_carries_workday_board_health_over_unchanged():
    # The button skips Workday (counts False). A board that was failing must
    # stay in the failure log with the SAME streak: one click of Refresh must
    # not reset a dark board, nor advance a streak it never tested.
    conn = _db()
    _seed(conn, ACME, "P1", None)
    _seed(conn, BETA, "B1", None)
    conn.execute(
        "INSERT INTO refresh_runs (run_at, total_scanned, new_count, "
        "removed_count, relisted_count, companies_ok, companies_failed, "
        "companies_deferred) VALUES (?,0,0,0,0,0,?,?)",
        (STAMP,
         json.dumps([{"company": "Acme", "reason": "challenged",
                      "consecutive": 7}]),
         json.dumps([{"company": "Beta", "reason": "challenged",
                      "counts": True, "attempted": True, "streak": 2}])))
    conn.commit()
    fetch = {"postings": [], "errors": [],
             "deferred": [_deferred(ACME, False, reason="lane not run"),
                          _deferred(BETA, False, reason="lane not run")]}
    first, second = _ingest(conn, [fetch, fetch], [ACME, BETA])
    for s in (first, second):
        (f,) = s["companies_failed"]
        assert f["company"] == "Acme" and f["consecutive"] == 7, f
        assert f["carried"] is True, f
        (d,) = s["companies_deferred"]
        assert d["company"] == "Beta" and d["streak"] == 2, d
    for jid in ("P1", "B1"):
        assert _state(conn, jid)["removed_at"] is None
    assert conn.execute("SELECT COUNT(*) FROM refresh_runs").fetchone()[0] == 3
    conn.close()


def test_migration_to_v6_adds_the_scope_columns():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(store._SCHEMA)
    store._migrate(conn)
    for table, cols in (("postings", ("family", "removed_reason")),
                        ("refresh_runs", ("companies_deferred",
                                          "out_of_scope_count"))):
        conn.execute("ALTER TABLE %s DROP COLUMN %s" % (table, cols[0]))
        conn.execute("ALTER TABLE %s DROP COLUMN %s" % (table, cols[1]))
    conn.execute("PRAGMA user_version=5")
    conn.commit()
    store._migrate(conn)
    have = {r[1] for r in conn.execute("PRAGMA table_info(postings)")} \
        | {r[1] for r in conn.execute("PRAGMA table_info(refresh_runs)")}
    assert {"family", "removed_reason", "companies_deferred",
            "out_of_scope_count"} <= have, have
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 6
    conn.close()


def test_board_last_seen_reports_the_newest_sighting_per_board():
    conn = _db()
    _seed(conn, ACME, "P1")
    _seed(conn, ACME, "P2")
    _seed(conn, BETA, "B1")
    conn.execute("UPDATE postings SET last_seen='2026-12-01T00:00:00+00:00' "
                 "WHERE job_id='P2'")
    conn.commit()
    real = store.connect
    store.connect = lambda: _KeepOpen(conn)
    try:
        got = store.board_last_seen("workday")
    finally:
        store.connect = real
    assert got == {ACME["slug"]: "2026-12-01T00:00:00+00:00",
                   BETA["slug"]: STAMP}, got
    conn.close()


# --------------------------------------------------------------------------- #
# run shape: the fast refresh (web app button) and the full one, end to end
# through httpx.MockTransport and a temp-file store
# --------------------------------------------------------------------------- #
def _workday_handler(request, seen):
    seen.append(request.url.host)
    if request.method == "POST":
        body = json.loads(request.content)
        fids = (body.get("appliedFacets") or {}).get("jobFamilyGroup")
        product = _rows(3)
        if fids:
            page = product if fids == ["f-prod"] else []
            return httpx.Response(200, json={"jobPostings": page,
                                             "total": len(page), "facets": []})
        return httpx.Response(200, json={
            "jobPostings": _rows(20, 1000, "Hardware Engineer"), "total": 300,
            "facets": _facets(("Product Management", "f-prod", 3),
                              ("Engineering", "f-eng", 297))})
    return httpx.Response(200, json={"jobPostingInfo": {
        "jobDescription": "<p>Body.</p>", "location": "Remote - USA",
        "startDate": "2026-12-01"}})


class _run_env:
    """Everything refresh.run() touches, pinned: watchlist, criteria,
    applications, a temp-file store seeded with one stale Workday row, a temp
    digest, MockTransport HTTP, a fake-clock pacer."""

    def __enter__(self):
        self.tmp = tempfile.TemporaryDirectory()
        tmp = Path(self.tmp.name)
        self.hosts = []

        def handler(request):
            if "greenhouse" in request.url.host:
                self.hosts.append(request.url.host)
                return httpx.Response(200, json={"jobs": [
                    {"id": 7, "title": "Product Manager",
                     "location": {"name": "Remote"}, "content": "Body",
                     "updated_at": "2026-12-01"}]})
            return _workday_handler(request, self.hosts)

        real_client = httpx.AsyncClient
        self._saved = {
            "db": config.POSTINGS_DB_PATH, "digest": config.DIGEST_PATH,
            "watchlist": config.load_watchlist,
            "criteria": config.load_search_criteria,
            "apps": config.load_applications,
            "client": wl.httpx.AsyncClient,
            "pacer": workday._PACER, "lock": workday.LANE_LOCK_PATH,
        }
        config.POSTINGS_DB_PATH = tmp / "postings.db"
        config.DIGEST_PATH = tmp / "digest.md"
        config.load_watchlist = lambda: [GH, ACME]
        config.load_search_criteria = lambda: {"baseline": BASELINE}
        config.load_applications = lambda: []
        wl.httpx.AsyncClient = lambda **kw: real_client(
            transport=httpx.MockTransport(handler), **kw)
        clock = _Clock()
        workday._PACER = workday.Pacer(interval=5.0, clock=clock,
                                       sleep=clock.sleep)
        workday.LANE_LOCK_PATH = tmp / "lane.lock"
        workday.LAST_RUN_NOTES.clear()
        workday.LAST_LANE_NOTES.clear()
        conn = store.connect()
        _seed(conn, ACME, "STALE", None, title="Hardware Engineer")
        conn.execute(
            "INSERT INTO refresh_runs (run_at, total_scanned, new_count, "
            "removed_count, relisted_count, companies_ok, companies_failed) "
            "VALUES (?,0,0,0,0,0,?)", (STAMP, json.dumps(
                [{"company": "Acme", "reason": "WorkdayError: http_429",
                  "consecutive": 31}])))
        conn.commit()
        conn.close()
        return self

    def rows(self, sql, *args):
        conn = store.connect()
        try:
            return [dict(r) for r in conn.execute(sql, args)]
        finally:
            conn.close()

    def __exit__(self, *exc):
        config.POSTINGS_DB_PATH = self._saved["db"]
        config.DIGEST_PATH = self._saved["digest"]
        config.load_watchlist = self._saved["watchlist"]
        config.load_search_criteria = self._saved["criteria"]
        config.load_applications = self._saved["apps"]
        wl.httpx.AsyncClient = self._saved["client"]
        workday._PACER = self._saved["pacer"]
        workday.LANE_LOCK_PATH = self._saved["lock"]
        self.tmp.cleanup()
        return False


def test_the_fast_refresh_never_contacts_workday_and_leaves_it_untouched():
    with _run_env() as env:
        summary = asyncio.run(refresh.run(slow=False))
        assert env.hosts == ["boards-api.greenhouse.io"], env.hosts
        assert summary["total_scanned"] == 1 and summary["new_count"] == 1
        # Workday: not removed, not re-stamped, health carried, not re-failed
        (stale,) = env.rows("SELECT * FROM postings WHERE job_id='STALE'")
        assert stale["removed_at"] is None and stale["last_seen"] == STAMP
        assert stale["missed_runs"] == 0, stale
        (f,) = summary["companies_failed"]
        assert f["company"] == "Acme" and f["consecutive"] == 31, f
        assert f["carried"] is True, f
        assert summary["companies_ok"] == 1, summary["companies_ok"]
        # one row for the run; is_new still means first_seen == that run_at
        runs = env.rows("SELECT run_at FROM refresh_runs ORDER BY rowid")
        assert len(runs) == 2 and runs[-1]["run_at"] == summary["run_at"]
        (new,) = env.rows("SELECT first_seen FROM postings WHERE ats='greenhouse'")
        assert new["first_seen"] == summary["run_at"]
        assert "not re-checked this run" in config.DIGEST_PATH.read_text(
            encoding="utf-8")


def test_the_full_refresh_runs_both_lanes_into_one_run_row():
    with _run_env() as env:
        summary = asyncio.run(refresh.run())
        assert "acme.wd5.myworkdayjobs.com" in env.hosts, env.hosts
        assert summary["companies_failed"] == [], summary["companies_failed"]
        assert summary["companies_deferred"] == [], summary
        assert summary["companies_ok"] == 2
        # 1 greenhouse + 3 scoped Workday rows, all new in the SAME run
        assert summary["total_scanned"] == 4 and summary["new_count"] == 4
        stamps = {r["first_seen"] for r in env.rows(
            "SELECT first_seen FROM postings WHERE job_id!='STALE'")}
        assert stamps == {summary["run_at"]}, stamps
        assert len(env.rows("SELECT 1 FROM refresh_runs")) == 2
        # the stale pre-scoping row is retired as out of scope, not "removed"
        (stale,) = env.rows("SELECT * FROM postings WHERE job_id='STALE'")
        assert stale["removed_reason"] == "out_of_scope", stale
        assert summary["removed_count"] == 0
        assert summary["out_of_scope_count"] == 1
        fams = {r["family"] for r in env.rows(
            "SELECT family FROM postings WHERE ats='workday' "
            "AND job_id!='STALE'")}
        assert fams == {"Product Management"}, fams
        assert not workday.LANE_LOCK_PATH.exists()


def test_a_workday_only_refresh_leaves_the_fast_boards_alone():
    with _run_env() as env:
        summary = asyncio.run(refresh.run(fast=False))
        assert "boards-api.greenhouse.io" not in env.hosts, env.hosts
        assert [d["company"] for d in summary["companies_deferred"]] \
            == ["Greenhouse Co"], summary["companies_deferred"]
        assert summary["companies_failed"] == []


def test_the_live_mcp_fallback_does_not_run_the_slow_lane():
    # list_postings is awaited inside an MCP tool call when the store is stale.
    with _run_env() as env:
        got = asyncio.run(wl.list_postings(["Product Manager"], []))
        assert env.hosts == ["boards-api.greenhouse.io"], env.hosts
        assert [d["company"] for d in got["companies_deferred"]] == ["Acme"]


def test_the_web_apps_refresh_button_runs_the_fast_lane_only():
    try:
        from server import data_api
    except Exception as exc:                 # fastapi not installed (CI)
        print("SKIP  button endpoint (%s)" % type(exc).__name__)
        return
    seen = {}
    real = data_api.refresh_job.run

    async def fake_run(**kwargs):
        seen.update(kwargs)
        return {"run_at": "t", "total_scanned": 1, "new_count": 0,
                "removed_count": 0, "relisted_count": 0,
                "companies_failed": [
                    {"company": "Acme", "reason": "x", "consecutive": 31,
                     "carried": True},
                    {"company": "Cursor", "reason": "404", "consecutive": 2}],
                "companies_deferred": [{"company": "Beta", "reason": "r"}]}
    data_api.refresh_job.run = fake_run
    try:
        got = asyncio.run(data_api.refresh_postings())
    finally:
        data_api.refresh_job.run = real
    assert seen == {"slow": False}, seen
    # a carried Workday failure is not a result of this click
    assert got["boards_failed"] == ["Cursor"], got
    assert got["boards_deferred"] == ["Beta"], got


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items())
             if n.startswith("test_") and callable(f)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print("PASS  %s" % name)
        except AssertionError as exc:
            failed += 1
            print("FAIL  %s: %s" % (name, exc))
    print("%d/%d passed" % (len(tests) - failed, len(tests)))
    sys.exit(1 if failed else 0)
