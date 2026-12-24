"""Hosted ingest: the store's removal rules, plus primary postings, against a
real Postgres. Skipped unless APPLYER_TEST_DATABASE_URL is set (tests/conftest.py)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import ingest          # noqa: E402

GH = {"name": "Acme", "ats": "greenhouse", "slug": "acme"}
WD = {"name": "Acme", "ats": "workday", "slug": "acme:wd5:External"}


def row(job_id, title="Product Manager", board=GH, **over):
    return {"company": board["name"], "ats": board["ats"], "slug": board["slug"],
            "job_id": job_id, "title": title, "location": "New York, NY",
            "remote": False, "salary_min": None, "salary_max": None,
            "posted": "2026-12-01", "url": f"https://x.test/{job_id}",
            "description": f"About {job_id}. 5+ years of experience.", **over}


def run(db, *postings, watch=(GH,), errors=(), incomplete=()):
    ingest.push_watchlist(db, list(watch))
    ref = lambda b: {"company": b["name"], "ats": b["ats"], "slug": b["slug"],
                     "reason": "boom"}
    return ingest.ingest(db, ingest.active_boards(db), {
        "postings": list(postings), "errors": [ref(b) for b in errors],
        "incomplete": [ref(b) for b in incomplete]})


def rows(db, where="true"):
    return {r["external_id"]: r for r in db.execute(
        f"SELECT * FROM sourcing.postings WHERE {where}")}


def live(db):
    return set(rows(db, "removed_at IS NULL"))


def primaries(db):
    return set(rows(db, "is_primary"))


def test_same_fetch_twice_changes_nothing(db):
    first = run(db, row("1"), row("2", "Analyst"))
    before = rows(db)
    second = run(db, row("1"), row("2", "Analyst"))
    assert first["new_count"] == 2
    assert [second[k] for k in ("new_count", "changed_count", "removed_count")] == [0, 0, 0]
    assert rows(db) == before


def test_missing_posting_is_removed_then_relisted(db):
    run(db, row("1"), row("2", "Analyst"))
    assert run(db, row("1"))["removed_count"] == 1
    assert live(db) == {"1"}
    first_seen = rows(db)["2"]["first_seen"]
    assert run(db, row("1"), row("2", "Analyst"))["relisted_count"] == 1
    assert live(db) == {"1", "2"}
    assert rows(db)["2"]["first_seen"] == first_seen


def test_failed_or_incomplete_board_removes_nothing(db):
    run(db, row("1"), row("2", "Analyst"))
    run(db, errors=[GH])
    run(db, row("1"), incomplete=[GH])
    assert live(db) == {"1", "2"}
    results = [r["result"] for r in db.execute(
        "SELECT f.result FROM sourcing.board_fetches f "
        "JOIN sourcing.refresh_runs r ON r.id = f.run_id ORDER BY r.run_no")]
    assert results == ["ok", "failed", "incomplete"]


def test_workday_needs_two_misses_in_a_row(db):
    both = [row("1", board=WD), row("2", "Analyst", board=WD)]
    run(db, *both, watch=[WD])
    assert run(db, both[0], watch=[WD])["pending_removal"] == 1
    assert live(db) == {"1", "2"}
    run(db, *both, watch=[WD])                      # seen again: counter resets
    assert rows(db)["2"]["missed_runs"] == 0
    run(db, both[0], watch=[WD])
    assert run(db, both[0], watch=[WD])["removed_count"] == 1
    assert live(db) == {"1"}


def test_dropped_board_is_retired_but_empty_watchlist_is_ignored(db):
    other = {"name": "Other", "ats": "lever", "slug": "other"}
    run(db, row("1"), row("9", board=other), watch=[GH, other])
    ingest.push_watchlist(db, [])
    assert len(ingest.active_boards(db)) == 2
    assert run(db, row("1"), watch=[GH])["removed_count"] == 1
    assert live(db) == {"1"}


def test_blank_description_and_date_keep_what_is_stored(db):
    run(db, row("1", salary_min=None, description="Pays $150,000 - $180,000. 7+ years of experience."))
    was = rows(db)["1"]
    run(db, row("1", description="", posted=None, location="Austin, TX"))
    now = rows(db)["1"]
    assert now["location"] == "Austin, TX"
    for col in ("description", "jd_hash", "posted", "posted_at", "salary_min", "min_years"):
        assert now[col] == was[col] is not None, col


def test_text_arriving_later_is_stored(db):
    run(db, row("1", description=""))
    assert rows(db)["1"]["description"] is None
    assert run(db, row("1"))["changed_count"] == 1
    assert rows(db)["1"]["description"].startswith("About 1")


def test_primary_is_first_found_and_passes_on_when_removed(db):
    run(db, row("1"))
    run(db, row("1"), row("2", location="Austin, TX"), row("3", location="Boston, MA"))
    assert primaries(db) == {"1"}
    run(db, row("2", location="Austin, TX"), row("3", location="Boston, MA"))
    first = primaries(db)
    assert len(first) == 1 and first <= {"2", "3"}
    run(db, row("1"), row("2", location="Austin, TX"), row("3", location="Boston, MA"))
    assert primaries(db) == first                   # a relisting does not take it back


def test_retitled_primary_joins_its_new_group(db):
    run(db, row("1"), row("2", "Analyst"))
    run(db, row("1", "Analyst"), row("2", "Analyst"))
    assert primaries(db) == {"2"}


def test_companies_do_not_share_a_primary(db):
    other = {"name": "Other", "ats": "lever", "slug": "other"}
    run(db, row("1"), row("9", board=other), watch=[GH, other])
    assert primaries(db) == {"1", "9"}


def test_old_removed_text_is_dropped_but_the_row_and_hash_stay(db):
    run(db, row("1"), row("2", "Analyst"))
    run(db, row("1"))
    db.execute("UPDATE sourcing.postings SET removed_at = now() - interval '31 days' "
               "WHERE external_id = '2'")
    run(db, row("1"))
    old = rows(db)["2"]
    assert old["description"] is None and old["jd_hash"]


def test_changed_rows_carry_the_run_number(db):
    run(db, row("1"), row("2", "Analyst"))
    out = run(db, row("1", location="Austin, TX"), row("2", "Analyst"))
    assert {k: r["changed_run"] for k, r in rows(db).items()} == {"1": out["run_no"], "2": 1}


def test_workday_details_say_which_text_is_held(db):
    run(db, row("1", board=WD), row("2", board=WD, description=""), watch=[WD])
    held = ingest.workday_details(db)[WD["slug"]]
    assert set(held) == {"1"} and "description" not in held["1"]
