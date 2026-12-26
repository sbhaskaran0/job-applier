"""Keep this machine's copy (data/postings.db) in step with the hosted database.

`python -m src.sync` pulls every posting changed since the last pull and
rebuilds the digest. Every screen and tool reads the local copy, so a slow or
unreachable database delays fresh postings and nothing else.

`refresh_runs.run_no` is the cursor: a changed posting carries the number of
the run that changed it. Descriptions are 80% of the data, so one is downloaded
only when its hash differs from the copy already here.

Whatever depends on the user's own criteria (seniority flag, qualifying
counts) is worked out here, never in the shared data.
"""

import hashlib
import json
import sys
import threading
import time
from datetime import datetime, timezone

from . import clouddb, config, personal, store
from .ingest import jd_hash, push_watchlist
from .providers import extract

_BATCH = 2000
_lock = threading.Lock()
_next_try = 0.0


def _stamp(value) -> str | None:
    """Timestamps exactly as the local store writes them; `is_new` compares
    these as strings."""
    return value.astimezone(timezone.utc).isoformat(timespec="seconds") if value else None


def _get(local, key: str, default: str = "") -> str:
    row = local.execute("SELECT value FROM sync_state WHERE key=?", (key,)).fetchone()
    return row[0] if row else default


def _set(local, key: str, value) -> None:
    local.execute("INSERT INTO sync_state (key, value) VALUES (?,?) ON CONFLICT(key) "
                  "DO UPDATE SET value=excluded.value", (key, str(value)))


def _hash_local_text(local) -> None:
    """Once per store: hash the descriptions already here, so adopting the
    hosted database does not download them all again."""
    if _get(local, "hashed"):
        return
    local.create_function("jd_hash", 1, jd_hash, deterministic=True)
    local.execute("UPDATE postings SET jd_hash = jd_hash(description) "
                  "WHERE jd_hash IS NULL AND description <> ''")
    _set(local, "hashed", 1)


def push_boards(remote, local) -> None:
    """Send watchlist.yaml to `boards`, only when the file has changed."""
    companies = config.load_watchlist()
    digest = hashlib.sha256(json.dumps(companies, sort_keys=True).encode()).hexdigest()
    if companies and digest != _get(local, "watchlist"):
        push_watchlist(remote, companies)
        remote.commit()
        _set(local, "watchlist", digest)
        local.commit()


def _push_candidates(remote, local) -> None:
    from uuid import uuid7
    since = _get(local, "candidates")
    rows = local.execute("SELECT * FROM candidate_boards WHERE last_probed > ? "
                         "ORDER BY last_probed", (since,)).fetchall()
    if not rows:
        return
    with remote.cursor() as cur:
        cur.executemany(
            "INSERT INTO sourcing.candidate_boards (id, source, source_key, company, "
            "ats, slug, status, active_count, board_id, first_seen, last_probed) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,"
            "(SELECT id FROM sourcing.boards WHERE ats=%s AND slug=%s AND active),%s,%s) "
            "ON CONFLICT (source, source_key) DO UPDATE SET company=excluded.company, "
            "ats=excluded.ats, slug=excluded.slug, status=excluded.status, "
            "active_count=excluded.active_count, board_id=excluded.board_id, "
            "last_probed=excluded.last_probed",
            [(uuid7(), r["source"], r["source_key"], r["company"], r["ats"], r["slug"],
              r["status"], r["active_count"] or 0, r["ats"], r["slug"],
              r["first_seen"], r["last_probed"]) for r in rows])
    remote.commit()
    _set(local, "candidates", rows[-1]["last_probed"])
    local.commit()


# --------------------------------------------------------------------------- #
# pull
# --------------------------------------------------------------------------- #
_CHANGED = """
SELECT p.id::text AS posting_id, b.ats, b.slug, p.external_id AS job_id,
       c.name AS company, p.title, p.location, p.remote, p.salary_min, p.salary_max,
       p.salary_source, p.min_years, p.min_years_source, p.url, p.posted,
       p.work_mode, p.posted_at, p.first_seen, p.removed_at, p.jd_hash, p.is_primary,
       p.description IS NOT NULL AS has_text,
       (SELECT coalesce(json_agg(json_build_array(l.name, l.kind) ORDER BY l.position), '[]')
          FROM sourcing.posting_locations l WHERE l.posting_id = p.id) AS places
FROM sourcing.postings p JOIN sourcing.boards b ON b.id = p.board_id
JOIN sourcing.companies c ON c.id = p.company_id
WHERE p.changed_run > %s
"""
_COLUMNS = ("posting_id", "ats", "slug", "job_id", "company", "title", "location",
            "remote", "salary_min", "salary_max", "salary_source", "min_years",
            "min_years_source", "url", "posted", "work_mode", "posted_at",
            "first_seen", "removed_at", "jd_hash", "is_primary", "seniority_flag")
