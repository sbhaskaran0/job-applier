"""Uploading applications and answers. Needs APPLYER_TEST_DATABASE_URL."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import config, data, ingest, personal          # noqa: E402

GH = {"name": "Acme", "ats": "greenhouse", "slug": "acme"}


def table(db, name):
    out = db.execute(f"SELECT * FROM applying.{name}").fetchall()
    db.rollback()
    return out


def offline(*_a, **_k):
    raise OSError("no network")


@pytest.fixture
def posted(db):
    ingest.push_watchlist(db, [GH])
    ingest.ingest(db, ingest.active_boards(db), {"errors": [], "postings": [{
        "company": "Acme", "ats": "greenhouse", "slug": "acme", "job_id": "4455667",
        "title": "PM", "location": "", "remote": False, "url": "u", "posted": None,
        "description": "d"}]})


def test_offline_save_arrives_exactly_once(profile, posted, connect_pg, db):
    data.save_answer("Why us?", "Because", "company", "Acme")
    data.log_application_record("Acme", "PM", "https://boards.greenhouse.io/acme/jobs/4455667?x=1",
                                fields=[{"question": "Why us?", "answer": "Because"}])
    with pytest.raises(OSError):
        personal.push(offline)
    assert personal.status()["waiting"] == 2
    assert personal.push(connect_pg) == {"sent": 2, "error": None}
    assert personal.push(offline) == {"sent": 0, "error": None}     # nothing to send
    (app,), (sent,), (answer,) = (table(db, t) for t in
                                  ("applications", "application_answers", "answers"))
    assert app["posting_id"] and sent["answer_id"] == answer["id"]
    (profile.data_dir / "cloud-sync.json").unlink()                 # lost state: resend
    personal.push(connect_pg)
    assert len(table(db, "applications")) == len(table(db, "application_answers")) == 1


def test_eeo_secrets_and_chrome_are_never_uploaded(profile, connect_pg, db):
    private = ["Race/Ethnicity", "Gender identity", "Password", "Security code 1", "Pronouns"]
    config.save_history([{"question": q, "answer": "PRIVATE", "scope": "evergreen",
                          "company": "", "date": "2026-01-01"} for q in [*private, "Tool?"]])
    data.log_application_record("Acme", "PM", "u", fields=[
        {"question": q, "answer": "PRIVATE"} for q in [*private, "Tool?"]])
    personal.push(connect_pg)
    assert [r["question"] for r in table(db, "answers")] == ["Tool?"]
    assert [r["question"] for r in table(db, "application_answers")] == ["Tool?"]
    assert len(config.load_history()) == 6                          # still here


def test_edit_and_delete_are_mirrored(profile, connect_pg, db):
    data.save_answer("A?", "1")
    data.save_answer("B?", "1")
    personal.push(connect_pg)
    data.save_answer("A?", "2")
    config.save_history([e for e in config.load_history() if e["question"] == "A?"])
    assert personal.push(connect_pg)["sent"] == 1
    (row,) = table(db, "answers")
    assert (row["answer"], row["version"], row["alternates"]) == ("2", 2, ["1"])


def test_damaged_file_does_not_empty_the_database(profile, connect_pg, db):
    for i in range(3):
        data.save_answer(f"Q{i}?", "1")
    personal.push(connect_pg)
    profile.history_json.write_text("{broken", encoding="utf-8")
    assert "not deleting" in personal.push(connect_pg)["error"]
    assert len(table(db, "answers")) == 3


def test_one_bad_record_does_not_block_the_rest(profile, connect_pg, db):
    config.save_applications([
        {"company": "Acme", "job_title": f"T{i}", "url": "", "status": "submitted",
         "date": "not a date" if i == 2 else "2026-01-01", "fields": []} for i in range(5)])
    result = personal.push(connect_pg)
    assert result["sent"] == 4 and "DataError" in result["error"] or "Datetime" in result["error"]
    assert len(table(db, "applications")) == 4 and personal.status()["waiting"] == 1


def test_first_use_splits_history_and_keeps_the_originals(profile, connect_pg, db):
    original = [{"company": "Acme", "job_title": "PM", "url": "u", "date": "2026-10-01",
                 "status": "submitted", "fields": [], "previous_submissions": ["2026-09-28"]}]
    config.save_applications(original)
    personal.push(connect_pg)
    assert len(table(db, "applications")) == 2
    kept = json.loads((profile.data_dir / "applications.json.before-cloud").read_text("utf-8"))
    assert kept == original


def test_two_copies_of_an_old_file_agree(profile, connect_pg, db):
    """The database is filled from one copy; another copy that has changed
    since takes over without leaving duplicates or stale rows."""
    old = [{"company": "Acme", "job_title": t, "url": "u", "date": "2026-10-01",
            "status": "attempted", "fields": []} for t in ("PM", "Lead")]
    config.save_applications(old)
    personal.push(connect_pg)
    ids = {r["title"]: r["id"] for r in table(db, "applications")}
    (profile.data_dir / "cloud-sync.json").unlink()
    old[1].update(date="2026-10-05", status="submitted")
    for a in old:
        a.pop("id", None)
    config.save_applications(old)
    assert personal.push(connect_pg)["error"] is None
    rows = {r["title"]: r for r in table(db, "applications")}
    assert len(rows) == 2 == len(table(db, "applications"))
    assert rows["PM"]["id"] == ids["PM"] and rows["Lead"]["status"] == "submitted"


def test_restore_round_trip(profile, posted, connect_pg):
    data.save_answer("Why us?", "Because", "company", "Acme")
    data.save_answer("Tool?", "Figma")
    data.log_application_record("Acme", "PM", "u", fields=[{"question": "Tool?", "answer": "Figma"}])
    data.set_application_outcome("Acme", "PM", outcome="screen")
    personal.push(connect_pg)
    before = config.load_applications(), config.load_history()
    for f in ("applications.json", "history.json", "cloud-sync.json"):
        (profile.data_dir / f).unlink()
    assert personal.restore(connect_pg) == {"applications": 1, "answers": 2}
    by_id = lambda records: sorted(records, key=lambda r: r["id"])      # noqa: E731
    assert config.load_applications() == before[0]
    assert by_id(config.load_history()) == by_id(before[1])
    assert personal.status()["waiting"] == 0
