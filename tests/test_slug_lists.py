"""Discovery from published ATS slug lists.

Open-source lists name ~14,000 company boards. They are a discovery source
(src/providers/sluglists.py), read as untrusted data and probed a bounded
number per run (src/discover.py).

These tests pin: a list parses into exact (ats, slug) candidates; malformed
rows and hostile slugs are skipped, never interpolated into an ATS URL; a
board also named by a VC board keeps the VC attribution; a list that fails to
download is a reported source error and the other sources still run; the
slug-list tier has its own per-run budget, runs after the curated tier and
drains lists in config order; a listed board with no qualifying role waits
the long interval; a rate-limited probe is not written down as a dead board;
and the report decides "already on the watchlist" from the watchlist as it is
now, shows each board once and caps the table with an explicit remainder.

No network (httpx.MockTransport and fakes) and never the real postings.db:
the ledger lives in a temp file.

Standalone, like the rest of tests/ -- `python tests/test_slug_lists.py`.
"""

import asyncio
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import config, discover, store            # noqa: E402
from src.providers import discovery as disc        # noqa: E402
from src.providers import sluglists                # noqa: E402

ASHBY = {"name": "pub-ashby", "ats": "ashby", "enabled": True,
         "url": "https://lists.test/ashby.csv"}
GH = {"name": "pub-gh", "ats": "greenhouse", "enabled": True,
      "url": "https://lists.test/greenhouse.csv"}

GOOD_CSV = ("name,slug,url\n"
            "Acme Robotics,acme,https://jobs.ashbyhq.com/acme\n"
            "Globex,Globex-AI,https://jobs.ashbyhq.com/Globex-AI\n"
            "dot.co,dot.co,https://jobs.ashbyhq.com/dot.co\n")

HOSTILE_SLUGS = [
    "../../v1/admin", "acme/../../etc", "acme?x=1", "acme#frag", "acme/jobs",
    "a b", "acme%2Fadmin", "http://evil.test/x", "acme\\x", "-acme", "acme-",
    ".acme", "a..b", "", "   ", "x" * 65, "acme\nevil", "acme;rm -rf",
    "{{slug}}", "$(id)", "<script>", "acme@evil.test",
]


def _days_ago(n):
    return (datetime.now(timezone.utc) - timedelta(days=n)).isoformat(timespec="seconds")


# --------------------------------------------------------------------------- #
# parsing and validation
# --------------------------------------------------------------------------- #
def test_good_rows_become_exact_candidates():
    cands, skipped = sluglists.parse_slug_list(GOOD_CSV, ASHBY)
    assert skipped == 0
    assert [(c["ats"], c["slug"]) for c in cands] == [
        ("ashby", "acme"), ("ashby", "Globex-AI"), ("ashby", "dot.co")], cands
    first = cands[0]
    assert first["source"] == "sluglist:pub-ashby"
    assert first["source_key"] == "ashby:acme"
    assert first["company"] == "Acme Robotics"
    assert sluglists.is_list_source(first["source"])
    assert not sluglists.is_list_source("consider:a16z")


def test_malformed_rows_are_skipped_not_fatal():
    text = ("name,slug,url\n"
            "Acme,acme,https://jobs.ashbyhq.com/acme\n"
            "NoSlug,,\n"                               # empty slug
            "OnlyName\n"                               # short row
            'Quoted "mess,broken\n'                    # stray quote
            "Dup,ACME,x\n"                             # same board, other case
            "Extra,beta,u,more,cells,here\n"           # too many cells
            "Gamma,gamma,u\n")
    cands, skipped = sluglists.parse_slug_list(text, ASHBY)
    slugs = [c["slug"] for c in cands]
    assert "acme" in slugs and "gamma" in slugs and "beta" in slugs, slugs
    assert "ACME" not in slugs, "a case variant is the same board"
    assert skipped >= 2, skipped


