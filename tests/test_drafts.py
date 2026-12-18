"""Drafts core (src/drafts.py) + the history helpers it relies on.

Every test runs against a throwaway profile in tmp_path (profiles.active is
monkeypatched), never a real profile's data. PDF export is stubbed out.
"""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import config, data, datastore, drafts, profiles, tailor  # noqa: E402

NAME = "Alex Example"


def _unpin_config(monkeypatch):
    """config's per-profile paths are lazy (config.__getattr__). If any test
    ever assigned one (config.RESUMES_DIR = ...), it would shadow the lazy
    lookup and these tests would write into a REAL profile: drop any such
    pin for the duration of the test."""
    for name in config._PROFILE_ATTRS:
        if name in vars(config):
            monkeypatch.delattr(config, name)
    # Other test modules replace config.load_user_profile for the whole
    # session (test_profile_aliases does it at import): pin ours.
    monkeypatch.setattr(config, "load_user_profile", lambda: {
        "full_name": NAME, "first_name": "Alex", "email": "alex@example.com"})


@pytest.fixture
def profile(tmp_path, monkeypatch):
    root = tmp_path / "p"
    root.mkdir()
    (root / "profile.yaml").write_text(
        f'full_name: "{NAME}"\nfirst_name: "Alex"\nemail: "alex@example.com"\n',
        encoding="utf-8")
    prof = profiles.ActiveProfile(profile_id="p", root=root)
    prof.ensure_dirs()
    monkeypatch.setattr(profiles, "active", lambda: prof)
    _unpin_config(monkeypatch)
    monkeypatch.delenv("JOB_APPLIER_DATASTORE", raising=False)
    datastore.reset_backend()
    monkeypatch.setattr(tailor, "_export_pdf", lambda d, p: (False, "skipped in tests"))
    yield prof
    datastore.reset_backend()


def _history(prof, rows):
    prof.history_json.write_text(json.dumps(rows), encoding="utf-8")


def _letter(company="Stripe", dash=False, paren=False):
    para = ("I built the payments reconciliation workflow that our finance team "
            "now runs every morning, and I learned how much a clear process "
            "matters when money moves between systems. ")
    body = [
        "I recently came across the posting for the Product Manager role and "
        "it matches the work I have done for the last five years. " + para * 2,
        para * 3,
        para * 3 + ("It was hard work — and worth it. " if dash else "")
        + ("We shipped it (on time) in March. " if paren else ""),
        "I excel at turning messy operations into simple products, and I would "
        "be a Swiss Army Knife for the team. " + para,
    ]
    return (f"To the {company} Hiring Team,\n\n" + "\n\n".join(body)
            + f"\n\nSincerely,\n{NAME}")


# --------------------------------------------------------------------------- #
# history helpers
# --------------------------------------------------------------------------- #
NOISE = ["Start typing...", "Security code", "security input 1", "security input 7",
         "Search schools...", "Pick date...",
         "cards[1d922656 131a 4221 927f e6c92e33080f][field0]"]


def test_noise_labels_detected():
    for label in NOISE:
        assert data.is_noise_label(label), label
    for label in ("Country*", "Why Stripe?", "Security clearance level",
                  "What is your security experience?", "LinkedIn Profile"):
        assert not data.is_noise_label(label), label


def test_exact_match_ignores_decoration_and_skips_noise_and_essays(profile):
    _history(profile, [
        {"question": "Country", "answer": "United States", "scope": "evergreen",
         "alternates": ["USA"]},
        {"question": "Security code", "answer": "4", "scope": "evergreen"},
        {"question": "Why Stripe?", "answer": "x" * 400, "scope": "company"},
    ])
    got = data.find_exact_answer("Country*")
    assert [r["answer"] for r in got] == ["United States"]
    assert got[0]["alternates"] == ["USA"]
    assert data.find_exact_answer("Security code") == []
    assert data.find_exact_answer("Why Stripe?") == []   # essays excluded


def test_exact_match_never_returns_a_near_miss(profile):
    _history(profile, [{
        "question": "Are you legally allowed to work in your permanent country "
                    "of residence without visa sponsorship now or in the future?*",
        "answer": "Yes", "scope": "evergreen"}])
    assert data.find_exact_answer(
        "Will you now or in the future require visa sponsorship?") == []


