"""Send the active profile's applications and answers to schema `applying`.

history.json and applications.json stay the working copy: a save lands there
first and is uploaded afterwards, so a slow or unreachable database can never
lose a submission. `cloud-sync.json` beside them records the hash of each
record last uploaded; anything whose hash differs is still waiting. Uploads are
upserts by id, so repeating one is harmless.

    python -m src.personal            upload what is waiting
    python -m src.personal restore    rebuild both files from the database

EEO answers, passwords and form chrome never leave this machine.
"""

import hashlib
import json
import re
import shutil
import sys
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

from . import clouddb, config, data, profiles
from .datastore.file_backend import FileBackend, _atomic_write_json
from .ingest import company_ids

_LOCK_KEY = 0x4A4F43
_lock = threading.Lock()
_files = FileBackend()

# On top of the profile's own eeo flags, which only cover questions the profile
# has a value for.
_EEO_RE = re.compile(
    r"\b(trans)?gender\b|\bsex\b|sexual orientation|\brac(e|ial)\b|ethnic|hispanic"
    r"|\blatin[aox]\b|veteran|disabilit|lgbt|pronoun", re.I)


def is_private(question: str, profile: dict | None = None) -> bool:
    """True for a question whose answer must stay on this machine."""
    return bool(_EEO_RE.search(question or "")) or data._is_secret_label(question) \
        or data.is_noise_label(question) \
        or data.get_profile_field(question, profile)["eeo"]


# --------------------------------------------------------------------------- #
# local records
# --------------------------------------------------------------------------- #
def split_earlier(applications: list) -> list:
    """Give every earlier application kept inside a later record its own
    record. Two field names were used for this by hand, one of them holding
    only a date."""
    out = []
    for a in applications:
        earlier = []
        for field in ("prior_submissions", "previous_submissions"):
            for old in a.get(field) or []:
                old = old if isinstance(old, dict) else {"date": str(old)}
                if old.get("date") and old["date"] != a.get("date"):
                    earlier.append({"company": a.get("company", ""),
                                    "job_title": a.get("job_title", ""),
                                    "url": a.get("url", ""), "status": "submitted",
                                    "fields": [], **old})
        out += earlier
        out.append({k: v for k, v in a.items()
                    if k not in ("prior_submissions", "previous_submissions")})
    return out


_ADOPTED = uuid.UUID("6f2b6c0e-6a0b-4c1e-9a55-0a1c3f0d7b11")


def _adopted_ids(records: list, *keys: str) -> list:
    """Ids for records written before ids existed, derived from their own key,
    so two copies of the same file agree on them."""
    for r in records:
        if isinstance(r, dict) and not r.get("id"):
            r["id"] = str(uuid.uuid5(_ADOPTED, "|".join(
                data.label_key(str(r.get(k) or "")) for k in keys)))
    return records


def _adopt(root: Path) -> None:
    """First use: give records ids and split earlier applications out, after
    copying both files aside."""
    apps, answers = _files.load_applications(), _files.load_history()
    if all(r.get("id") for r in apps + answers if isinstance(r, dict)):
        return
    for name in ("applications.json", "history.json"):
        backup = root / f"{name}.before-cloud"
        if (root / name).exists() and not backup.exists():
            shutil.copy2(root / name, backup)
    _files.save_applications(_adopted_ids(split_earlier(apps),
                                          "company", "job_title", "date"))
    _files.save_history(_adopted_ids(answers, "scope", "company", "question"))


def _state_path() -> Path:
    return profiles.active().data_dir / "cloud-sync.json"


