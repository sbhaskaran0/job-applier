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


# --- _set_paragraph_text keeps formatting outside the changed span ---------- #
def _runs(para):
    return [(r.text, bool(r.bold)) for r in para.runs if r.text]


def test_append_keeps_mixed_format_label():
    d = docx.Document()
    para = d.add_paragraph()
    para.add_run("Skills:").bold = True
    para.add_run(" SQL, Python")
    tailor._set_paragraph_text(para, "Skills: SQL, Python, Claude Code")
    assert para.text == "Skills: SQL, Python, Claude Code"
    assert _runs(para) == [("Skills:", True), (" SQL, Python, Claude Code", False)]


def test_mid_edit_touches_only_the_changed_run():
    d = docx.Document()
    para = d.add_paragraph()
    para.add_run("Skills:").bold = True
    para.add_run(" SQL, Excel, Python")
    tailor._set_paragraph_text(para, "Skills: SQL, Tableau, Python")
    assert _runs(para) == [("Skills:", True), (" SQL, Tableau, Python", False)]


def test_full_rewrite_lands_in_first_run():
    d = docx.Document()
    para = d.add_paragraph()
    para.add_run("Alpha ")
    para.add_run("beta")
    tailor._set_paragraph_text(para, "Zed")
    assert para.text == "Zed" and _runs(para) == [("Zed", False)]


def test_empty_paragraph_takes_paragraph_mark_font():
    from docx.oxml import parse_xml
    d = docx.Document()
    para = d.add_paragraph()
    ppr = para._p.get_or_add_pPr()
    ppr.append(parse_xml(
        '<w:rPr xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:rFonts w:ascii="Garamond" w:hAnsi="Garamond"/><w:sz w:val="24"/></w:rPr>'))
    tailor._set_paragraph_text(para, "New bullet")
    run = para.runs[0]
    assert para.text == "New bullet"
    assert run.font.name == "Garamond" and run.font.size.pt == 12