def test_save_answer_refuses_noise_and_search_history_hides_it(profile):
    _history(profile, [{"question": "security input 3", "answer": "8"}])
    assert data.save_answer("Start typing...", "Los Angeles")["status"] == "error"
    assert all(r["question"] != "security input 3"
               for r in data.search_history("security input 3"))


# --------------------------------------------------------------------------- #
# versions, conflicts, status
# --------------------------------------------------------------------------- #
def test_create_strips_letterhead_and_summaries_carry_no_text(profile):
    text = f"{NAME}\nalex@example.com\n\n" + _letter()
    d = drafts.create("cover_letter", "Stripe", "Product Manager", "https://x/1",
                      content={"text": text})["draft"]
    assert drafts.current_content(d)["text"].startswith("To the Stripe Hiring Team,")
    s = drafts.list_drafts(company="Stripe", job_title="Product Manager",
                           url="https://x/1")
    assert len(s) == 1 and "text" not in json.dumps(s[0]["stats"])
    assert s[0]["job"]["slug"] == tailor.job_slug("Stripe", "Product Manager", "https://x/1")


def test_save_requires_current_base_version(profile):
    d = drafts.create("note", content={"markdown": "a"})["draft"]
    d = drafts.save(d["id"], 1, {"markdown": "b"})
    assert d["current_version"] == 2
    with pytest.raises(drafts.DraftConflict) as e:
        drafts.save(d["id"], 1, {"markdown": "c"})
    assert e.value.draft["current_version"] == 2
    assert drafts.current_content(drafts.get(d["id"]))["markdown"] == "b"


def test_blank_becomes_draft_on_first_non_empty_save(profile):
    d = drafts.create("cover_letter", "Stripe", "PM", status="blank",
                      origin="blank")["draft"]
    assert d["status"] == "blank"
    d = drafts.save(d["id"], 1, {"text": ""})
    assert d["status"] == "blank"
    d = drafts.save(d["id"], 2, {"text": "To the Stripe Hiring Team,\n\nHi"})
    assert d["status"] == "draft"


def test_agent_revision_after_user_edit_is_proposed_not_applied(profile):
    d = drafts.create("note", content={"markdown": "one\n\ntwo"})["draft"]
    drafts.save(d["id"], 1, {"markdown": "one\n\nTWO (mine)"})
    got = drafts.propose_revision(d["id"], 1, {"markdown": "ONE\n\ntwo"}, "tighten")
    assert got["mode"] == "proposed"
    cur = drafts.get(d["id"])
    assert drafts.current_content(cur)["markdown"] == "one\n\nTWO (mine)"
    merged = drafts.apply_proposed(d["id"], include=["¶1"])
    assert drafts.current_content(merged)["markdown"] == "ONE\n\nTWO (mine)"
    assert merged["proposed"] is None and merged["versions"][-1]["author"] == "agent"


def test_agent_revision_without_user_edit_appends(profile):
    d = drafts.create("note", content={"markdown": "one"})["draft"]
    got = drafts.propose_revision(d["id"], 1, {"markdown": "uno"}, "")
    assert got["mode"] == "appended" and got["draft"]["current_version"] == 2


def test_restore_creates_a_new_version(profile):
    d = drafts.create("note", content={"markdown": "v1"})["draft"]
    drafts.save(d["id"], 1, {"markdown": "v2"})
    d = drafts.restore(d["id"], 1)
    assert d["current_version"] == 3 and len(d["versions"]) == 3
    assert drafts.current_content(d)["markdown"] == "v1"


def test_answers_merge_by_key(profile):
    content = {"essays": [{"label": "Why Stripe?*", "text": "mine"},
                          {"label": "Hardest problem?", "text": "old"}],
               "short": [{"label": "Country*", "value": "United States",
                          "source": "exact"}]}
    d = drafts.create("answers", "Stripe", "PM", content=content)["draft"]
    keys = [e["key"] for e in drafts.current_content(d)["essays"]]
    assert keys == ["why stripe", "hardest problem"]
    drafts.save(d["id"], 1, content)
    prop = json.loads(json.dumps(drafts.current_content(drafts.get(d["id"]))))
    prop["essays"][0]["text"] = "agent why"
    prop["essays"][1]["text"] = "agent hardest"
    drafts.propose_revision(d["id"], 1, prop)
    d = drafts.apply_proposed(d["id"], include_keys=["hardest problem"])
    texts = [e["text"] for e in drafts.current_content(d)["essays"]]
    assert texts == ["mine", "agent hardest"]


