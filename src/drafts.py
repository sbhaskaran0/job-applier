"""Drafts: versioned, reviewable documents the agent and the user co-edit.

A draft is one cover letter, one page of application answers, a note, or a
resume-tailoring change list, stored as ONE JSON file per draft under the
active profile's `data/drafts/<draft_id>.json`. The web UI edits drafts over
REST (server/data_api.py); the agent creates and revises them over MCP
(src/mcp_server.py). Both are thin wrappers over this module, which owns every
rule:

1. Writes carry `base_version`. A save whose base is not the current version
   raises DraftConflict carrying the current draft: never last-write-wins.
2. Agent writes never overwrite a user edit. `propose_revision` parks the
   agent's content in `proposed` when the user has edited since the agent's
   base version; otherwise it appends a new agent version.
3. Status: blank -> draft on the first non-empty save; draft -> approved only
   via approve(); approved -> draft via unapprove() until the agent has
   consumed the approval; any -> superseded only when a NEWER draft of the same
   kind for the same job is created (a re-run). Version changes never
   supersede.
4. approve() lints server-side; HARD failures block unless `override_rules`
   lists every failing rule id. Answers also block while an essay is empty or
   a short field still needs the user (not overridable).
5. Approval materialises: a cover letter is saved to resumes/<slug>/ via
   tailor.save_cover_letter; answers are written into the job's prep sheet
   (confidence "fill") and saved to answer history.

The MCP server and the web server are separate processes, so every
read-modify-write takes a per-draft lock file and lands with an atomic
temp-file + os.replace.
"""

import json
import os
import re
import secrets
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import config, data, profiles, tailor

KINDS = ("cover_letter", "answers", "note", "resume_tailoring")
STATUSES = ("blank", "draft", "approved", "superseded")
ORIGINS = ("agent", "blank", "template")
ESSAY_SOURCES = ("not_started", "crafted", "history", "agent_edit", "user")
SHORT_SOURCES = ("exact", "confirm", "typed", "need")

_ID_RE = re.compile(r"^d_\d{8}_[0-9a-f]{4,12}$")
_BLOCK_SPLIT_RE = re.compile(r"\n\s*\n")


class DraftError(Exception):
    """Base error; `str(e)` is a user-presentable message."""


class DraftNotFound(DraftError):
    pass


class DraftStateError(DraftError):
    """The draft's status does not allow this operation."""


class DraftConflict(DraftError):
    """A write was based on a version that is no longer current."""

    def __init__(self, message: str, draft: dict):
        super().__init__(message)
        self.draft = draft


class ApprovalBlocked(DraftError):
    """Lint (or an incomplete answer page) blocks approval."""

    def __init__(self, message: str, lint: dict, missing_overrides=()):
        super().__init__(message)
        self.lint = lint
        self.missing_overrides = list(missing_overrides)


class MaterialiseError(DraftError):
    """Approval could not write its artifacts; the draft stays unapproved."""


# --------------------------------------------------------------------------- #
# storage
# --------------------------------------------------------------------------- #
def drafts_dir() -> Path:
    d = profiles.active().drafts_dir
    d.mkdir(parents=True, exist_ok=True)
    return d


def _path(draft_id: str) -> Path:
    if not _ID_RE.match(draft_id or ""):
        raise DraftNotFound(f"no draft {draft_id!r}")
    return drafts_dir() / f"{draft_id}.json"


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


@contextmanager
def _lock(draft_id: str, timeout: float = 10.0):
    """Cross-process exclusive lock: an O_EXCL lock file next to the draft.
    A lock older than 30s is treated as stale (a crashed writer)."""
    lock = drafts_dir() / f"{draft_id}.lock"
    deadline = time.monotonic() + timeout
    while True:
        try:
            fd = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.close(fd)
            break
        except FileExistsError:
            try:
                if time.time() - lock.stat().st_mtime > 30:
                    lock.unlink(missing_ok=True)
                    continue
            except OSError:
                pass
            if time.monotonic() > deadline:
                raise DraftError(f"draft {draft_id} is locked by another writer")
            time.sleep(0.02)
    try:
        yield
    finally:
        try:
            lock.unlink(missing_ok=True)
        except OSError:
            pass


