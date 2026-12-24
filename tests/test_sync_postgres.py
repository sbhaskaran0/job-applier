"""Pulling hosted postings into the local store. Needs APPLYER_TEST_DATABASE_URL."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import ingest, store, sync             # noqa: E402

GH = {"name": "Acme", "ats": "greenhouse", "slug": "acme"}
LV = {"name": "Bolt", "ats": "lever", "slug": "bolt"}


def row(job_id, title="Product Manager", board=GH, **over):
    return {"company": board["name"], "ats": board["ats"], "slug": board["slug"],
            "job_id": job_id, "title": title, "location": "New York, NY", "remote": False,
            "salary_min": None, "salary_max": None, "posted": "2026-12-01",
            "url": f"https://x.test/{job_id}", "description": f"About {job_id}.", **over}


@pytest.fixture
def cycle(profile, db):
    """cycle(postings...) = one hosted refresh, then one sync."""
    local = store.connect()

    def go(*postings, errors=(), pull=True):
        ingest.push_watchlist(db, [GH, LV])
        ingest.ingest(db, ingest.active_boards(db), {"postings": list(postings), "errors": [
            {"company": b["name"], "ats": b["ats"], "slug": b["slug"], "reason": "x"} for b in errors]})
        db.commit()
        return sync.pull(db, local) if pull else None
    go.local = local
    yield go
    local.close()


def feed():
    return {p["title"]: p for p in store.list_postings_from_store()["postings"]}


def test_pull_then_nothing_to_do(cycle, db):
    out = cycle(row("1"), row("2", "Analyst"))
    assert (out["pulled"], out["texts"], out["new_count"], out["new_qualifying"]) == (2, 2, 2, 1)
    card = feed()["Product Manager"]
    assert card["is_new"] and card["locations"] == ["New York"] and card["snippet"] == "About 1."
    assert store.posting_description("https://x.test/1") == "About 1."
    assert sync.pull(db, cycle.local) is None


def test_only_changed_rows_and_text_travel(cycle):
    cycle(row("1"), row("2", "Analyst"))
    out = cycle(row("1", location="Austin, TX"), row("2", "Analyst"))
    assert (out["pulled"], out["texts"]) == (1, 0)
    assert store.posting_description("https://x.test/1") == "About 1."
    out = cycle(row("1", location="Austin, TX", description="New text"), row("2", "Analyst"))
    assert (out["pulled"], out["texts"]) == (1, 1)
    assert store.posting_description("https://x.test/1") == "New text"


def test_several_missed_runs_arrive_together(cycle):
    cycle(row("1"))
    cycle(row("1"), row("2", "Product Manager, Ads"), pull=False)
    out = cycle(row("2", "Product Manager, Ads"), row("3", "Product Manager, Pay"))
    assert (out["new_count"], out["removed_count"]) == (2, 1)
    assert {r["title"] for r in out["new_rows"]} == {"Product Manager, Ads", "Product Manager, Pay"}
    assert set(feed()) == {"Product Manager, Ads", "Product Manager, Pay"}
    assert len(cycle.local.execute("SELECT * FROM refresh_runs").fetchall()) == 3


def test_consecutive_failures_reach_dark_boards(cycle):
    for _ in range(3):
        cycle(row("1"), errors=[LV])
    assert store.dark_boards() == {"Bolt"}
    cycle(row("1"))
    assert store.dark_boards() == set()


def test_adopting_an_existing_store_downloads_no_text(cycle, db):
    cycle(row("1"), pull=False)
    cycle.local.execute(
        "INSERT INTO postings (ats, slug, job_id, title, description, first_seen, last_seen) "
        "VALUES ('greenhouse','acme','1','Product Manager','About 1.','x','x')")
    out = sync.pull(db, cycle.local)
    assert (out["pulled"], out["texts"]) == (1, 0)


def test_card_links_primary_and_merges_reposts(cycle):
    cycle(row("1"))
    cycle(row("1"), row("2", posted="2026-12-20"))
    card = feed()["Product Manager"]
    assert (card["url"], card["posted_at"][:10], card["is_new"]) == (
        "https://x.test/1", "2026-12-20", False)
    cycle(row("2", posted="2026-12-20"))
    assert feed()["Product Manager"]["url"] == "https://x.test/2"


def test_primary_failing_the_criteria_never_supplies_the_link(cycle):
    cycle(row("1", location="Paris, France"))
    cycle(row("1", location="Paris, France"), row("2"))
    card = feed()["Product Manager"]
    assert card["url"] == "https://x.test/2" and card["locations"] == ["New York"]


def test_retitled_job_still_counts_as_applied(cycle, profile):
    profile.applications_json.write_text(json.dumps([{
        "company": "Acme", "job_title": "Old Name", "url": "https://x.test/acme/jobs/4455667",
        "date": "2026-01-01", "status": "submitted", "fields": []}]), encoding="utf-8")
    cycle(row("4455667"), row("7654321", "Product Manager, Ads"))
    assert {t: p["already_applied"] for t, p in feed().items()} == {
        "Product Manager": True, "Product Manager, Ads": False}


def test_unreachable_database_is_reported_not_raised(profile, monkeypatch):
    pytest.importorskip("psycopg")
    monkeypatch.setenv("JOB_APPLIER_DATASTORE", "cloud")
    monkeypatch.setenv("APPLYER_APP_URL", "postgresql://nobody@127.0.0.1:1/none")
    monkeypatch.setattr(sync, "_last_try", 0.0)
    assert "Connection" in (sync.refresh_if_stale() or "")
    assert sync.refresh_if_stale() is None          # not retried straight away