def test_hostile_slugs_never_become_candidates():
    for bad in HOSTILE_SLUGS:
        assert sluglists.clean_slug("ashby", bad) is None, repr(bad)
    for bad in (None, 5, ["acme"], {"a": 1}):
        assert sluglists.clean_slug("ashby", bad) is None, repr(bad)
    text = "name,slug,url\n" + "".join(
        f'Bad,"{s}",u\n' for s in HOSTILE_SLUGS if '"' not in s and "\n" not in s)
    text += "Good,good-co,u\n"
    cands, skipped = sluglists.parse_slug_list(text, ASHBY)
    assert [c["slug"] for c in cands] == ["good-co"], cands
    assert skipped >= 15, skipped
    for c in cands:
        url = disc.board_url(c["ats"], c["slug"])
        assert url == "https://jobs.ashbyhq.com/good-co", url


def test_names_are_capped_and_stripped_of_markup():
    text = ("name,slug,url\n"
            + "A" * 500 + ",longname,u\n"
            "Evil | [click](javascript:x) <b>`co`</b>\x07,evil,u\n"
            ",noname,u\n")
    cands, _ = sluglists.parse_slug_list(text, ASHBY)
    by = {c["slug"]: c["company"] for c in cands}
    assert len(by["longname"]) == sluglists.MAX_NAME
    for ch in "|[]<>`\x07":
        assert ch not in by["evil"], (ch, by["evil"])
    assert by["noname"] == "noname", "a missing name falls back to the slug"


def test_list_that_is_not_a_list_raises():
    for text, entry in (
            ("<html>404 not found</html>", ASHBY),             # no slug column
            ("name,slug\nx,../etc\n", ASHBY),                  # nothing usable
            ("{not json", {**ASHBY, "format": "json"}),
            ('{"a": 1}', {**ASHBY, "format": "json"}),
            (GOOD_CSV, {**ASHBY, "ats": "taleo"}),
            (GOOD_CSV, {**ASHBY, "name": "bad name|x"}),
            (GOOD_CSV, {**ASHBY, "format": "pickle"})):
        try:
            sluglists.parse_slug_list(text, entry)
        except sluglists.SlugListError:
            continue
        raise AssertionError(f"expected SlugListError for {text[:30]!r} {entry}")


def test_json_lists_custom_columns_and_row_cap():
    entry = {**ASHBY, "format": "json", "slug_column": "board", "name_column": "co"}
    text = '[{"co": "Acme", "board": "acme"}, {"board": "../x"}, 7, "beta"]'
    cands, skipped = sluglists.parse_slug_list(text, entry)
    assert [(c["slug"], c["company"]) for c in cands] == [
        ("acme", "Acme"), ("beta", "beta")], cands
    assert skipped == 2
    many = "name,slug,url\n" + "".join(f"C{i},co{i},u\n" for i in range(50))
    cands, _ = sluglists.parse_slug_list(many, ASHBY, max_rows=10)
    assert len(cands) == 10


def test_workday_slug_comes_from_the_row_url():
    entry = {"name": "pub-wd", "ats": "workday", "url": "https://lists.test/wd.csv"}
    text = ("name,slug,url\n"
            "Acme,acme/External,https://acme.wd5.myworkdayjobs.com/External\n"
            "Evil,evil/x,https://evil.test/acme.wd5.myworkdayjobs.com/x\n"
            "NoUrl,nourl/Site,\n")
    cands, skipped = sluglists.parse_slug_list(text, entry)
    assert [c["slug"] for c in cands] == ["acme:wd5:External"], cands
    assert skipped == 2


# --------------------------------------------------------------------------- #
# gather: download, dedupe against a VC board, failed download
# --------------------------------------------------------------------------- #
CONSIDER_PAGE = ('<html><script>window.serverInitialData = {"csrfToken":"tok",'
                 '"fixedBoard":"fund-id"};</script></html>')
CONSIDER_BOARD = {"name": "fund", "url": "https://jobs.fund.test", "board_id": "x"}


def _handler(lists, consider_jobs=()):
    """lists: {path: (status, text)}; plus one Consider board at jobs.fund.test."""
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "jobs.fund.test":
            if request.method == "GET":
                return httpx.Response(200, text=CONSIDER_PAGE)
            return httpx.Response(200, json={"jobs": list(consider_jobs), "meta": {}})
        assert request.url.host == "lists.test", request.url
        status, text = lists[request.url.path]
        return httpx.Response(status, text=text)
    return handler