def test_rerun_supersedes_but_versions_do_not(profile):
    a = drafts.create("cover_letter", "Stripe", "PM", content={"text": "x"})["draft"]
    drafts.save(a["id"], 1, {"text": "y"})
    assert drafts.get(a["id"])["status"] == "draft"
    b = drafts.create("cover_letter", "Stripe", "PM", content={"text": "z"})
    assert b["superseded"] == [a["id"]]
    assert drafts.get(a["id"])["status"] == "superseded"
    with pytest.raises(drafts.DraftStateError):
        drafts.save(a["id"], 2, {"text": "w"})
    other = drafts.create("answers", "Stripe", "PM")
    assert other["superseded"] == []


# --------------------------------------------------------------------------- #
# approval
# --------------------------------------------------------------------------- #
def test_hard_lint_blocks_approval_unless_overridden(profile):
    d = drafts.create("cover_letter", "Stripe", "PM", "https://x/1",
                      content={"text": _letter(dash=True)})["draft"]
    with pytest.raises(drafts.ApprovalBlocked) as e:
        drafts.approve(d["id"])
    assert e.value.missing_overrides == ["CL-H05"]
    assert drafts.get(d["id"])["status"] == "draft"
    got = drafts.approve(d["id"], override_rules=["CL-H05"])
    assert got["draft"]["status"] == "approved"
    assert got["draft"]["approval"]["override_rules"] == ["CL-H05"]
    assert got["draft"]["approval"]["actor"] == "user"


def test_approval_materialises_the_edited_letter(profile):
    d = drafts.create("cover_letter", "Stripe", "PM", "https://x/1",
                      content={"text": _letter()})["draft"]
    edited = _letter().replace("finance team", "treasury team")
    drafts.save(d["id"], 1, {"text": edited})
    got = drafts.approve(d["id"])
    txt = profile.resumes_dir / tailor.job_slug("Stripe", "PM", "https://x/1") \
        / "cover_letter.txt"
    assert txt.read_text(encoding="utf-8").strip() == edited
    assert got["materialised"]["cover_letter"]["txt_path"] == str(txt)


def test_unapprove_until_consumed(profile):
    d = drafts.create("cover_letter", "Stripe", "PM", content={"text": _letter()})["draft"]
    drafts.approve(d["id"])
    d = drafts.unapprove(d["id"])
    assert d["status"] == "draft" and d["approval"] is None
    drafts.approve(d["id"])
    drafts.mark_consumed(d["id"])
    with pytest.raises(drafts.DraftStateError):
        drafts.unapprove(d["id"])


def test_answers_block_while_incomplete(profile):
    d = drafts.create("answers", "Stripe", "PM", content={
        "essays": [{"label": "Why Stripe?", "text": ""}],
        "short": [{"label": "Visa sponsorship?", "value": "", "source": "need"}],
    })["draft"]
    with pytest.raises(drafts.ApprovalBlocked) as e:
        drafts.approve(d["id"], override_rules=["TX-H01"])
    assert len(e.value.lint["blocking"]) == 2


def test_answers_approval_writes_prep_sheet_and_history(profile):
    url = "https://x/2"
    d = drafts.create("answers", "Stripe", "PM", url, content={
        "essays": [{"label": "Why Stripe?*", "text": "Because of the network."}],
        "short": [{"label": "Country*", "value": "United States", "source": "exact"},
                  {"label": "Preferred pronouns", "value": "he/him", "source": "typed"}],
    })["draft"]
    got = drafts.approve(d["id"])
    sheet = json.loads(Path(got["materialised"]["prep_sheet"]).read_text(encoding="utf-8"))
    assert sheet["answers"]["why stripe"]["answer"] == "Because of the network."
    assert sheet["answers"]["why stripe"]["confidence"] == "fill"
    assert sheet["answers"]["country"]["answer"] == "United States"
    hist = {e["question"]: e for e in json.loads(profile.history_json.read_text("utf-8"))}
    assert hist["Why Stripe?*"]["scope"] == "company"
    assert hist["Why Stripe?*"]["company"] == "Stripe"
    assert hist["Preferred pronouns"]["scope"] == "evergreen"
    assert "Country*" not in hist   # an exact reuse is not re-saved