_UPSERT = (
    f"INSERT INTO postings ({', '.join(_COLUMNS)}, last_seen, description) "
    f"VALUES ({', '.join(':' + c for c in _COLUMNS)}, :last_seen, '') "
    "ON CONFLICT(ats, slug, job_id) DO UPDATE SET "
    + ", ".join(f"{c}=excluded.{c}" for c in _COLUMNS if c not in ("ats", "slug", "job_id"))
    + ", last_seen=excluded.last_seen")


def pull(remote, local) -> dict | None:
    """Apply everything newer than the local cursor in one local transaction.
    Returns a summary shaped like store.refresh_from_fetch's, or None when
    there was nothing new."""
    from psycopg import IsolationLevel
    # One snapshot for all reads below, so a refresh finishing half way
    # through is picked up whole next time instead of in part now.
    remote.isolation_level = IsolationLevel.REPEATABLE_READ
    cursor = int(_get(local, "run_no", "0"))
    runs = remote.execute("SELECT * FROM sourcing.refresh_runs WHERE run_no > %s "
                          "ORDER BY run_no", (cursor,)).fetchall()
    if not runs:
        remote.rollback()
        return None
    last_no = runs[-1]["run_no"]
    # The runs copied up by scripts/migrate_to_neon.py came from this store.
    known = {r[0] for r in local.execute("SELECT run_at FROM refresh_runs")}
    runs = [r for r in runs if _stamp(r["run_at"]) not in known]
    _hash_local_text(local)
    excluded = (config.load_search_criteria().get("baseline", {})
                .get("excluded_seniority") or [])
    held = {(r[0], r[1], r[2]): r[3] for r in local.execute(
        "SELECT ats, slug, job_id, CASE WHEN description <> '' THEN jd_hash END "
        "FROM postings")}
    latest = _stamp(runs[-1]["run_at"]) if runs else store._now()
    rows, places, want_text = [], [], []
    for r in remote.execute(_CHANGED, (cursor,)):
        key = (r["ats"], r["slug"], r["job_id"])
        if r.pop("has_text") and held.get(key) != r["jd_hash"]:
            want_text.append((r["posting_id"], key))
        places += [(*key, name, kind) for name, kind in r.pop("places")]
        r.update(first_seen=_stamp(r["first_seen"]), removed_at=_stamp(r["removed_at"]),
                 remote=int(r["remote"]), is_primary=int(r["is_primary"]),
                 seniority_flag=extract.seniority_flag(r["title"], excluded),
                 last_seen=latest)
        rows.append(r)
    texts = []
    key_of = dict(want_text)
    ids = [pid for pid, _ in want_text]
    for i in range(0, len(ids), _BATCH):
        texts += [(t["description"], *key_of[t["id"]]) for t in remote.execute(
            "SELECT id::text AS id, description FROM sourcing.postings "
            "WHERE id = ANY(%s::uuid[])", (ids[i:i + _BATCH],))]
    failures = _failures(remote, runs)
    remote.rollback()

    keys = [(r["ats"], r["slug"], r["job_id"]) for r in rows]
    local.executemany(_UPSERT, rows)
    local.executemany("DELETE FROM posting_locations WHERE ats=? AND slug=? AND job_id=?", keys)
    local.executemany("INSERT OR IGNORE INTO posting_locations (ats, slug, job_id, name, kind) "
                      "VALUES (?,?,?,?,?)", places)
    local.executemany("UPDATE postings SET description=? "
                      "WHERE ats=? AND slug=? AND job_id=?", texts)
    summary = _log_runs(local, runs, failures, rows) if runs else None
    _set(local, "run_no", last_no)
    local.commit()
    if summary is None:
        return None
    return {**summary, "pulled": len(rows), "texts": len(texts)}


def _failures(remote, runs) -> dict:
    """{run id: ([failed boards], number read)} for the runs being pulled."""
    out: dict = {r["id"]: ([], []) for r in runs}
    for f in remote.execute(
            "SELECT f.run_id, f.result, f.reason, c.name AS company, b.ats, b.slug "
            "FROM sourcing.board_fetches f JOIN sourcing.boards b ON b.id = f.board_id "
            "JOIN sourcing.companies c ON c.id = b.company_id "
            "WHERE f.run_id = ANY(%s) ORDER BY c.name", (list(out),)):
        failed, read = out[f["run_id"]]
        if f["result"] == "failed":
            failed.append({k: f[k] for k in ("company", "ats", "slug", "reason")})
        else:
            read.append(f["slug"])
    return out


