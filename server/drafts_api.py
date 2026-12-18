"""REST endpoints for the document workspace: drafts, lint, answer history,
past cover letters, context documents and the resume master copy.

Thin wrappers: every rule lives in src/drafts.py, src/data.py and
src/tailor.py so the MCP tools and the UI share one implementation. Error
shapes the editor relies on:
    409 {"detail": {"message", "draft"}}        save conflict (drafts)
    409 {"detail": {"message", "mtime"}}        file changed underneath (docs)
    422 {"detail": {"message", "lint", "missing_overrides"}}  approval blocked
"""

import re
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from src import config, data as appdata, drafts, profiles, tailor

router = APIRouter(prefix="/api")


def _raise(e: drafts.DraftError):
    if isinstance(e, drafts.DraftNotFound):
        raise HTTPException(404, str(e))
    if isinstance(e, drafts.DraftConflict):
        raise HTTPException(409, {"message": str(e), "draft": e.draft})
    if isinstance(e, drafts.ApprovalBlocked):
        raise HTTPException(422, {"message": str(e), "lint": e.lint,
                                  "missing_overrides": e.missing_overrides})
    raise HTTPException(400, str(e))


# --------------------------------------------------------------------------- #
# drafts
# --------------------------------------------------------------------------- #
@router.get("/drafts")
def drafts_list(job_slug: str = "", status: str = "", kind: str = "",
                company: str = "", job_title: str = "", url: str = ""):
    return {"drafts": drafts.list_drafts(job_slug=job_slug, status=status,
                                         kind=kind, company=company,
                                         job_title=job_title, url=url)}


@router.get("/drafts/{draft_id}")
def draft_get(draft_id: str):
    try:
        return drafts.get(draft_id)
    except drafts.DraftError as e:
        _raise(e)


class DraftCreate(BaseModel):
    kind: str
    company: str = ""
    job_title: str = ""
    url: str = ""


@router.post("/drafts")
def draft_create(body: DraftCreate):
    """A blank draft from the UI (Craft -> Cover letter / Note)."""
    try:
        return drafts.create(body.kind, company=body.company,
                             job_title=body.job_title, url=body.url,
                             status="blank", origin="blank")["draft"]
    except drafts.DraftError as e:
        _raise(e)


class DraftSave(BaseModel):
    base_version: int
    content: dict
    note: str = ""
    coalesce: bool = False      # editor autosave: fold into a recent own version


@router.put("/drafts/{draft_id}")
def draft_save(draft_id: str, body: DraftSave):
    try:
        return drafts.save(draft_id, body.base_version, body.content, body.note,
                           coalesce=body.coalesce)
    except drafts.DraftError as e:
        _raise(e)


class DraftPark(BaseModel):
    based_on: int
    content: dict
    note: str = ""


@router.post("/drafts/{draft_id}/proposed")
def draft_park_user_edits(draft_id: str, body: DraftPark):
    """Save conflict -> "Compare and merge": park the user's edits as the
    pending revision so they can be merged paragraph by paragraph."""
    try:
        return drafts.park_user_edits(draft_id, body.based_on, body.content, body.note)
    except drafts.DraftError as e:
        _raise(e)


@router.get("/drafts/{draft_id}/pdf")
def draft_pdf(draft_id: str):
    """The tailored resume PDF a resume_tailoring draft points at. Served only
    from inside the active profile's resumes/ dir."""
    try:
        d = drafts.get(draft_id)
    except drafts.DraftError as e:
        _raise(e)
    raw = (drafts.current_content(d).get("pdf_path") or "").strip()
    if not raw:
        raise HTTPException(404, "this draft has no PDF")
    pdf = Path(raw).resolve()
    root = config.RESUMES_DIR.resolve()
    if root not in pdf.parents or pdf.suffix.lower() != ".pdf" or not pdf.is_file():
        raise HTTPException(404, "PDF not found")
    return FileResponse(pdf, media_type="application/pdf")


class DraftApprove(BaseModel):
    override_rules: list[str] = []
    base_version: int | None = None


@router.post("/drafts/{draft_id}/approve")
def draft_approve(draft_id: str, body: DraftApprove):
    try:
        return drafts.approve(draft_id, override_rules=body.override_rules,
                              base_version=body.base_version)
    except drafts.DraftError as e:
        _raise(e)


@router.post("/drafts/{draft_id}/unapprove")
def draft_unapprove(draft_id: str):
    try:
        return drafts.unapprove(draft_id)
    except drafts.DraftError as e:
        _raise(e)


class DraftRestore(BaseModel):
    version: int
    base_version: int | None = None


@router.post("/drafts/{draft_id}/restore")
def draft_restore(draft_id: str, body: DraftRestore):
    try:
        return drafts.restore(draft_id, body.version, body.base_version)
    except drafts.DraftError as e:
        _raise(e)