def test_autonomous_create_approves_with_actor(profile):
    got = drafts.create("cover_letter", "Stripe", "PM", content={"text": _letter()},
                        status="approved")
    assert got["draft"]["status"] == "approved"
    assert got["draft"]["approval"]["actor"] == "autonomous"
    assert got["draft"]["autonomous"] is True


def test_autonomous_create_blocked_by_lint_stays_draft(profile):
    got = drafts.create("cover_letter", "Stripe", "PM",
                        content={"text": _letter(dash=True)}, status="approved")
    assert got["draft"]["status"] == "draft" and got.get("approval_blocked")


def test_placeholder_profile_fails_loudly_on_approval(tmp_path, monkeypatch):
    root = tmp_path / "_scratch"
    root.mkdir()
    prof = profiles.ActiveProfile(profile_id="_scratch", root=root, placeholder=True)
    prof.ensure_dirs()
    monkeypatch.setattr(profiles, "active", lambda: prof)
    _unpin_config(monkeypatch)
    d = drafts.create("cover_letter", "Stripe", "PM", content={"text": _letter()})["draft"]
    with pytest.raises(drafts.MaterialiseError):
        drafts.approve(d["id"], override_rules=["CL-H04"])
    assert drafts.get(d["id"])["status"] == "draft"


def test_unknown_draft_id_is_not_found(profile):
    with pytest.raises(drafts.DraftNotFound):
        drafts.get("../../etc/passwd")
    with pytest.raises(drafts.DraftNotFound):
        drafts.get("d_20260101_ffff")


def test_autosave_coalesces_into_own_recent_version_only(profile):
    d = drafts.create("note", content={"markdown": "a"})["draft"]
    d = drafts.save(d["id"], 1, {"markdown": "b"}, coalesce=True)
    assert d["current_version"] == 2
    d = drafts.save(d["id"], 2, {"markdown": "bc"}, coalesce=True)
    assert d["current_version"] == 2 and len(d["versions"]) == 2
    assert drafts.current_content(d)["markdown"] == "bc"
    drafts.propose_revision(d["id"], 2, {"markdown": "agent"})   # appended as v3
    with pytest.raises(drafts.DraftConflict):
        drafts.save(d["id"], 2, {"markdown": "late"}, coalesce=True)
    d = drafts.save(d["id"], 3, {"markdown": "mine again"}, coalesce=True)
    assert d["current_version"] == 4   # never folds into an agent version


def test_conflicting_user_edits_park_as_reviewable_proposal(profile):
    d = drafts.create("note", content={"markdown": "one\n\ntwo"})["draft"]
    drafts.propose_revision(d["id"], 1, {"markdown": "ONE\n\ntwo"})   # agent v2
    d = drafts.park_user_edits(d["id"], 1, {"markdown": "one\n\nTWO"})
    assert d["proposed"]["author"] == "user"
    d = drafts.apply_proposed(d["id"], include=["¶2"])
    assert drafts.current_content(d)["markdown"] == "ONE\n\nTWO"
    assert d["versions"][-1]["author"] == "user"


def test_conditional_match_blocks_until_confirmed(profile):
    d = drafts.create("answers", "Stripe", "PM", content={
        "short": [{"label": "Willing to relocate?", "value": "Yes",
                   "source": "confirm"}]})["draft"]
    with pytest.raises(drafts.ApprovalBlocked):
        drafts.approve(d["id"])
    c = drafts.current_content(d)
    c["short"][0]["source"] = "exact"
    drafts.save(d["id"], 1, c)
    assert drafts.approve(d["id"])["draft"]["status"] == "approved"