def _read_state() -> dict:
    try:
        state = json.loads(_state_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    return {"applications": {}, "answers": {}, "error": None, **state}


def _application(a: dict, facts: dict) -> dict:
    return {"id": a["id"], "company": a.get("company", ""),
            "title": a.get("job_title", ""), "applied_on": a.get("date") or None,
            "status": a.get("status") or "submitted", "url": a.get("url") or None,
            "outcome": a.get("outcome") or None,
            "outcome_date": a.get("outcome_date") or None,
            "note": "\n".join(str(a[k]) for k in ("note", "notes") if a.get(k)) or None,
            "fields": [[f["question"], str(f.get("answer") or "")]
                       for f in a.get("fields") or []
                       if f.get("question") and not is_private(f["question"], facts)]}


def _answer(e: dict) -> dict:
    scope = e.get("scope")
    return {"id": e["id"], "company": e.get("company") or "",
            "scope": scope if scope in data.VALID_SCOPES else "conditional",
            "question": e["question"], "answer": e["answer"],
            "alternates": list(e.get("alternates") or []),
            "answered_on": e.get("date") or None}


def _rows() -> dict[str, list[dict]]:
    facts = config.load_user_profile()
    return {"applications": [_application(a, facts) for a in _files.load_applications()
                             if isinstance(a, dict) and a.get("id")],
            "answers": [_answer(e) for e in _files.load_history()
                        if isinstance(e, dict) and e.get("id") and e.get("answer")
                        and e.get("question") and not is_private(e["question"], facts)]}


def _hash(row: dict) -> str:
    return hashlib.sha256(json.dumps(row, sort_keys=True).encode()).hexdigest()[:32]


def _waiting(state: dict, rows: dict) -> dict:
    return {kind: [r for r in rows[kind] if state[kind].get(r["id"]) != _hash(r)]
            for kind in rows}


def status() -> dict:
    """{waiting, error} for the UI. Reads local files only."""
    state = _read_state()
    return {"waiting": sum(map(len, _waiting(state, _rows()).values())),
            "error": state["error"]}


# --------------------------------------------------------------------------- #
# upload
# --------------------------------------------------------------------------- #
def _profile_id(conn, name: str):
    conn.execute("INSERT INTO applying.profiles (id, name) VALUES (%s,%s) "
                 "ON CONFLICT (name) DO NOTHING", (data.new_id(), name))
    return conn.execute("SELECT id FROM applying.profiles WHERE name=%s",
                        (name,)).fetchone()["id"]


def _postings_for(conn, rows: list[dict]) -> dict:
    """{application id: posting id}, found by the job id inside the URL."""
    tokens = {r["id"]: data.url_tokens(r["url"]) for r in rows}
    found: dict = {}
    for p in conn.execute(
            "SELECT p.id, p.external_id, b.slug, c.name AS company "
            "FROM sourcing.postings p JOIN sourcing.boards b ON b.id = p.board_id "
            "JOIN sourcing.companies c ON c.id = p.company_id "
            "WHERE p.external_id = ANY(%s)", (sorted(set().union(*tokens.values())),)):
        found.setdefault(p["external_id"], []).append(p)
    out = {}
    for r in rows:
        hits = {p["id"] for t in tokens[r["id"]] for p in found.get(t, ())
                if data.same_job(r["company"], r["url"], p["company"], p["slug"])}
        out[r["id"]] = hits.pop() if len(hits) == 1 else None
    return out


def _send_applications(conn, profile, rows: list[dict]) -> None:
    from psycopg.types.json import Jsonb
    companies = company_ids(conn, {r["company"] for r in rows})
    postings = _postings_for(conn, rows)
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO applying.applications (id, profile_id, company_id, posting_id, "
            "title, title_norm, applied_on, status, url, outcome, outcome_date, note) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (id) DO UPDATE SET "
            "company_id=excluded.company_id, "
            "posting_id=coalesce(excluded.posting_id, applications.posting_id), "
            "title=excluded.title, title_norm=excluded.title_norm, "
            "applied_on=excluded.applied_on, status=excluded.status, url=excluded.url, "
            "outcome=excluded.outcome, outcome_date=excluded.outcome_date, "
            "note=excluded.note, version=applications.version + 1, updated_at=now()",
            [(r["id"], profile, companies[r["company"]], postings[r["id"]], r["title"],
              data.role_key("", r["title"])[1], r["applied_on"], r["status"], r["url"],
              r["outcome"], r["outcome_date"], r["note"]) for r in rows])
    conn.execute("DELETE FROM applying.application_answers WHERE application_id = ANY(%s::uuid[])",
                 ([r["id"] for r in rows],))
    # An answer is linked when the text sent is the saved one for that question.
    conn.execute(
        "INSERT INTO applying.application_answers "
        "(id, application_id, answer_id, position, question, answer) "
        "SELECT f.id, f.application_id, (SELECT a.id FROM applying.answers a "
        "  WHERE a.profile_id = %s AND a.question_norm = f.question_norm "
        "  AND a.answer = f.answer ORDER BY a.id LIMIT 1), f.position, f.question, f.answer "
        "FROM jsonb_to_recordset(%s) AS f(id uuid, application_id uuid, position int, "
        "  question text, question_norm text, answer text)",
        (profile, Jsonb([{"id": data.new_id(), "application_id": r["id"], "position": i,
                          "question": q, "question_norm": data.label_key(q), "answer": a}
                         for r in rows for i, (q, a) in enumerate(r["fields"])])))


def _send_answers(conn, profile, rows: list[dict]) -> None:
    from psycopg.types.json import Jsonb
    companies = company_ids(conn, {r["company"] for r in rows if r["company"]})
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO applying.answers (id, profile_id, company_id, scope, question, "
            "question_norm, answer, alternates, answered_on) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (id) DO UPDATE SET "
            "company_id=excluded.company_id, scope=excluded.scope, "
            "question=excluded.question, question_norm=excluded.question_norm, "
            "answer=excluded.answer, alternates=excluded.alternates, "
            "answered_on=excluded.answered_on, version=answers.version + 1, updated_at=now()",
            [(r["id"], profile, companies.get(r["company"]), r["scope"], r["question"],
              data.label_key(r["question"]), r["answer"], Jsonb(r["alternates"]),
              r["answered_on"]) for r in rows])


_SEND = {"answers": _send_answers, "applications": _send_applications}


def _send(conn, kind: str, profile, rows: list[dict], state: dict, bad: list) -> None:
    """Send rows together; if the database refuses the batch, halve it until
    the refused record is alone, so one bad record never blocks the others."""
    import psycopg
    if not rows:
        return
    try:
        with conn.transaction():
            _SEND[kind](conn, profile, rows)
    except (psycopg.IntegrityError, psycopg.DataError) as exc:
        if len(rows) == 1:
            bad.append(f"{kind[:-1]} {rows[0]['id']}: {type(exc).__name__}")
            return
        half = len(rows) // 2
        _send(conn, kind, profile, rows[:half], state, bad)
        _send(conn, kind, profile, rows[half:], state, bad)
        return
    state[kind].update((r["id"], _hash(r)) for r in rows)


def _delete_missing(conn, state: dict, rows: dict, bad: list) -> None:
    """Remove records deleted locally. A file that suddenly lost a lot is far
    more likely damaged than edited, so that is refused, not mirrored."""
    for kind in ("applications", "answers"):
        here = {r["id"] for r in rows[kind]}
        gone = [i for i in state[kind] if i not in here]
        if gone and (not here or len(gone) > max(10, len(state[kind]) // 5)):
            bad.append(f"{len(gone)} {kind} are missing from the local file; not deleting "
                       "them from the database (python -m src.personal restore brings "
                       "them back)")
        elif gone:
            conn.execute(f"DELETE FROM applying.{kind} WHERE id = ANY(%s::uuid[])", (gone,))
            for i in gone:
                del state[kind][i]


def push(connect=clouddb.connect) -> dict:
    """Upload everything waiting. Returns {sent, error}; raises when the
    database cannot be reached (the records simply stay waiting)."""
    with _lock:
        profile = profiles.active()
        _adopt(profile.data_dir)
        state, rows = _read_state(), _rows()
        waiting = _waiting(state, rows)
        here = {k: {r["id"] for r in rows[k]} for k in rows}
        sent, bad = 0, []
        if any(waiting.values()) or any(i not in here[k] for k in here for i in state[k]):
            with connect() as conn:
                conn.execute("SELECT pg_advisory_xact_lock(%s)", (_LOCK_KEY,))
                pid = _profile_id(conn, profile.profile_id)
                for kind in rows:
                    if not state[kind]:     # new or lost state: ask the database
                        state[kind] = {str(r["id"]): "" for r in conn.execute(
                            f"SELECT id FROM applying.{kind} WHERE profile_id = %s", (pid,))}
                # deletions first: a replacement record may reuse the same key
                _delete_missing(conn, state, rows, bad)
                for kind in _SEND:
                    before = dict(state[kind])
                    _send(conn, kind, pid, waiting[kind], state, bad)
                    sent += sum(before.get(i) != h for i, h in state[kind].items())
                conn.commit()
        state["error"] = "; ".join(bad) or None
        state["last_ok"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        _atomic_write_json(_state_path(), state)
        return {"sent": sent, "error": state["error"]}


def try_push() -> dict:
    """push() that records a failure instead of raising."""
    try:
        return push()
    except Exception as exc:
        with _lock:
            state = _read_state()
            state["error"] = f"{type(exc).__name__}: database not reachable or refused"
            _atomic_write_json(_state_path(), state)
        return {"sent": 0, "error": state["error"]}


def push_soon() -> None:
    """Upload in the background after a save. If the process exits first, the
    next save, sync or app start sends it."""
    threading.Thread(target=try_push, name="cloud-upload", daemon=True).start()


# --------------------------------------------------------------------------- #
# restore
# --------------------------------------------------------------------------- #
def restore(connect=clouddb.connect) -> dict:
    """Rebuild both files from the database, keeping any current file as
    `*.before-restore`. EEO answers were never uploaded, so they do not return."""
    profile = profiles.active()
    with connect() as conn:
        apps = conn.execute(
            "SELECT a.id::text AS id, c.name AS company, a.title AS job_title, a.url, "
            "a.applied_on::text AS date, a.status, a.outcome, "
            "a.outcome_date::text AS outcome_date, a.note, "
            "(SELECT coalesce(json_agg(json_build_object('question', f.question, "
            " 'answer', f.answer) ORDER BY f.position), '[]') "
            " FROM applying.application_answers f WHERE f.application_id = a.id) AS fields "
            "FROM applying.applications a JOIN applying.profiles p ON p.id = a.profile_id "
            "JOIN sourcing.companies c ON c.id = a.company_id "
            "WHERE p.name = %s ORDER BY a.applied_on, a.id", (profile.profile_id,)).fetchall()
        answers = conn.execute(
            "SELECT a.id::text AS id, a.question, a.answer, a.scope, "
            "coalesce(c.name, '') AS company, a.answered_on::text AS date, a.alternates "
            "FROM applying.answers a JOIN applying.profiles p ON p.id = a.profile_id "
            "LEFT JOIN sourcing.companies c ON c.id = a.company_id "
            "WHERE p.name = %s ORDER BY a.answered_on, a.id", (profile.profile_id,)).fetchall()
    if not apps and not answers:
        raise RuntimeError(f"nothing stored for profile {profile.profile_id!r}")
    optional = ("outcome", "outcome_date", "note", "alternates")
    for r in apps + answers:
        for k in optional:
            if k in r and not r[k]:
                del r[k]
    for name in ("applications.json", "history.json"):
        path = profile.data_dir / name
        if path.exists():
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            shutil.copy2(path, path.with_name(f"{name}.before-restore-{stamp}"))
    _files.save_applications(apps)
    _files.save_history(answers)
    _atomic_write_json(_state_path(), {
        kind: {r["id"]: _hash(r) for r in rows} for kind, rows in _rows().items()})
    return {"applications": len(apps), "answers": len(answers)}


def main() -> int:
    if sys.argv[1:] == ["restore"]:
        print("restored: " + ", ".join(f"{n} {k}" for k, n in restore().items()))
        return 0
    result = push()
    print(f"uploaded {result['sent']} record(s)"
          + (f"; problems: {result['error']}" if result["error"] else ""))
    return 1 if result["error"] else 0


if __name__ == "__main__":
    sys.exit(main())