class ProposedApply(BaseModel):
    include: list[str] = []
    include_keys: list[str] = []
    base_version: int | None = None


@router.post("/drafts/{draft_id}/proposed/apply")
def draft_apply_proposed(draft_id: str, body: ProposedApply):
    try:
        return drafts.apply_proposed(draft_id, include=body.include,
                                     include_keys=body.include_keys,
                                     base_version=body.base_version)
    except drafts.DraftError as e:
        _raise(e)


@router.post("/drafts/{draft_id}/proposed/discard")
def draft_discard_proposed(draft_id: str):
    try:
        return drafts.discard_proposed(draft_id)
    except drafts.DraftError as e:
        _raise(e)


# --------------------------------------------------------------------------- #
# lint (the editor calls this, debounced, instead of reimplementing rules)
# --------------------------------------------------------------------------- #
class LintBody(BaseModel):
    text: str
    kind: str = "answer"        # answer | cover_letter
    company: str = ""


@router.post("/lint")
def lint(body: LintBody):
    if body.kind == "cover_letter":
        return tailor.lint_cover_letter(body.text, posting_company=body.company)
    return tailor.lint_text(body.text, kind="answer")


# --------------------------------------------------------------------------- #
# answer history (read only)
# --------------------------------------------------------------------------- #
@router.get("/history")
def history():
    rows, hidden = [], 0
    for i, e in enumerate(config.load_history()):
        if not isinstance(e, dict) or appdata.is_noise_entry(e):
            hidden += 1
            continue
        answer = e.get("answer", "") or ""
        rows.append({"id": i, "question": e.get("question", ""), "answer": answer,
                     "key": appdata.label_key(e.get("question", "")),
                     "scope": e.get("scope") or "conditional",
                     "company": e.get("company", "") or "",
                     "date": e.get("date", "") or "",
                     "alternates": list(e.get("alternates") or []),
                     "is_essay": len(answer) > appdata.SHORT_ANSWER_CHARS})
    return {"rows": rows, "hidden_noise": hidden,
            "short_answer_chars": appdata.SHORT_ANSWER_CHARS}


@router.get("/history/exact")
def history_exact(question: str):
    return {"question": question, "key": appdata.label_key(question),
            "matches": appdata.find_exact_answer(question)}


# --------------------------------------------------------------------------- #
# past cover letters (sidebar source)
# --------------------------------------------------------------------------- #
def _slug_jobs() -> dict:
    """slug -> (company, job_title) from drafts and the application log, so a
    sent letter (stored only under resumes/<slug>/) can show its company."""
    out = {}
    for a in config.load_applications():
        if isinstance(a, dict):
            slug = tailor.job_slug(a.get("company", ""), a.get("job_title", ""),
                                   a.get("url", ""))
            out[slug] = (a.get("company", ""), a.get("job_title", ""))
    for s in drafts.list_drafts():
        job = s.get("job") or {}
        if job.get("slug"):
            out[job["slug"]] = (job.get("company", ""), job.get("job_title", ""))
    return out


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts).isoformat(timespec="seconds")


@router.get("/cover-letters")
def cover_letters():
    letters = []
    jobs = _slug_jobs()
    resumes = config.RESUMES_DIR
    if resumes.exists():
        for txt in resumes.glob("*/cover_letter.txt"):
            try:
                text = tailor.strip_letterhead(txt.read_text(encoding="utf-8"))
            except OSError:
                continue
            slug = txt.parent.name
            company, title = jobs.get(slug, ("", ""))
            letters.append({"id": f"sent:{slug}", "kind": "sent", "name": slug,
                            "company": company, "job_title": title,
                            "date": _iso(txt.stat().st_mtime), "text": text,
                            "word_count": len(text.split())})
    for item in tailor.cover_letter_examples()["cover_letters"]:
        path = config.CONTEXT_DIR / item["name"]
        text = tailor.strip_letterhead(item["text"])
        letters.append({"id": f"voice:{item['name']}", "kind": "voice",
                        "name": item["name"], "company": "", "job_title": "",
                        "date": _iso(path.stat().st_mtime) if path.exists() else "",
                        "text": text, "word_count": len(text.split())})
    return {"letters": letters}


# --------------------------------------------------------------------------- #
# documents (context/ files + resume.txt)
# --------------------------------------------------------------------------- #
_GROUPS = {".md": "About you", ".txt": "Past answers",
           ".pdf": "Examples and samples"}
_EDITABLE = {".md", ".txt"}


def _doc_path(name: str) -> Path:
    clean = Path(name).name
    target = config.CONTEXT_DIR / clean
    if clean != name or target.suffix.lower() not in _GROUPS:
        raise HTTPException(404, "no such document")
    return target