def _log_runs(local, runs, failures, rows) -> dict:
    """Write one local refresh_runs row per hosted run, with the counts that
    depend on this user's criteria, and return the combined summary."""
    baseline = config.load_search_criteria().get("baseline", {})
    prev = store.last_run(local)
    streak = {f["company"]: f.get("consecutive", 1)
              for f in json.loads((prev or {}).get("companies_failed") or "[]")}
    by_run: dict[str, list] = {}
    for r in rows:
        by_run.setdefault(r["first_seen"], []).append(r)
    total = {"new_count": 0, "removed_count": 0, "relisted_count": 0,
             "new_qualifying": 0, "new_title_matched": 0,
             "new_qualifying_roles": 0, "new_title_matched_roles": 0}
    new_rows: list[dict] = []
    for run in runs:
        failed, read = failures[run["id"]]
        failed = [{**f, "consecutive": streak.get(f["company"], 0) + 1} for f in failed]
        streak = {f["company"]: f["consecutive"] for f in failed}
        run_at = _stamp(run["run_at"])
        new = [r for r in by_run.get(run_at, []) if not r["removed_at"]]
        titled = [r for r in new if store._title_matches(
            r["title"], baseline.get("acceptable_titles"))]
        passing = [r for r in new if store.passes_baseline(r, baseline)[0]]
        counts = {**{k: run[k] for k in ("new_count", "removed_count", "relisted_count")},
                  "new_qualifying": len(passing), "new_title_matched": len(titled),
                  "new_qualifying_roles": len({store._role_key(r) for r in passing}),
                  "new_title_matched_roles": len({store._role_key(r) for r in titled})}
        local.execute(
            f"INSERT INTO refresh_runs (run_at, total_scanned, companies_ok, "
            f"companies_failed, {', '.join(counts)}) "
            f"VALUES (?,?,?,?{',?' * len(counts)})",
            (run_at, run["total_scanned"], len(read), json.dumps(failed),
             *counts.values()))
        new_rows += new
        for k, n in counts.items():
            total[k] += n
    gap = None
    if prev:
        gap = (runs[0]["run_at"] - datetime.fromisoformat(prev["run_at"])).total_seconds() / 3600
    return {**total, "run_at": run_at, "total_scanned": runs[-1]["total_scanned"],
            "new_rows": new_rows, "pending_removal": 0, "companies_ok": len(read),
            "companies_failed": failed, "prev_gap_hours": gap}


# --------------------------------------------------------------------------- #
# entry points
# --------------------------------------------------------------------------- #
def run() -> dict | None:
    """One full sync: send the watchlist, new candidate boards and waiting
    personal records, and pull. Raises when the database cannot be reached."""
    with _lock:
        local = store.connect()
        try:
            with clouddb.connect() as remote:
                push_boards(remote, local)
                _push_candidates(remote, local)
                summary = pull(remote, local)
        finally:
            local.close()
    personal.try_push()             # anything saved while offline
    if summary:
        from . import refresh       # deferred: refresh imports this module
        refresh.publish(summary)
    return summary


def refresh_if_stale(minutes: float = 30) -> str | None:
    """Sync unless one was tried in the last `minutes`; a failure is retried
    after 5, since a laptop that just woke may not be online yet. Never raises:
    returns the error text, and the caller carries on with the local copy."""
    if not clouddb.enabled() or time.monotonic() < _next_try:
        return None
    check_in(minutes)
    try:
        run()
    except Exception as exc:
        check_in(5)
        return f"{type(exc).__name__}: {str(exc).splitlines()[0] if str(exc) else ''}"
    return None


def check_in(minutes: float) -> None:
    """Let refresh_if_stale sync again after `minutes`."""
    global _next_try
    _next_try = time.monotonic() + minutes * 60


def keep_fresh(stop: threading.Event, after=lambda: None) -> None:
    """Until `stop` is set, sync whenever one is due, then call `after`. It
    looks every minute rather than sleeping for 30, so a computer waking from
    sleep catches up at once."""
    while not stop.wait(60):
        if clouddb.enabled() and time.monotonic() >= _next_try:
            refresh_if_stale()
            after()


def push_boards_soon() -> None:
    """Send a watchlist edit in the background; the next sync retries it."""
    if clouddb.enabled():
        threading.Thread(target=_push_boards_quietly, daemon=True).start()


def _push_boards_quietly() -> None:
    try:
        with _lock, clouddb.connect() as remote:
            local = store.connect()
            try:
                push_boards(remote, local)
            finally:
                local.close()
    except Exception as exc:
        print(f"watchlist not sent yet: {type(exc).__name__}", file=sys.stderr)


def main() -> int:
    summary = run()
    if summary is None:
        print("sync ok: no new refresh")
    else:
        print(f"sync ok: {summary['pulled']} postings ({summary['texts']} descriptions) | "
              f"{summary['new_count']} new | {summary['removed_count']} removed | "
              f"last run {summary['run_at']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