def _gather(cfg, handler):
    real = httpx.AsyncClient

    def patched(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real(*args, **kwargs)

    disc.httpx.AsyncClient = patched
    try:
        return asyncio.run(disc.gather_candidates(cfg))
    finally:
        disc.httpx.AsyncClient = real


def test_vc_board_attribution_wins_over_the_list():
    jobs = [{"applyUrl": "https://jobs.ashbyhq.com/acme/123",
             "companyName": "Acme (VC name)", "companyDomain": "acme.com"}]
    cands, errors = _gather(
        {"consider_boards": [CONSIDER_BOARD], "slug_lists": [ASHBY]},
        _handler({"/ashby.csv": (200, GOOD_CSV)}, jobs))
    assert errors == [], errors
    by = {(c["ats"], c["slug"]): c for c in cands}
    assert len(cands) == 3, cands
    assert by[("ashby", "acme")]["source"] == "consider:fund"
    assert by[("ashby", "acme")]["company"] == "Acme (VC name)"
    assert by[("ashby", "Globex-AI")]["source"] == "sluglist:pub-ashby"


def test_dedupe_is_case_insensitive_and_across_lists():
    jobs = [{"applyUrl": "https://jobs.ashbyhq.com/globex-ai/1", "companyName": "Globex"}]
    second = {**ASHBY, "name": "other-ashby", "url": "https://lists.test/other.csv"}
    cands, errors = _gather(
        {"consider_boards": [CONSIDER_BOARD], "slug_lists": [ASHBY, second]},
        _handler({"/ashby.csv": (200, GOOD_CSV),
                  "/other.csv": (200, "name,slug,url\nAcme,ACME,u\nNew,newco,u\n")}, jobs))
    assert errors == []
    sources = sorted((c["slug"].lower(), c["source"]) for c in cands)
    assert sources == [("acme", "sluglist:pub-ashby"), ("dot.co", "sluglist:pub-ashby"),
                       ("globex-ai", "consider:fund"),
                       ("newco", "sluglist:other-ashby")], sources


def test_failed_download_is_a_source_error_and_others_still_run():
    cands, errors = _gather(
        {"slug_lists": [ASHBY, GH]},
        _handler({"/ashby.csv": (503, "down"),
                  "/greenhouse.csv": (200, "name,slug,url\nBeta,beta,u\n")}))
    assert [(c["ats"], c["slug"]) for c in cands] == [("greenhouse", "beta")], cands
    assert len(errors) == 1 and errors[0]["source"] == "sluglist:pub-ashby", errors
    assert "SlugListError" in errors[0]["reason"] and "503" in errors[0]["reason"]


def test_bad_lists_are_errors_never_crashes():
    def boom(request):
        raise httpx.ConnectError("no route")

    for entry, handler in (
            ({**ASHBY, "url": "http://lists.test/ashby.csv"},          # not https
             _handler({"/ashby.csv": (200, GOOD_CSV)})),
            (ASHBY, _handler({"/ashby.csv": (200, "<html>moved</html>")})),
            (ASHBY, _handler({"/ashby.csv": (200, "x" * (sluglists.MAX_BYTES + 1))})),
            (ASHBY, boom)):
        cands, errors = _gather({"slug_lists": [entry]}, handler)
        assert cands == [], cands
        assert len(errors) == 1 and errors[0]["source"] == "sluglist:pub-ashby", errors


def test_disabled_list_is_not_downloaded():
    def handler(request):
        raise AssertionError("a disabled list must not be fetched")
    cands, errors = _gather({"slug_lists": [{**ASHBY, "enabled": False}]}, handler)
    assert cands == [] and errors == []


# --------------------------------------------------------------------------- #
# selection: budget, ordering, re-probe intervals
# --------------------------------------------------------------------------- #
def _listed(ats, slug, lst="pub"):
    return {"source": f"sluglist:{lst}-{ats}", "source_key": f"{ats}:{slug}",
            "company": slug, "domain": None, "ats": ats, "slug": slug}


def _ledger_row(cand, status, qualifying, days_ago, source=None):
    src = source or cand["source"]
    return (src, cand["source_key"]), {
        "source": src, "source_key": cand["source_key"], "company": cand["company"],
        "ats": cand["ats"], "slug": cand["slug"], "status": status,
        "active_count": 5, "title_matched": qualifying, "qualifying": qualifying,
        "on_watchlist": 0, "first_seen": _days_ago(days_ago),
        "last_probed": _days_ago(days_ago)}


def test_list_budget_and_config_order():
    cands = ([_listed("ashby", f"a{i}") for i in range(5)]
             + [_listed("greenhouse", f"g{i}") for i in range(5)])
    picked, queued = discover._select_listed(cands, {}, 14, 90, 7)
    assert [c["slug"] for c in picked] == ["a0", "a1", "a2", "a3", "a4", "g0", "g1"]
    assert queued == 3
    picked, queued = discover._select_listed(cands, {}, 14, 90, 0)
    assert len(picked) == 10 and queued == 0, "0 means no cap, as for the curated tier"


def test_listed_reprobe_intervals():
    hot, cold, dead, old_cold, err, fresh_hot, new = (
        _listed("ashby", s) for s in ("hot", "cold", "dead", "oldcold", "err",
                                      "freshhot", "new"))
    ledger = dict([
        _ledger_row(hot, "confirmed", 2, 20),        # qualifying: due after 14d
        _ledger_row(fresh_hot, "confirmed", 2, 3),   # qualifying, recent: wait
        _ledger_row(cold, "confirmed", 0, 20),       # zero qualifying: waits 90d
        _ledger_row(dead, "dead", 0, 20),            # dead: waits 90d
        _ledger_row(old_cold, "confirmed", 0, 100),  # zero qualifying, 100d: due
        _ledger_row(err, "error", 0, 1),             # transient error: always due
    ])
    picked, queued = discover._select_listed(
        [hot, cold, dead, old_cold, err, fresh_hot, new], ledger, 14, 90, 50)
    assert [c["slug"] for c in picked] == ["new", "oldcold", "hot", "err"], \
        [c["slug"] for c in picked]
    assert queued == 0


def test_board_probed_under_a_vc_source_is_not_probed_again_for_the_list():
    cand = _listed("ashby", "Acme")
    key, row = _ledger_row({**cand, "source_key": "ashby:acme", "slug": "acme"},
                           "confirmed", 0, 5, source="consider:a16z")
    picked, _ = discover._select_listed([cand], {key: row}, 14, 90, 50)
    assert picked == [], "the VC-board probe of the same board is recent enough"


class _Env:
    """A discovery run with a temp ledger, fake sources and fake ATS boards."""

    def __init__(self, candidates, limits, watchlist=(), boards=None):
        self.candidates = candidates
        self.cfg = {"limits": limits}
        self.watchlist = list(watchlist)
        self.boards = boards or {}          # (ats, slug) -> qualifying | "gone" | "error"
        self.fetched = []
        self.tmp = tempfile.TemporaryDirectory()
        self.saved = {}

    def __enter__(self):
        async def gather(cfg):
            return list(self.candidates), []

        async def fetch_board(client, ats, slug):
            self.fetched.append((ats, slug))
            got = self.boards.get((ats, slug), 0)
            if got in ("gone", "error"):
                return None, got
            return [{"q": True}] * got + [{"q": False}], "ok"

        def count(postings, baseline=None):
            q = sum(1 for p in postings if p["q"])
            return len(postings), q, q

        patches = [
            (config, "POSTINGS_DB_PATH", Path(self.tmp.name) / "postings.db"),
            (config, "load_discovery_config", lambda: self.cfg),
            (config, "load_search_criteria", lambda: {"baseline": {}}),
            (config, "load_watchlist", lambda: list(self.watchlist)),
            (disc, "gather_candidates", gather),
            (disc, "_fetch_board", fetch_board),
            (store, "count_board_baseline", count),
        ]
        for obj, name, new in patches:
            self.saved[(obj, name)] = getattr(obj, name)
            setattr(obj, name, new)
        return self

    def __exit__(self, *exc):
        for (obj, name), old in self.saved.items():
            setattr(obj, name, old)
        try:
            self.tmp.cleanup()
        except OSError:
            pass                     # Windows may still hold the WAL file

    def run(self):
        return asyncio.run(discover.run())


def _vc(slug, fund="a16z"):
    return {"source": f"consider:{fund}", "source_key": f"ashby:{slug}",
            "company": slug.title(), "domain": None, "ats": "ashby", "slug": slug}


def test_run_gives_each_tier_its_own_budget_curated_first():
    curated = [_vc(f"vc{i}") for i in range(6)]
    listed = [_listed("ashby", f"l{i}") for i in range(10)]
    # lists come back from gather AFTER curated here, but order must not matter
    with _Env(listed + curated, {"max_probes_per_run": 4, "probe_concurrency": 1,
                                 "max_list_probes_per_run": 3}) as env:
        first = env.run()
        assert first["probed_curated"] == 4 and first["probed_listed"] == 3, first
        assert first["queued_curated"] == 2 and first["queued_listed"] == 7, first
        assert [s for _, s in env.fetched] == ["vc0", "vc1", "vc2", "vc3",
                                               "l0", "l1", "l2"], env.fetched
        assert first["by_source"] == {"consider:a16z": 6, "sluglist:pub-ashby": 10}
        # incremental: the next run takes up where this one stopped
        env.fetched.clear()
        second = env.run()
        assert [s for _, s in env.fetched] == ["vc4", "vc5", "l3", "l4", "l5"], env.fetched
        assert second["queued_curated"] == 0 and second["queued_listed"] == 4, second


def test_list_does_not_eat_the_curated_budget_and_vice_versa():
    with _Env([_listed("ashby", f"l{i}") for i in range(10)],
              {"max_probes_per_run": 50, "max_list_probes_per_run": 3}) as env:
        s = env.run()
        assert s["probed"] == 3, "unused curated budget is not handed to the list tier"
    with _Env([_vc(f"vc{i}") for i in range(10)],
              {"max_probes_per_run": 4, "max_list_probes_per_run": 500}) as env:
        s = env.run()
        assert s["probed"] == 4, "nor the list budget to the curated tier"


def test_listed_board_on_the_watchlist_is_not_probed():
    with _Env([_listed("ashby", "Zip"), _listed("ashby", "newco")],
              {"max_list_probes_per_run": 10},
              watchlist=[{"name": "Zip", "ats": "ashby", "slug": "zip"}]) as env:
        env.run()
        assert env.fetched == [("ashby", "newco")], env.fetched


def test_transient_failure_is_error_not_dead_and_is_retried():
    cands = [_listed("ashby", "limited"), _listed("ashby", "gone")]
    with _Env(cands, {"max_list_probes_per_run": 10},
              boards={("ashby", "limited"): "error", ("ashby", "gone"): "gone"}) as env:
        s = env.run()
        assert s["errors_this_run"] == 1 and s["dead_this_run"] == 1, s
        ledger = store.load_candidates()
        assert ledger[("sluglist:pub-ashby", "ashby:limited")]["status"] == "error"
        assert ledger[("sluglist:pub-ashby", "ashby:gone")]["status"] == "dead"
        env.fetched.clear()
        env.boards[("ashby", "limited")] = 2
        env.run()
        assert env.fetched == [("ashby", "limited")], "only the errored board is retried"
        assert store.load_candidates()[
            ("sluglist:pub-ashby", "ashby:limited")]["qualifying"] == 2


def test_breaker_stops_probing_an_ats_that_keeps_failing():
    n = disc.BREAKER_TRIP + 15
    cands = [_listed("ashby", f"a{i}") for i in range(n)] + [_listed("lever", "ok")]
    boards = {("ashby", f"a{i}"): "error" for i in range(n)}
    with _Env(cands, {"max_list_probes_per_run": 500, "probe_concurrency": 1},
              boards=boards) as env:
        s = env.run()
        assert len([f for f in env.fetched if f[0] == "ashby"]) == disc.BREAKER_TRIP
        assert ("lever", "ok") in env.fetched, "other ATSes carry on"
        assert s["skipped_rate_limited"] == 15 and s["queued"] == 15, s
        assert len(store.load_candidates()) == disc.BREAKER_TRIP + 1, \
            "a skipped probe writes nothing to the ledger"


# --------------------------------------------------------------------------- #
# report
# --------------------------------------------------------------------------- #
SUMMARY = {"candidates_seen": 0, "probed": 0, "confirmed_this_run": 0,
           "queued": 0, "source_errors": []}


def _seed(rows):
    conn = store.connect()
    try:
        for r in rows:
            store.upsert_candidate(conn, r)
        conn.commit()
    finally:
        conn.close()


def _result(cand, qualifying, status="confirmed", on_watchlist=0):
    return {**cand, "status": status, "active_count": 10 + qualifying,
            "title_matched": qualifying, "qualifying": qualifying,
            "on_watchlist": on_watchlist}


def _table(report):
    return [ln for ln in report.splitlines()
            if ln.startswith("| ") and "jobs.ashbyhq.com" in ln]


def test_report_decides_on_watchlist_from_the_current_watchlist():
    zip_, headway, newco = _vc("zip"), _vc("Headway"), _vc("newco")
    with _Env([], {}) as env:
        # probed while NOT on the watchlist (flag 0); "stale" is flagged 1 but
        # has since been taken off the watchlist
        _seed([_result(zip_, 8), _result(headway, 3), _result(newco, 2),
               _result(_vc("stale"), 4, on_watchlist=1)])
        env.watchlist = [{"name": "Zip", "ats": "ashby", "slug": "zip"},
                         {"name": "Headway", "ats": "Ashby", "slug": "headway"}]
        report = discover.build_report(SUMMARY)
        table = "\n".join(_table(report))
        assert "/zip " not in table and "/Headway " not in table, table
        assert "/newco " in table and "/stale " in table, table
        assert "Proposed watchlist additions (2)" in report
        assert "_2 confirmed board(s) already on the watchlist" in report, report
        # adopt newco by hand -> gone from the next report, with no re-probe
        env.watchlist.append({"name": "NewCo", "ats": "ashby", "slug": "newco"})
        assert "/newco " not in "\n".join(_table(discover.build_report(SUMMARY)))


def test_report_caps_the_table_and_says_how_many_more():
    rows = [_result(_vc(f"vc{i}"), 9) for i in range(3)]
    rows += [_result(_listed("ashby", f"l{i:02d}"), 1) for i in range(10)]
    with _Env([], {"report_max_rows": 5}):
        _seed(rows)
        report = discover.build_report(SUMMARY)
        table = _table(report)
        assert len(table) == 5, len(table)
        assert all("consider:a16z" in ln for ln in table[:3]), "ranked as before"
        assert "sluglist:pub-ashby" in table[3], "the source column is kept"
        assert "Proposed watchlist additions (13)" in report
        assert "_3 from a VC board or YC (a quality signal), 10 from a published" in report
        assert "...and 8 more with 1 or fewer qualifying roles (0 from a VC board " \
               "or YC, 8 from a slug list only)" in report, report
    with _Env([], {"report_max_rows": 0}):
        _seed(rows)
        report = discover.build_report(SUMMARY)
        assert len(_table(report)) == 13 and "more with" not in report


def test_report_shows_a_board_once_with_the_vc_attribution():
    listed = _listed("ashby", "Acme")
    with _Env([], {}):
        _seed([_result(listed, 2), _result(_vc("acme"), 2)])
        table = _table(discover.build_report(SUMMARY))
        assert len(table) == 1 and "consider:a16z" in table[0], table


def test_report_cells_cannot_break_the_table():
    cand = {**_vc("pipes"), "company": "A | B\n| injected | row |"}
    with _Env([], {}):
        _seed([_result(cand, 1)])
        report = discover.build_report(
            {**SUMMARY, "source_errors": [{"source": "sluglist:x", "reason": "a\n# b"}]})
        table = _table(report)
        assert len(table) == 1 and table[0].count("|") == 7, table
        assert "- sluglist:x: a # b" in report


if __name__ == "__main__":
    failed = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"ok   {name}")
            except Exception as exc:     # noqa: BLE001
                failed += 1
                print(f"FAIL {name}: {type(exc).__name__}: {exc}")
    sys.exit(1 if failed else 0)