def _doc_row(p: Path) -> dict:
    st = p.stat()
    ext = p.suffix.lower()
    return {"name": p.name, "group": _GROUPS[ext], "ext": ext.lstrip("."),
            "size": st.st_size, "mtime": st.st_mtime, "editable": ext in _EDITABLE}


@router.get("/documents")
def documents():
    files = []
    if config.CONTEXT_DIR.exists():
        files = [_doc_row(p) for p in sorted(config.CONTEXT_DIR.iterdir())
                 if p.is_file() and p.suffix.lower() in _GROUPS]
    resume = profiles.active().resume_txt
    return {"groups": ["About you", "Past answers", "Examples and samples"],
            "files": files,
            "resume": {"name": "resume.txt", "exists": resume.exists(),
                       "mtime": resume.stat().st_mtime if resume.exists() else None,
                       **_resume_status()}}


@router.get("/documents/{name}")
def document_get(name: str):
    p = _doc_path(name)
    if not p.is_file():
        raise HTTPException(404, "no such document")
    if p.suffix.lower() == ".pdf":
        return FileResponse(p, media_type="application/pdf")
    return {**_doc_row(p), "content": p.read_text(encoding="utf-8", errors="replace")}


class DocSave(BaseModel):
    content: str
    base_mtime: float | None = None


def _mtime_changed(p: Path, base: float | None) -> bool:
    return p.exists() and (base is None or abs(p.stat().st_mtime - base) > 1e-3)


@router.put("/documents/{name}")
def document_put(name: str, body: DocSave):
    p = _doc_path(name)
    if p.suffix.lower() not in _EDITABLE:
        raise HTTPException(400, "only .md and .txt documents are editable")
    if not p.is_file():
        raise HTTPException(404, "no such document")
    if _mtime_changed(p, body.base_mtime):
        raise HTTPException(409, {"message": f"{name} changed since you opened it",
                                  "mtime": p.stat().st_mtime,
                                  "content": p.read_text(encoding="utf-8",
                                                         errors="replace")})
    p.write_text(body.content, encoding="utf-8")
    return _doc_row(p)


class DocCreate(BaseModel):
    name: str = "untitled.md"
    folder: str = "About you"


@router.post("/documents")
def document_create(body: DocCreate):
    """A blank .md in context/ (immediately searchable: search_context scans
    live). Name hygiene matches context_paste; a taken name gets -2, -3..."""
    stem = re.sub(r"[^A-Za-z0-9]+", "-", Path(body.name.strip()).stem).strip("-")[:60]
    stem = stem or "untitled"
    if Path(body.name).suffix.lower() not in ("", ".md"):
        raise HTTPException(400, "new documents are Markdown (.md)")
    if body.folder and body.folder not in ("About you", "context"):
        raise HTTPException(400, "new documents go in About you")
    config.CONTEXT_DIR.mkdir(parents=True, exist_ok=True)
    dest = config.CONTEXT_DIR / f"{stem}.md"
    n = 2
    while dest.exists():
        dest = config.CONTEXT_DIR / f"{stem}-{n}.md"
        n += 1
    dest.write_text("", encoding="utf-8")
    return {**_doc_row(dest), "content": ""}


# --------------------------------------------------------------------------- #
# resume master copy (resume.txt is the source of truth; the PDF is derived)
# --------------------------------------------------------------------------- #
def _resume_status() -> dict:
    prof = profiles.active()
    txt, pdf = prof.resume_txt, prof.resume_pdf
    t = txt.stat().st_mtime if txt.exists() else None
    p = pdf.stat().st_mtime if pdf.exists() else None
    return {"txt_mtime": t, "pdf_mtime": p,
            "pdf_stale": bool(t and (p is None or t > p)),
            "has_docx": prof.resume_docx.exists()}


@router.get("/resume/status")
def resume_status():
    return _resume_status()


@router.get("/resume/text")
def resume_text():
    txt = profiles.active().resume_txt
    if not txt.exists():
        return {"content": "", "mtime": None, "exists": False, **_resume_status()}
    return {"content": txt.read_text(encoding="utf-8", errors="replace"),
            "mtime": txt.stat().st_mtime, "exists": True, **_resume_status()}


@router.get("/resume/pdf")
def resume_pdf():
    pdf = profiles.active().resume_pdf
    if not pdf.exists():
        raise HTTPException(404, "no resume.pdf")
    return FileResponse(pdf, media_type="application/pdf")


@router.put("/resume/text")
def resume_text_put(body: DocSave):
    txt = profiles.active().resume_txt
    if _mtime_changed(txt, body.base_mtime):
        raise HTTPException(409, {"message": "resume.txt changed since you opened it",
                                  "mtime": txt.stat().st_mtime,
                                  "content": txt.read_text(encoding="utf-8",
                                                           errors="replace")})
    txt.write_text(body.content, encoding="utf-8")
    return {"mtime": txt.stat().st_mtime, **_resume_status()}
