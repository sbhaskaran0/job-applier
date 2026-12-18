"""REST layer for the document workspace (server/drafts_api.py): error shapes
the editor relies on (409 conflict, 422 blocked approval), history noise
filtering, documents and the resume master copy. Runs against a throwaway
profile; never a real one."""

import json
import os
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from server import drafts_api  # noqa: E402
from src import config, datastore, profiles, tailor  # noqa: E402

from tests.test_drafts import NAME, _letter, _unpin_config  # noqa: E402


@pytest.fixture
def client(tmp_path, monkeypatch):
    root = tmp_path / "p"
    root.mkdir()
    (root / "profile.yaml").write_text(f'full_name: "{NAME}"\n', encoding="utf-8")
    prof = profiles.ActiveProfile(profile_id="p", root=root)
    prof.ensure_dirs()
    monkeypatch.setattr(profiles, "active", lambda: prof)
    _unpin_config(monkeypatch)
    monkeypatch.delenv("JOB_APPLIER_DATASTORE", raising=False)
    datastore.reset_backend()
    monkeypatch.setattr(tailor, "_export_pdf", lambda d, p: (False, "skipped"))
    app = FastAPI()
    app.include_router(drafts_api.router)
    c = TestClient(app)
    c.prof = prof
    yield c
    datastore.reset_backend()


def test_blank_create_save_conflict_returns_current_draft(client):
    d = client.post("/api/drafts", json={"kind": "cover_letter",
                                         "company": "Stripe", "job_title": "PM"}).json()
    assert d["status"] == "blank" and d["origin"] == "blank"
    r = client.put(f"/api/drafts/{d['id']}", json={"base_version": 1,
                                                    "content": {"text": "To the Stripe Hiring Team,\n\nHi"}})
    assert r.status_code == 200 and r.json()["status"] == "draft"
    r = client.put(f"/api/drafts/{d['id']}", json={"base_version": 1, "content": {"text": "x"}})
    assert r.status_code == 409
    assert r.json()["detail"]["draft"]["current_version"] == 2


def test_blocked_approval_is_422_with_lint_then_override(client):
    from src import drafts
    d = drafts.create("cover_letter", "Stripe", "PM", content={"text": _letter(dash=True)})["draft"]
    r = client.post(f"/api/drafts/{d['id']}/approve", json={"override_rules": []})
    assert r.status_code == 422
    body = r.json()["detail"]
    assert body["missing_overrides"] == ["CL-H05"]
    assert any(f["id"] == "CL-H05" for f in body["lint"]["findings"])
    r = client.post(f"/api/drafts/{d['id']}/approve", json={"override_rules": ["CL-H05"]})
    assert r.status_code == 200 and r.json()["draft"]["approval"]["override_rules"] == ["CL-H05"]
    listed = client.get("/api/drafts", params={"status": "approved"}).json()["drafts"]
    assert [s["id"] for s in listed] == [d["id"]]


def test_lint_endpoint_both_kinds(client):
    r = client.post("/api/lint", json={"text": _letter(), "kind": "cover_letter",
                                       "company": "Stripe"}).json()
    assert r["ok"] and "findings" in r
    r = client.post("/api/lint", json={"text": "a — b", "kind": "answer"}).json()
    assert not r["ok"] and r["findings"][0]["id"] == "TX-H01"


def test_history_hides_noise_and_flags_essays(client):
    client.prof.history_json.write_text(json.dumps([
        {"question": "Security code", "answer": "4"},
        {"question": "Start typing...", "answer": "LA"},
        {"question": "Country*", "answer": "United States", "scope": "evergreen"},
        {"question": "Why us?", "answer": "y" * 300, "scope": "company", "company": "Stripe"},
    ]), encoding="utf-8")
    rows = client.get("/api/history").json()["rows"]
    assert [r["question"] for r in rows] == ["Country*", "Why us?"]
    assert [r["is_essay"] for r in rows] == [False, True]
    ex = client.get("/api/history/exact", params={"question": "Country"}).json()
    assert [m["answer"] for m in ex["matches"]] == ["United States"]


def test_documents_crud_and_mtime_guard(client):
    created = client.post("/api/documents", json={"name": "My notes.md"}).json()
    assert created["name"] == "My-notes.md" and created["group"] == "About you"
    again = client.post("/api/documents", json={"name": "My notes.md"}).json()
    assert again["name"] == "My-notes-2.md"
    got = client.get("/api/documents/My-notes.md").json()
    r = client.put("/api/documents/My-notes.md",
                   json={"content": "# hi", "base_mtime": got["mtime"]})
    assert r.status_code == 200
    r = client.put("/api/documents/My-notes.md",
                   json={"content": "# stale", "base_mtime": got["mtime"] - 100})
    assert r.status_code == 409 and r.json()["detail"]["content"] == "# hi"
    assert client.get("/api/documents/../profile.yaml").status_code == 404
    names = [f["name"] for f in client.get("/api/documents").json()["files"]]
    assert "My-notes.md" in names


def test_resume_text_master_copy_and_staleness(client):
    prof = client.prof
    prof.resume_pdf.write_bytes(b"%PDF-1.4 fake")
    old = time.time() - 100
    os.utime(prof.resume_pdf, (old, old))
    r = client.put("/api/resume/text", json={"content": "Alex Example\nPM", "base_mtime": None})
    assert r.status_code == 200 and r.json()["pdf_stale"] is True
    # an existing resume.txt is never overwritten from the PDF any more
    assert config.sync_resume_text_from_pdf() is False
    assert prof.resume_txt.read_text(encoding="utf-8") == "Alex Example\nPM"
    r = client.put("/api/resume/text", json={"content": "x", "base_mtime": 1.0})
    assert r.status_code == 409


def test_cover_letters_lists_sent_letters(client):
    from src import drafts
    d = drafts.create("cover_letter", "Stripe", "PM", "https://x/1",
                      content={"text": _letter()})["draft"]
    drafts.approve(d["id"])
    letters = client.get("/api/cover-letters").json()["letters"]
    sent = [l for l in letters if l["kind"] == "sent"]
    assert sent and sent[0]["company"] == "Stripe"
    assert sent[0]["text"].startswith("To the Stripe Hiring Team,")
