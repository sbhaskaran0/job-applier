"""One answer per company, one record per application."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import config, data, personal          # noqa: E402

ESSAY = "Because " + "the mission matters to me. " * 10


def answers():
    return [(e["question"], e["scope"], e["company"], e["answer"]) for e in config.load_history()]


def capture(company, *pairs, log=False):
    return data.capture_submission(
        [{"label": q, "kind": "textarea" if len(a) > 150 else "text", "current_value": a}
         for q, a in pairs], company=company, job_title="PM", log_application=log)


def test_companies_keep_their_own_answer(profile):
    data.save_answer("Why us?", "Acme answer", "company", "Acme")
    data.save_answer("Why us?*", "Bolt answer", "company", "Bolt")
    data.save_answer("Why us?", "Acme v2", "company", "ACME")
    assert sorted((c, a) for _q, _s, c, a in answers()) == [("ACME", "Acme v2"), ("Bolt", "Bolt answer")]


def test_captured_essay_leaves_shared_and_other_answers_alone(profile):
    data.save_answer("Why us?", "For Bolt", "company", "Bolt")
    data.save_answer("Why us?", "Shared", "evergreen", "")
    capture("Acme", ("Why us?", ESSAY))
    assert len(answers()) == 3
    assert {a for *_x, a in answers()} >= {"For Bolt", "Shared"}


def test_capture_updates_the_answer_saved_for_that_company(profile):
    data.save_answer("Notice?", "Two weeks", "company", "Acme")
    capture("Acme", ("Notice?", "One month"))
    assert [(s, c, a) for _q, s, c, a in answers()] == [("company", "Acme", "One month")]


def test_captured_shared_fact_carries_no_company(profile):
    capture("Acme", ("Favourite tool", "Figma"))
    assert answers() == [("Favourite tool", "evergreen", "", "Figma")]


def test_explicit_save_can_reclassify(profile):
    data.save_answer("Tool?", "Figma", "conditional")
    data.save_answer("Tool?", "Figma", "evergreen")
    data.save_answer("Why?", "x", "company", "Acme")
    data.save_answer("Why?", "x", "conditional", "Acme")
    assert [(s, c) for _q, s, c, _a in answers()] == [("evergreen", ""), ("conditional", "Acme")]


def test_this_company_wins_a_tie_in_search(profile):
    for c in "ABCDE":
        data.save_answer("Why us?", f"for {c}", "company", c)
    assert data.search_history("Why us?", top_k=1, company="e")[0]["answer"] == "for E"


def _log(status, day, monkeypatch):
    class Day(data.date):
        @classmethod
        def today(cls):
            return cls.fromisoformat(day)
    monkeypatch.setattr(data, "date", Day)
    data.log_application_record("Acme", "PM", "https://x.test/1", status,
                                [{"question": "q", "answer": day}])


def test_retry_updates_and_second_application_adds(profile, monkeypatch):
    _log("attempted", "2026-01-01", monkeypatch)
    _log("submitted", "2026-01-02", monkeypatch)
    _log("submitted", "2026-01-02", monkeypatch)
    assert [(a["date"], a["status"]) for a in config.load_applications()] == [("2026-01-02", "submitted")]
    first = data.set_application_outcome("Acme", "PM", outcome="rejected")["application"]
    _log("submitted", "2026-06-01", monkeypatch)
    old, new = config.load_applications()
    assert old == first and new["date"] == "2026-06-01" and "outcome" not in new
    assert old["id"] != new["id"]


def test_outcome_goes_to_the_latest_or_the_named_record(profile, monkeypatch):
    _log("submitted", "2026-01-02", monkeypatch)
    _log("submitted", "2026-06-01", monkeypatch)
    old, new = config.load_applications()
    assert data.set_application_outcome("Acme", "PM", outcome="screen")["application"]["id"] == new["id"]
    assert data.set_application_outcome(application_id=old["id"], outcome="ghosted")["application"]["id"] == old["id"]


def test_ethnicity_is_not_the_city(profile):
    for q in ("Race/Ethnicity", "What is your ethnicity?*", "How do you identify? (race/ethnicity)"):
        assert data.get_profile_field(q)["eeo"], q
    assert data.get_profile_field("In what capacity did you work?")["value"] is None
    assert data.get_profile_field("Which city do you live in?")["value"] == "Austin"


def test_private_questions(profile):
    for q in ("Gender", "Are you a protected veteran?", "Personal Pronouns", "Password",
              "Security code 2", "Do you identify as LGBT2QIA+?", "Disability status",
              "Race", "Hispanic/Latino"):
        assert personal.is_private(q), q
    for q in ("Why us?", "How do you embrace change?", "Do you trace issues to root cause?"):
        assert not personal.is_private(q), q


def test_the_log_keeps_the_posting_link_not_the_thank_you_page(profile):
    gh = "https://job-boards.greenhouse.io/embed/job_app{}?for=acme&token=5244368007"
    for title, given, kept in (
            ("A", gh.format("/confirmation"), gh.format("")),
            ("B", "https://job-boards.greenhouse.io/acme/jobs/79504/confirmation",
             "https://job-boards.greenhouse.io/acme/jobs/79504"),
            ("C", "https://jobs.lever.co/acme/1f2e/thanks", "https://jobs.lever.co/acme/1f2e"),
            ("D", "https://x.test/confirmation-specialist/12", "https://x.test/confirmation-specialist/12")):
        data.log_application_record(company="Acme", job_title=title, url=given)
        assert config.load_applications()[-1]["url"] == kept


def test_earlier_applications_get_their_own_record():
    split = personal.split_earlier([
        {"company": "A", "job_title": "T", "date": "2026-09-01", "status": "submitted",
         "prior_submissions": [{"date": "2026-05-01", "status": "manual_submission"}]},
        {"company": "B", "job_title": "T", "date": "2026-10-01", "status": "submitted",
         "previous_submissions": ["2026-09-28"]}])
    assert [(a["company"], a["date"], a["status"]) for a in split] == [
        ("A", "2026-05-01", "manual_submission"), ("A", "2026-09-01", "submitted"),
        ("B", "2026-09-28", "submitted"), ("B", "2026-10-01", "submitted")]
    assert not any("prior" in k or "previous" in k for a in split for k in a)
