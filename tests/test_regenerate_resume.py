"""tailor.regenerate_base_resume: rebuilds the profile's base resume.docx +
resume.pdf from edit ops, installing nothing unless the PDF export succeeds,
backing up the old files, and never touching resume.txt. Throwaway profile."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

docx = pytest.importorskip("docx")

from src import profiles, tailor  # noqa: E402
from tests.test_drafts import _unpin_config  # noqa: E402


@pytest.fixture
def prof(tmp_path, monkeypatch):
    root = tmp_path / "p"
    root.mkdir()
    p = profiles.ActiveProfile(profile_id="p", root=root)
    p.ensure_dirs()
    monkeypatch.setattr(profiles, "active", lambda: p)
    _unpin_config(monkeypatch)
    d = docx.Document()
    d.add_paragraph("Alex Example")
    d.add_paragraph("Old summary line")
    d.add_paragraph("Bullet to remove")
    d.save(str(p.resume_docx))
    p.resume_pdf.write_bytes(b"%PDF old")
    p.resume_txt.write_text("Alex Example\nNew summary line\n", encoding="utf-8")
    return p


def _texts(path):
    return [para.text for para in docx.Document(str(path)).paragraphs]


def test_installs_with_backup_when_pdf_exports(prof, monkeypatch):
    def fake_export(docx_path, pdf_path):
        Path(pdf_path).write_bytes(b"%PDF new")
        return True, "ok"
    monkeypatch.setattr(tailor, "_export_pdf", fake_export)
    res = tailor.regenerate_base_resume([
        {"op": "replace", "index": 1, "text": "New summary line"},
        {"op": "delete", "index": 2}])
    assert res["installed"] and res["edits_applied"] == 2 and not res["edit_errors"]
    assert _texts(prof.resume_docx) == ["Alex Example", "New summary line"]
    assert prof.resume_pdf.read_bytes() == b"%PDF new"
    assert len(res["backup"]) == 2 and all(Path(b).exists() for b in res["backup"])
    assert prof.resume_txt.read_text(encoding="utf-8") == "Alex Example\nNew summary line\n"


def test_installs_nothing_when_pdf_export_fails(prof, monkeypatch):
    monkeypatch.setattr(tailor, "_export_pdf", lambda d, p: (False, "no Word"))
    res = tailor.regenerate_base_resume([{"op": "replace", "index": 1, "text": "X"}])
    assert res["installed"] is False and "no Word" in res["note"]
    assert _texts(prof.resume_docx)[1] == "Old summary line"
    assert prof.resume_pdf.read_bytes() == b"%PDF old"