def _write(draft: dict) -> None:
    path = _path(draft["id"])
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(draft, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    for attempt in range(20):  # Windows: a concurrent reader can hold the file
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(0.05 * (attempt + 1))
    os.replace(tmp, path)


def _read(draft_id: str) -> dict:
    path = _path(draft_id)
    for attempt in range(5):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise DraftNotFound(f"no draft {draft_id!r}")
        except (PermissionError, json.JSONDecodeError):
            time.sleep(0.05 * (attempt + 1))
    raise DraftError(f"draft {draft_id} could not be read")


def _new_id() -> str:
    day = datetime.now().strftime("%Y%m%d")
    while True:
        did = f"d_{day}_{secrets.token_hex(2)}"
        if not _path(did).exists():
            return did


# --------------------------------------------------------------------------- #
# where a form takes a cover letter
# --------------------------------------------------------------------------- #
def _slots_path() -> Path:
    return profiles.active().data_dir / "cover-slots.json"


# Query parameters that carry a job's board id. `token` is the one in every
# Greenhouse link the feed hands out (embed/job_app?for=<board>&token=<id>).
_ID_PARAMS = ("token", "gh_jid", "ashby_jid")


def _job_ids(url: str) -> set[str]:
    """The pieces of a posting URL that name the job itself: its board id, in
    the path or a query parameter. The same job keeps these across
    /application pages."""
    u = urlsplit(url or "")
    query = parse_qs(u.query)
    text = "/".join([u.path, *(v for p in _ID_PARAMS for v in query.get(p, []))])
    return {t for t in data.url_tokens(text)
            if len(t) >= 5 and any(c.isdigit() for c in t)}


def _load_slots() -> dict:
    try:
        seen = json.loads(_slots_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return seen if isinstance(seen, dict) else {}


def note_cover_slot(urls: list[str], where: str) -> None:
    """Remember what a form offered. A slot once seen stays seen: later pages
    of the same application may not show it."""
    seen = _load_slots()
    for job in set().union(*map(_job_ids, urls)):
        if where != "none" or job not in seen:
            seen.pop(job, None)
            seen[job] = where
    path = _slots_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(dict(list(seen.items())[-1000:])), encoding="utf-8")
    os.replace(tmp, path)


def known_cover_slot(url: str) -> str | None:
    """"file", "text", "none", or None when this form was never looked at."""
    seen = _load_slots()
    found = {seen[j] for j in _job_ids(url) if j in seen}
    return next((w for w in ("file", "text", "none") if w in found), None)


# --------------------------------------------------------------------------- #
# content normalisation (per kind)
# --------------------------------------------------------------------------- #
def _int_or_none(v):
    try:
        return int(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


def normalize_content(kind: str, content) -> dict:
    """Coerce `content` into the kind's canonical shape. Cover letters always
    pass through tailor.strip_letterhead (the letterhead is rendered by code
    on export and is never stored)."""
    content = content if isinstance(content, dict) else {}
    if kind == "cover_letter":
        text = tailor._norm_newlines(str(content.get("text") or ""))
        return {"text": tailor.strip_letterhead(text) if text.strip() else ""}
    if kind == "note":
        return {"markdown": str(content.get("markdown") or "")}
    if kind == "resume_tailoring":
        changes = [c for c in (content.get("changes") or []) if isinstance(c, dict)]
        return {"changes": changes, "pdf_path": str(content.get("pdf_path") or "")}
    if kind == "answers":
        essays, short = [], []
        for e in content.get("essays") or []:
            if not isinstance(e, dict):
                continue
            label = str(e.get("label") or e.get("key") or "").strip()
            key = data.label_key(e.get("key") or label)
            if not key:
                continue
            src = e.get("source") if e.get("source") in ESSAY_SOURCES else (
                "not_started" if not (e.get("text") or "").strip() else "crafted")
            item = {"key": key, "label": label or key,
                    "limit_words": _int_or_none(e.get("limit_words")),
                    "text": tailor._norm_newlines(str(e.get("text") or "")),
                    "source": src}
            if e.get("required") is not None:
                item["required"] = bool(e.get("required"))
            if e.get("provenance"):
                item["provenance"] = str(e.get("provenance"))
            essays.append(item)
        for s in content.get("short") or []:
            if not isinstance(s, dict):
                continue
            label = str(s.get("label") or s.get("key") or "").strip()
            key = data.label_key(s.get("key") or label)
            if not key:
                continue
            value = str(s.get("value") or "")
            src = s.get("source") if s.get("source") in SHORT_SOURCES else (
                "typed" if value.strip() else "need")
            item = {"key": key, "label": label or key, "value": value,
                    "source": src}
            for opt in ("options", "alternates"):
                if isinstance(s.get(opt), list):
                    item[opt] = [str(o) for o in s[opt]]
            if s.get("required") is not None:
                item["required"] = bool(s.get("required"))
            if s.get("matched_question"):
                item["matched_question"] = str(s["matched_question"])
            short.append(item)
        return {"essays": essays, "short": short}
    raise DraftError(f"unknown draft kind {kind!r}")


def default_content(kind: str) -> dict:
    return normalize_content(kind, {})


def is_empty(kind: str, content: dict) -> bool:
    if kind == "cover_letter":
        return not content.get("text", "").strip()
    if kind == "note":
        return not content.get("markdown", "").strip()
    if kind == "resume_tailoring":
        return not content.get("changes")
    if kind == "answers":
        return not any(e.get("text", "").strip() for e in content.get("essays", [])) \
            and not any(s.get("value", "").strip() for s in content.get("short", [])
                        if s.get("source") in ("typed",))
    return True


def blocks(text: str) -> list[str]:
    """Blank-line-separated blocks: the unit (¶1, ¶2, ...) the editor labels,
    the revision view diffs, and apply_proposed merges by. 1-based in labels."""
    return [b.strip() for b in _BLOCK_SPLIT_RE.split((text or "").strip())
            if b.strip()]


def _word_count(text: str) -> int:
    return len(re.findall(r"\S+", text or ""))


# --------------------------------------------------------------------------- #
# read API
# --------------------------------------------------------------------------- #
def current_content(draft: dict) -> dict:
    v = draft.get("current_version")
    for ver in draft.get("versions", []):
        if ver.get("v") == v:
            return ver.get("content") or {}
    return default_content(draft.get("kind", "note"))


def get(draft_id: str) -> dict:
    return _read(draft_id)


def _stats(draft: dict) -> dict:
    kind, c = draft.get("kind"), current_content(draft)
    if kind == "cover_letter":
        return {"word_count": _word_count(c.get("text", ""))}
    if kind == "note":
        return {"word_count": _word_count(c.get("markdown", ""))}
    if kind == "answers":
        essays, short = c.get("essays", []), c.get("short", [])
        return {"essays_total": len(essays),
                "essays_done": sum(1 for e in essays if e.get("text", "").strip()),
                "short_total": len(short),
                "short_need": sum(1 for s in short if s.get("source") == "need"),
                "short_confirm": sum(1 for s in short if s.get("source") == "confirm")}
    if kind == "resume_tailoring":
        return {"changes": len(c.get("changes", []))}
    return {}


def summary(draft: dict) -> dict:
    """Card-sized view: ids, status and progress, never the draft text."""
    return {k: draft.get(k) for k in (
        "id", "kind", "job", "status", "origin", "autonomous",
        "current_version", "approval", "created_at", "updated_at")} | {
        "has_proposed": bool(draft.get("proposed")),
        "stats": _stats(draft),
    }


def list_drafts(job_slug: str = "", status: str = "", kind: str = "",
                company: str = "", job_title: str = "", url: str = "") -> list:
    """Summaries, newest first. `status`/`kind` accept comma-separated sets.
    company/job_title/url resolve to a job slug (same identity as tailoring)."""
    if not job_slug and (company or job_title or url):
        job_slug = tailor.job_slug(company, job_title, url)
    want_status = {s for s in (status or "").split(",") if s}
    want_kind = {k for k in (kind or "").split(",") if k}
    out = []
    for p in drafts_dir().glob("d_*.json"):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if job_slug and (d.get("job") or {}).get("slug") != job_slug:
            continue
        if want_status and d.get("status") not in want_status:
            continue
        if want_kind and d.get("kind") not in want_kind:
            continue
        out.append(summary(d))
    out.sort(key=lambda s: s.get("updated_at") or "", reverse=True)
    return out


# --------------------------------------------------------------------------- #
# write API
# --------------------------------------------------------------------------- #
def _job(company: str, job_title: str, url: str):
    company, job_title, url = (company or "").strip(), (job_title or "").strip(), \
        (url or "").strip()
    if not (company or job_title or url):
        return None
    return {"company": company, "job_title": job_title, "url": url,
            "slug": tailor.job_slug(company, job_title, url)}


def _append(draft: dict, content: dict, author: str, note: str,
            based_on) -> dict:
    v = max((ver.get("v", 0) for ver in draft.get("versions", [])), default=0) + 1
    draft.setdefault("versions", []).append({
        "v": v, "author": author, "created_at": _now(), "note": note or "",
        "based_on": based_on, "content": content})
    draft["current_version"] = v
    draft["updated_at"] = _now()
    if draft.get("status") == "blank" and not is_empty(draft["kind"], content):
        draft["status"] = "draft"
    return draft


def _supersede_previous(kind: str, slug: str, keep_id: str) -> list:
    out = []
    for p in drafts_dir().glob("d_*.json"):
        did = p.stem
        if did == keep_id:
            continue
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if d.get("kind") != kind or (d.get("job") or {}).get("slug") != slug \
                or d.get("status") == "superseded":
            continue
        with _lock(did):
            d = _read(did)
            d["status"] = "superseded"
            d["superseded_by"] = keep_id
            d["updated_at"] = _now()
            _write(d)
        out.append(did)
    return out


def create(kind: str, company: str = "", job_title: str = "", url: str = "",
           content=None, status: str = "draft", origin: str = "agent",
           note: str = "", autonomous: bool = False) -> dict:
    """Create a draft. status "blank"/"draft" as given; "approved" is the
    autonomous path: the draft is created and immediately approved with
    actor "autonomous" (lint still applies; when it blocks, the draft stays a
    draft and the result carries the lint). Creating a draft of a kind for a
    job supersedes the earlier drafts of that kind for the same job."""
    if kind not in KINDS:
        raise DraftError(f"kind must be one of {list(KINDS)}")
    if status not in ("blank", "draft", "approved"):
        raise DraftError("status must be blank, draft or approved")
    if origin not in ORIGINS:
        raise DraftError(f"origin must be one of {list(ORIGINS)}")
    content = normalize_content(kind, content)
    job = _job(company, job_title, url)
    now = _now()
    draft = {
        "id": _new_id(), "kind": kind, "job": job,
        "status": "blank" if status == "blank" else "draft",
        "origin": origin, "autonomous": bool(autonomous or status == "approved"),
        "current_version": 1,
        "versions": [{"v": 1, "author": "agent" if origin == "agent" else "user",
                      "created_at": now,
                      "note": note or ("first draft" if origin == "agent"
                                       else "blank" if origin == "blank"
                                       else "from template"),
                      "based_on": None, "content": content}],
        "proposed": None, "approval": None,
        "created_at": now, "updated_at": now,
    }
    if draft["status"] == "blank" and not is_empty(kind, content) \
            and origin == "agent":
        draft["status"] = "draft"
    with _lock(draft["id"]):
        _write(draft)
    superseded = _supersede_previous(kind, job["slug"], draft["id"]) if job else []
    result = {"draft": draft, "superseded": superseded}
    if status == "approved":
        try:
            got = approve(draft["id"], actor="autonomous")
            result.update(draft=got["draft"], lint=got["lint"],
                          materialised=got["materialised"])
        except ApprovalBlocked as e:
            result.update(draft=get(draft["id"]), lint=e.lint,
                          approval_blocked=str(e))
        except MaterialiseError as e:
            result.update(draft=get(draft["id"]), approval_blocked=str(e))
    return result


def _check_writable(draft: dict) -> None:
    if draft.get("status") == "superseded":
        raise DraftStateError("this draft was superseded by a newer one; "
                              "it is read-only")
    if draft.get("status") == "approved":
        raise DraftStateError("this draft is approved and read-only; undo "
                              "the approval to edit it")


COALESCE_SECONDS = 600


def _coalescible(ver: dict) -> bool:
    """An editor autosave may fold into the latest version when that version
    is the user's own recent autosave (so a typing session is one version,
    not dozens). Never into an agent version, a restore or a merge."""
    if ver.get("author") != "user" or not ver.get("autosave"):
        return False
    try:
        age = (datetime.now().astimezone()
               - datetime.fromisoformat(ver.get("updated_at") or ver["created_at"]))
    except (KeyError, ValueError):
        return False
    return age.total_seconds() < COALESCE_SECONDS


def save(draft_id: str, base_version: int, content, note: str = "",
         author: str = "user", coalesce: bool = False) -> dict:
    """A user (UI) save: a new version based on `base_version`, which must be
    the current version or DraftConflict is raised with the current draft.
    `coalesce` (editor autosave) folds the save into the current version when
    that is the user's own recent autosave; the version number is unchanged,
    so an agent write in between still raises a conflict."""
    with _lock(draft_id):
        d = _read(draft_id)
        _check_writable(d)
        if base_version != d.get("current_version"):
            raise DraftConflict(
                f"v{d.get('current_version')} was saved while you were editing "
                f"(you started from v{base_version})", d)
        content = normalize_content(d["kind"], content)
        cur = next((v for v in d["versions"] if v["v"] == base_version), None)
        if coalesce and cur is not None and _coalescible(cur):
            cur["content"] = content
            cur["updated_at"] = _now()
            if note:
                cur["note"] = note
            d["updated_at"] = _now()
            if d.get("status") == "blank" and not is_empty(d["kind"], content):
                d["status"] = "draft"
        else:
            _append(d, content, author, note, base_version)
            if coalesce:
                d["versions"][-1]["autosave"] = True
                d["versions"][-1]["updated_at"] = d["versions"][-1]["created_at"]
        _write(d)
        return d


def park_user_edits(draft_id: str, based_on: int, content, note: str = "") -> dict:
    """Save-conflict "Compare and merge": the user's unsaved edits (made on
    top of `based_on`) become the pending revision, reviewed paragraph by
    paragraph against the newer current version. Nothing is lost: they stay
    in `proposed` until applied or discarded."""
    with _lock(draft_id):
        d = _read(draft_id)
        _check_writable(d)
        d["proposed"] = {"based_on": int(based_on),
                         "content": normalize_content(d["kind"], content),
                         "note": note or "your unsaved edits",
                         "created_at": _now(), "author": "user"}
        d["updated_at"] = _now()
        _write(d)
        return d


def _user_edited_since(draft: dict, based_on: int) -> list:
    return [ver["v"] for ver in draft.get("versions", [])
            if ver.get("v", 0) > based_on and ver.get("author") == "user"]


def propose_revision(draft_id: str, based_on, content, note: str = "") -> dict:
    """The agent's ONLY way to change an existing draft. When the user edited
    after `based_on`, the content becomes the pending `proposed` revision
    (the user reviews it as a change set); otherwise it is appended as a new
    agent version. Returns {draft, mode: "proposed"|"appended"}."""
    with _lock(draft_id):
        d = _read(draft_id)
        _check_writable(d)
        cur = d.get("current_version")
        based_on = cur if based_on in (None, "", 0) else int(based_on)
        if based_on > cur:
            raise DraftError(f"based_on v{based_on} does not exist "
                             f"(current is v{cur})")
        content = normalize_content(d["kind"], content)
        if _user_edited_since(d, based_on):
            d["proposed"] = {"based_on": based_on, "content": content,
                             "note": note or "", "created_at": _now(),
                             "author": "agent"}
            d["updated_at"] = _now()
            mode = "proposed"
        else:
            _append(d, content, "agent", note, based_on)
            d["proposed"] = None
            mode = "appended"
        _write(d)
        return {"draft": d, "mode": mode}


def append_agent_version(draft_id: str, base_version: int, content,
                         note: str = "") -> dict:
    """A user-initiated live agent edit (sparkle): appended as an agent
    version on top of `base_version`, which must still be current."""
    with _lock(draft_id):
        d = _read(draft_id)
        _check_writable(d)
        if base_version != d.get("current_version"):
            raise DraftConflict("the draft changed while the agent was writing", d)
        _append(d, normalize_content(d["kind"], content), "agent", note,
                base_version)
        _write(d)
        return d


def restore(draft_id: str, version: int, base_version=None) -> dict:
    """Restore = a NEW version copying `version`'s content. Nothing is deleted."""
    with _lock(draft_id):
        d = _read(draft_id)
        _check_writable(d)
        if base_version is not None and base_version != d.get("current_version"):
            raise DraftConflict("the draft changed since you opened it", d)
        src = next((v for v in d.get("versions", []) if v.get("v") == version), None)
        if src is None:
            raise DraftError(f"no version v{version}")
        _append(d, json.loads(json.dumps(src.get("content") or {})), "user",
                f"restored v{version}", d.get("current_version"))
        _write(d)
        return d


def _merge_blocks(cur: str, prop: str, include: set) -> str:
    a, b = blocks(cur), blocks(prop)
    out = []
    for i in range(max(len(a), len(b))):
        pick = b if (i + 1) in include else a
        if i < len(pick):
            out.append(pick[i])
    return "\n\n".join(out)


def _para_numbers(include) -> set:
    nums = set()
    for tok in include or []:
        m = re.search(r"\d+", str(tok))
        if m:
            nums.add(int(m.group(0)))
    return nums


def merge_proposed(kind: str, current: dict, proposed: dict, include=None,
                   include_keys=None) -> dict:
    """Merge the included parts of a proposed revision into the current
    content. Text kinds pair blocks by position (¶n <-> ¶n); answers merge
    by essay/short-field key."""
    if kind == "cover_letter":
        return {"text": _merge_blocks(current.get("text", ""),
                                      proposed.get("text", ""),
                                      _para_numbers(include))}
    if kind == "note":
        return {"markdown": _merge_blocks(current.get("markdown", ""),
                                          proposed.get("markdown", ""),
                                          _para_numbers(include))}
    if kind == "answers":
        keys = set(include_keys or [])
        merged = {}
        for part in ("essays", "short"):
            cur_items = {i["key"]: i for i in current.get(part, [])}
            prop_items = {i["key"]: i for i in proposed.get(part, [])}
            out = []
            for item in current.get(part, []):
                k = item["key"]
                out.append(prop_items[k] if k in keys and k in prop_items else item)
            for item in proposed.get(part, []):
                if item["key"] in keys and item["key"] not in cur_items:
                    out.append(item)
            merged[part] = out
        return merged
    return proposed


def apply_proposed(draft_id: str, include=None, include_keys=None,
                   base_version=None) -> dict:
    with _lock(draft_id):
        d = _read(draft_id)
        _check_writable(d)
        prop = d.get("proposed")
        if not prop:
            raise DraftStateError("there is no pending agent revision")
        if base_version is not None and base_version != d.get("current_version"):
            raise DraftConflict("the draft changed since you opened the revision", d)
        merged = normalize_content(d["kind"], merge_proposed(
            d["kind"], current_content(d), prop.get("content") or {},
            include, include_keys))
        by_user = prop.get("author") == "user"
        note = ("merged your edits" if by_user else "applied agent revision"
                + (f": {prop['note']}" if prop.get("note") else ""))
        _append(d, merged, "user" if by_user else "agent", note,
                d.get("current_version"))
        d["proposed"] = None
        _write(d)
        return d


def discard_proposed(draft_id: str) -> dict:
    with _lock(draft_id):
        d = _read(draft_id)
        d["proposed"] = None
        d["updated_at"] = _now()
        _write(d)
        return d


# --------------------------------------------------------------------------- #
# lint + approval
# --------------------------------------------------------------------------- #
def lint_answers(content: dict) -> dict:
    """Per-essay lint_text plus completeness. `blocking` problems (an empty
    essay, a short field that still needs the user) cannot be overridden;
    HARD findings can, by rule id."""
    findings, blocking = [], []
    for e in content.get("essays", []):
        text = e.get("text", "")
        if not text.strip():
            blocking.append(f'"{e.get("label")}" has no answer yet')
            continue
        res = tailor.lint_text(text, kind="answer")
        for f in res.get("findings", []):
            findings.append({**f, "key": e["key"]})
        limit = e.get("limit_words")
        n = _word_count(text)
        if limit and n > limit:
            findings.append({"id": "TX-H02", "severity": "HARD", "key": e["key"],
                             "message": f"{n} words; the form allows {limit}",
                             "excerpt": ""})
    for s in content.get("short", []):
        if s.get("source") == "need" or not s.get("value", "").strip():
            blocking.append(f'"{s.get("label")}" needs your answer')
        elif s.get("source") == "confirm":
            blocking.append(f'"{s.get("label")}" needs your confirmation '
                            f'(a conditional past answer)')
    hard = [f'{f["id"]}: {f["message"]}' for f in findings if f["severity"] == "HARD"]
    soft = [f'{f["id"]}: {f["message"]}' for f in findings if f["severity"] == "SOFT"]
    return {"ok": not hard and not blocking, "hard": hard, "soft": soft,
            "findings": findings, "blocking": blocking}


def lint_draft(draft: dict) -> dict:
    kind, c = draft["kind"], current_content(draft)
    if kind == "cover_letter":
        text = c.get("text", "")
        if not text.strip():
            return {"ok": False, "hard": [], "soft": [], "findings": [],
                    "blocking": ["the letter is empty"]}
        res = tailor.lint_cover_letter(
            text, posting_company=(draft.get("job") or {}).get("company", ""))
        return {**res, "blocking": []}
    if kind == "answers":
        return lint_answers(c)
    return {"ok": True, "hard": [], "soft": [], "findings": [], "blocking": []}


def _hard_ids(lint: dict) -> list:
    return sorted({f["id"] for f in lint.get("findings", [])
                   if f.get("severity") == "HARD"})


def _prep_sheet_path(job: dict) -> Path:
    return config.PREP_DIR / f"{job['slug']}.sheet.json"


def _materialise(draft: dict, force: bool) -> dict:
    kind, job = draft["kind"], draft.get("job")
    if kind in ("note", "resume_tailoring"):
        return {}
    if profiles.active().placeholder:
        raise MaterialiseError(
            "this is the placeholder profile (no profile.yaml): approving would "
            "write artifacts for nobody. Create or select a real profile first.")
    if not job:
        raise MaterialiseError(f"a {kind} draft needs a job to approve")
    c = current_content(draft)
    if kind == "cover_letter":
        res = tailor.save_cover_letter(company=job["company"],
                                       job_title=job["job_title"],
                                       url=job["url"], text=c["text"],
                                       force=force)
        if not res.get("saved"):
            raise MaterialiseError(res.get("note") or "cover letter not saved")
        return {"cover_letter": {k: res.get(k) for k in (
            "dir", "txt_path", "pdf_path", "pdf_exported", "note")}}
    # answers -> prep sheet + history
    sheet_path = _prep_sheet_path(job)
    sheet_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        sheet = json.loads(sheet_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        sheet = {}
    sheet.setdefault("url", job["url"])
    sheet.setdefault("company", job["company"])
    sheet.setdefault("job_title", job["job_title"])
    answers = sheet.setdefault("answers", {})
    sheet.setdefault("flags", [])
    tag = f"approved in Applyer draft {draft['id']} v{draft['current_version']}"
    saved = []
    for e in c.get("essays", []):
        prev = answers.get(e["key"], {})
        answers[e["key"]] = {**prev, "raw_label": e["label"], "answer": e["text"],
                             "source": prev.get("source") or "context",
                             "confidence": "fill", "scope": "company",
                             "notes": tag}
        r = data.save_answer(e["label"], e["text"], scope="company",
                             company=job["company"])
        saved.append({"question": e["label"], "status": r.get("status")})
    for s in c.get("short", []):
        prev = answers.get(s["key"], {})
        src = {"exact": "history", "confirm": "history", "typed": "user"}.get(
            s["source"], prev.get("source") or "user")
        answers[s["key"]] = {**prev, "raw_label": s["label"], "answer": s["value"],
                             "source": src, "confidence": "fill",
                             "scope": prev.get("scope") or (
                                 "conditional" if s["source"] == "confirm"
                                 else "evergreen"),
                             "notes": tag}
        if s["source"] == "typed":
            r = data.save_answer(s["label"], s["value"], scope="evergreen")
            saved.append({"question": s["label"], "status": r.get("status")})
    tmp = sheet_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(sheet, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, sheet_path)
    return {"prep_sheet": str(sheet_path), "history_saved": saved}


def approve(draft_id: str, override_rules=None, actor: str = "user",
            base_version=None) -> dict:
    """Lint, materialise, then mark approved. Raises ApprovalBlocked (lint),
    MaterialiseError (artifacts could not be written: the draft is NOT
    approved), DraftConflict or DraftStateError. Returns {draft, lint,
    materialised}."""
    override = set(override_rules or [])
    with _lock(draft_id):
        d = _read(draft_id)
        if d.get("status") == "superseded":
            raise DraftStateError("a superseded draft cannot be approved")
        if d.get("status") == "approved":
            raise DraftStateError("already approved")
        if base_version is not None and base_version != d.get("current_version"):
            raise DraftConflict("the draft changed since you opened it", d)
        lint = lint_draft(d)
        if lint.get("blocking"):
            raise ApprovalBlocked("; ".join(lint["blocking"]), lint)
        failing = _hard_ids(lint)
        missing = [r for r in failing if r not in override]
        if missing:
            raise ApprovalBlocked(
                "HARD checks fail: " + ", ".join(missing)
                + " (fix them, or approve anyway by overriding them)", lint, missing)
    # Materialise outside the lock: save_answer/save_cover_letter can be slow
    # (PDF export) and never touch the draft file.
    materialised = _materialise(d, force=bool(failing))
    with _lock(draft_id):
        d2 = _read(draft_id)
        if d2.get("current_version") != d.get("current_version"):
            raise DraftConflict("the draft changed while it was being approved", d2)
        d2["status"] = "approved"
        d2["approval"] = {"at": _now(), "version": d2["current_version"],
                          "actor": actor, "override_rules": failing,
                          "consumed_at": None}
        if actor == "autonomous":
            d2["autonomous"] = True
        d2["updated_at"] = _now()
        _write(d2)
    return {"draft": d2, "lint": lint, "materialised": materialised}


def unapprove(draft_id: str) -> dict:
    """Undo an approval, allowed until the agent has consumed it (read the
    approved draft via get_draft). Materialised files are left in place; the
    next approval overwrites them."""
    with _lock(draft_id):
        d = _read(draft_id)
        if d.get("status") != "approved":
            raise DraftStateError("the draft is not approved")
        if (d.get("approval") or {}).get("consumed_at"):
            raise DraftStateError("the agent already acted on this approval")
        d["status"] = "draft"
        d.setdefault("approval_log", []).append({**d["approval"],
                                                 "undone_at": _now()})
        d["approval"] = None
        d["updated_at"] = _now()
        _write(d)
        return d


def mark_consumed(draft_id: str) -> dict:
    """The agent read an approved draft: the approval can no longer be undone."""
    with _lock(draft_id):
        d = _read(draft_id)
        if d.get("status") == "approved" and d.get("approval") \
                and not d["approval"].get("consumed_at"):
            d["approval"]["consumed_at"] = _now()
            _write(d)
        return d
