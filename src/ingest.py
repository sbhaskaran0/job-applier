"""Write one watchlist fetch into the hosted database (schema `sourcing`).

The hosted counterpart of `store.refresh_from_fetch`, with the same removal
rules, but nothing in it depends on whose search it is: no criteria, no
seniority flag, no qualifying counts. Those are worked out per user after the
sync (src/sync.py).

One transaction under one advisory lock, so two refreshes can never interleave
and a half-written run is never visible. The fetch is staged as keys + hashes
and the database picks out what changed; only those rows are written.
"""

import asyncio
import hashlib
import time
from datetime import datetime, timedelta, timezone
from uuid import uuid7

from .data import role_key
from .providers import locations, watchlist, workday
from .store import REMOVAL_GRACE, _enrich

_LOCK_KEY = 0x4A4F42  # "JOB"
_KEEP_FETCH_LOG = "90 days"
# Well inside the cloud job's 30-minute limit and its free daily allowance.
_DETAIL_MINUTES = 12
_KEEP_REMOVED_TEXT = "30 days"

_STAGE = """
CREATE TEMP TABLE stage (
  board_id uuid, external_id text, meta_hash text, jd_hash text,
  PRIMARY KEY (board_id, external_id)) ON COMMIT DROP;
CREATE TEMP TABLE incoming (
  id uuid, board_id uuid, company_id uuid, external_id text, title text,
  title_norm text, location text, remote boolean, work_mode text,
  salary_min double precision, salary_max double precision, salary_source text,
  min_years integer, min_years_source text, url text, posted text,
  posted_at text, meta_hash text, jd_hash text, description text,
  is_new boolean) ON COMMIT DROP;
CREATE TEMP TABLE incoming_locations (
  posting_id uuid, position integer, name text, kind text) ON COMMIT DROP;
"""
_INCOMING = ("id", "board_id", "company_id", "external_id", "title", "title_norm",
             "location", "remote", "work_mode", "salary_min", "salary_max",
             "salary_source", "min_years", "min_years_source", "url", "posted",
             "posted_at", "meta_hash", "jd_hash", "description", "is_new")


def _text(value) -> str:
    # Postgres text cannot hold NUL, and a JD occasionally carries one.
    return str("" if value is None else value).replace("\x00", "").strip()


def _hash(*parts) -> str:
    return hashlib.sha256("\x1f".join(_text(p) for p in parts).encode()).hexdigest()[:32]


def meta_hash(p: dict) -> str:
    """Everything the board sends except the description, which has its own
    hash because Workday re-reports known postings without it."""
    return _hash(p.get("title"), p.get("location"), bool(p.get("remote")),
                 p.get("salary_min"), p.get("salary_max"), p.get("url"),
                 p.get("posted"))


def jd_hash(text) -> str | None:
    text = _text(text)
    return _hash(text) if text else None


def _copy(conn, table: str, columns, rows) -> None:
    from psycopg import sql
    stmt = sql.SQL("COPY {} ({}) FROM STDIN").format(
        sql.Identifier(table), sql.SQL(", ").join(map(sql.Identifier, columns)))
    with conn.cursor() as cur, cur.copy(stmt) as copy:
        for row in rows:
            copy.write_row(row)


# --------------------------------------------------------------------------- #
# companies + boards
# --------------------------------------------------------------------------- #
def company_ids(conn, names) -> dict[str, str]:
    """{display name: company id}, creating the companies that are missing."""
    by_norm: dict[str, str] = {}
    for name in names:
        by_norm.setdefault(role_key(name, "")[0], name)
    if not by_norm:
        return {}
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO sourcing.companies (id, name, name_norm) VALUES (%s,%s,%s) "
            "ON CONFLICT (name_norm) DO NOTHING",
            [(uuid7(), name, norm) for norm, name in by_norm.items()])
    ids = {r["name_norm"]: r["id"] for r in conn.execute(
        "SELECT id, name_norm FROM sourcing.companies WHERE name_norm = ANY(%s)",
        (list(by_norm),))}
    return {name: ids[role_key(name, "")[0]] for name in names}


def push_watchlist(conn, companies: list[dict]) -> dict:
    """Make `boards.active` match watchlist.yaml, the file people edit.
    An empty list is a failure to read the file, never "drop every board"."""
    wanted = {((c.get("ats") or "").lower(), c.get("slug") or ""): c["name"]
              for c in companies if c.get("name") and c.get("slug")}
    if not wanted:
        return {"added": 0, "dropped": 0}
    have = {(r["ats"], r["slug"]): r for r in conn.execute(
        "SELECT b.ats, b.slug, b.active, c.name FROM sourcing.boards b "
        "JOIN sourcing.companies c ON c.id = b.company_id")}
    changed = {k: name for k, name in wanted.items()
               if k not in have or not have[k]["active"]
               or role_key(have[k]["name"], "")[0] != role_key(name, "")[0]}
    ids = company_ids(conn, changed.values())
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO sourcing.boards (id, company_id, ats, slug) "
            "VALUES (%s,%s,%s,%s) ON CONFLICT (ats, slug) DO UPDATE "
            "SET active = true, company_id = excluded.company_id",
            [(uuid7(), ids[name], *key) for key, name in changed.items()])
        dropped = [k for k, r in have.items() if r["active"] and k not in wanted]
        cur.executemany("UPDATE sourcing.boards SET active = false "
                        "WHERE ats = %s AND slug = %s", dropped)
    return {"added": len(changed), "dropped": len(dropped)}


def active_boards(conn) -> list[dict]:
    """The watchlist as the fetchers expect it, plus the database ids."""
    return conn.execute(
        "SELECT b.id, b.company_id, b.ats, b.slug, c.name FROM sourcing.boards b "
        "JOIN sourcing.companies c ON c.id = b.company_id "
        "WHERE b.active ORDER BY c.name, b.ats, b.slug").fetchall()


def workday_details(conn) -> dict[str, dict]:
    """{slug: {job_id: {has_text, location, posted}}}: which Workday postings
    already have their text, so the fetcher does not download it again."""
    out: dict[str, dict] = {}
    for r in conn.execute(
            "SELECT b.slug, p.external_id, p.location, p.posted "
            "FROM sourcing.postings p JOIN sourcing.boards b ON b.id = p.board_id "
            "WHERE b.ats = 'workday' AND b.active AND p.removed_at IS NULL "
            "AND p.description IS NOT NULL"):
        out.setdefault(r["slug"], {})[r["external_id"]] = {
            "has_text": True, "location": r["location"], "posted": r["posted"]}
    return out


# --------------------------------------------------------------------------- #
# ingest
# --------------------------------------------------------------------------- #
def ingest(conn, boards: list[dict], fetch: dict, source: str = "manual") -> dict:
    """Write one `fetch_all_with_status(boards)` result; commits. Returns counts."""
    conn.execute("SELECT pg_advisory_xact_lock(%s)", (_LOCK_KEY,))
    now = datetime.now(timezone.utc).replace(microsecond=0)
    last = conn.execute("SELECT max(run_at) AS t FROM sourcing.refresh_runs").fetchone()["t"]
    if last and now <= last:    # run times are compared to tell which rows are new
        now = last + timedelta(seconds=1)
    run = conn.execute(
        "INSERT INTO sourcing.refresh_runs (id, run_at, source, total_scanned) "
        "VALUES (%s,%s,%s,%s) RETURNING id, run_no",
        (uuid7(), now, source, len(fetch["postings"]))).fetchone()
    run_no = run["run_no"]
    by_key = {(b["ats"], b["slug"]): b for b in boards}

    rows: dict[tuple, dict] = {}
    for p in fetch["postings"]:
        board = by_key.get((p["ats"], p.get("slug", "")))
        if board and p.get("job_id"):
            rows[(board["id"], str(p["job_id"]))] = p

    conn.execute(_STAGE)
    _copy(conn, "stage", ("board_id", "external_id", "meta_hash", "jd_hash"),
          ((*key, meta_hash(p), jd_hash(p.get("description")))
           for key, p in rows.items()))
    conn.execute("ANALYZE stage")
    changed = conn.execute(
        "SELECT s.board_id, s.external_id, p.id, p.removed_at "
        "FROM stage s LEFT JOIN sourcing.postings p USING (board_id, external_id) "
        "WHERE p.id IS NULL OR p.removed_at IS NOT NULL "
        "OR p.meta_hash IS DISTINCT FROM s.meta_hash "
        "OR (s.jd_hash IS NOT NULL AND (p.description IS NULL "
        "    OR p.jd_hash IS DISTINCT FROM s.jd_hash))").fetchall()

    incoming, places, seen_as = [], [], []
    company_of = {b["id"]: b["company_id"] for b in boards}
    for c in changed:
        p = rows[(c["board_id"], c["external_id"])]
        pid = c["id"] or uuid7()
        text = _text(p.get("description")) or None
        e = _enrich({**p, "description": text or ""}, None)
        norm = locations.normalize(p.get("location") or "",
                                   remote_hint=bool(p.get("remote")))
        posted = _text(p.get("posted")) or None
        incoming.append((
            pid, c["board_id"], company_of[c["board_id"]], c["external_id"],
            _text(p.get("title")), role_key("", _text(p.get("title")))[1],
            _text(p.get("location")), bool(p.get("remote")), norm["work_mode"],
            e["salary_min"], e["salary_max"], e["salary_source"],
            e["min_years"], e["min_years_source"], p.get("url"), posted,
            locations.parse_posted(p.get("posted")), meta_hash(p), jd_hash(text),
            text, c["id"] is None))
        names = {d["name"]: d["kind"] for d in norm["locations"]}
        places += [(pid, i, n, k) for i, (n, k) in enumerate(names.items())]
        seen_as += [(raw, name, kind, now) for raw, name, kind in norm["observations"]]
    _copy(conn, "incoming", _INCOMING, incoming)
    _copy(conn, "incoming_locations", ("posting_id", "position", "name", "kind"), places)

    args = {"run": run_no, "now": now}
    # A row without text keeps what the stored text already told us.
    conn.execute(
        "UPDATE sourcing.postings p SET title=i.title, title_norm=i.title_norm, "
        "location=i.location, remote=i.remote, work_mode=i.work_mode, "
        "salary_min=CASE WHEN k.keep THEN p.salary_min ELSE i.salary_min END, "
        "salary_max=CASE WHEN k.keep THEN p.salary_max ELSE i.salary_max END, "
        "salary_source=CASE WHEN k.keep THEN p.salary_source ELSE i.salary_source END, "
        "min_years=CASE WHEN i.description IS NULL THEN p.min_years ELSE i.min_years END, "
        "min_years_source=CASE WHEN i.description IS NULL THEN p.min_years_source "
        "  ELSE i.min_years_source END, "
        "url=i.url, posted=coalesce(i.posted, p.posted), "
        "posted_at=coalesce(i.posted_at, p.posted_at), meta_hash=i.meta_hash, "
        "jd_hash=coalesce(i.jd_hash, p.jd_hash), "
        "description=coalesce(i.description, p.description), removed_at=NULL, "
        "missed_runs=0, is_primary=p.is_primary AND p.title_norm=i.title_norm, "
        "changed_run=%(run)s "
        "FROM incoming i CROSS JOIN LATERAL (SELECT i.description IS NULL "
        "  AND i.salary_source IS NULL AND i.salary_min IS NULL AS keep) k "
        "WHERE p.id=i.id AND NOT i.is_new", args)
    cols = ", ".join(c for c in _INCOMING if c != "is_new")
    conn.execute(
        f"INSERT INTO sourcing.postings ({cols}, first_seen, changed_run) "
        f"SELECT {cols}, %(now)s, %(run)s FROM incoming WHERE is_new", args)
    conn.execute("DELETE FROM sourcing.posting_locations l USING incoming i "
                 "WHERE l.posting_id = i.id AND NOT i.is_new")
    conn.execute("INSERT INTO sourcing.posting_locations (posting_id, position, name, kind) "
                 "SELECT posting_id, position, name, kind FROM incoming_locations")
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO sourcing.location_observations (raw, canonical, kind, last_seen) "
            "VALUES (%s,%s,%s,%s) ON CONFLICT (raw, canonical) DO UPDATE "
            "SET seen = sourcing.location_observations.seen + 1, "
            "last_seen = excluded.last_seen", seen_as)
    conn.execute("UPDATE sourcing.postings p SET missed_runs = 0 FROM stage s "
                 "WHERE p.board_id = s.board_id AND p.external_id = s.external_id "
                 "AND p.missed_runs > 0")

    _log_fetches(conn, run["id"], boards, by_key, fetch)
    removed, pending = _remove_missing(conn, run["id"], args, bool(boards))
    _set_primaries(conn, run_no)

    new = sum(1 for c in changed if c["id"] is None)
    relisted = sum(1 for c in changed if c["removed_at"] is not None)
    conn.execute("UPDATE sourcing.refresh_runs SET new_count=%s, removed_count=%s, "
                 "relisted_count=%s WHERE id=%s", (new, removed, relisted, run["id"]))
    conn.execute(f"DELETE FROM sourcing.board_fetches f USING sourcing.refresh_runs r "
                 f"WHERE r.id = f.run_id AND r.run_at < now() - interval '{_KEEP_FETCH_LOG}'")
    # The hash stays, so a client that already has the text keeps it.
    conn.execute(f"UPDATE sourcing.postings SET description = NULL WHERE description "
                 f"IS NOT NULL AND removed_at < now() - interval '{_KEEP_REMOVED_TEXT}'")
    conn.commit()
    return {"run_no": run_no, "run_at": now.isoformat(timespec="seconds"),
            "total_scanned": len(fetch["postings"]), "new_count": new,
            "changed_count": len(changed) - new - relisted,
            "removed_count": removed, "relisted_count": relisted,
            "pending_removal": pending, "boards": len(boards),
            "failed": len(fetch["errors"])}


def _log_fetches(conn, run_id, boards, by_key, fetch) -> None:
    outcome = {b["id"]: ("ok", None) for b in boards}
    for result, items in (("incomplete", fetch.get("incomplete", [])),
                          ("failed", fetch["errors"])):
        for item in items:
            board = by_key.get((item["ats"], item["slug"]))
            if board:
                outcome[board["id"]] = (result, _text(item.get("reason"))[:500])
    counts: dict = {}
    for p in fetch["postings"]:
        board = by_key.get((p["ats"], p.get("slug", "")))
        if board:
            counts[board["id"]] = counts.get(board["id"], 0) + 1
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO sourcing.board_fetches (run_id, board_id, result, reason, postings) "
            "VALUES (%s,%s,%s,%s,%s)",
            [(run_id, bid, result, reason, counts.get(bid, 0))
             for bid, (result, reason) in outcome.items()])


def _remove_missing(conn, run_id, args: dict, have_boards: bool) -> tuple[int, int]:
    """Same two passes as store.refresh_from_fetch: rows missing from a board
    that was read COMPLETELY, then rows of boards dropped from the watchlist.
    A failed or incomplete board proves nothing, so its rows are left alone."""
    grace = " ".join(f"WHEN '{ats}' THEN {n}" for ats, n in REMOVAL_GRACE.items())
    counts = conn.execute(
        "WITH hit AS (UPDATE sourcing.postings p SET missed_runs = p.missed_runs + 1, "
        f" removed_at = CASE WHEN p.missed_runs + 1 >= (CASE b.ats {grace} ELSE 1 END) "
        "   THEN %(now)s END, "
        f" is_primary = p.is_primary AND p.missed_runs + 1 < (CASE b.ats {grace} ELSE 1 END), "
        f" changed_run = CASE WHEN p.missed_runs + 1 >= (CASE b.ats {grace} ELSE 1 END) "
        "   THEN %(run)s ELSE p.changed_run END "
        " FROM sourcing.boards b JOIN sourcing.board_fetches f "
        "   ON f.board_id = b.id AND f.run_id = %(run_id)s AND f.result = 'ok' "
        " WHERE p.board_id = b.id AND p.removed_at IS NULL AND NOT EXISTS ("
        "   SELECT 1 FROM stage s WHERE s.board_id = p.board_id "
        "   AND s.external_id = p.external_id) "
        " RETURNING p.removed_at) "
        "SELECT count(removed_at) AS removed, count(*) - count(removed_at) AS pending "
        "FROM hit", {**args, "run_id": run_id}).fetchone()
    dropped = 0
    if have_boards:
        dropped = conn.execute(
            "UPDATE sourcing.postings p SET removed_at = %(now)s, is_primary = false, "
            "changed_run = %(run)s FROM sourcing.boards b WHERE b.id = p.board_id "
            "AND NOT b.active AND p.removed_at IS NULL", args).rowcount
    return counts["removed"] + dropped, counts["pending"]


def _set_primaries(conn, run_no: int) -> None:
    """Give every live company + title group without a primary posting one: the
    first found, ties broken by id. An existing primary is never replaced."""
    conn.execute(
        "UPDATE sourcing.postings p SET company_id = b.company_id, is_primary = false, "
        "changed_run = %s FROM sourcing.boards b "
        "WHERE b.id = p.board_id AND b.company_id <> p.company_id", (run_no,))
    conn.execute(
        "UPDATE sourcing.postings p SET is_primary = true, changed_run = %s FROM ("
        " SELECT DISTINCT ON (company_id, title_norm) id FROM sourcing.postings g "
        " WHERE removed_at IS NULL AND title_norm <> '' AND NOT EXISTS ("
        "   SELECT 1 FROM sourcing.postings q WHERE q.is_primary "
        "   AND q.company_id = g.company_id AND q.title_norm = g.title_norm) "
        " ORDER BY company_id, title_norm, first_seen, id) pick "
        "WHERE p.id = pick.id", (run_no,))


async def refresh(connect, source: str = "manual") -> dict:
    """Fetch every active board and ingest it. `connect` returns a connection;
    none is held open while the boards are being read."""
    with connect() as conn:
        boards = active_boards(conn)
        details = workday_details(conn)
    if not boards:
        raise RuntimeError("no active boards in the database")
    workday.STORED_DETAILS = lambda slug: details.get(slug, {})
    workday.HYDRATE_UNTIL = time.monotonic() + _DETAIL_MINUTES * 60
    try:
        fetch = await watchlist.fetch_all_with_status(boards)
    finally:
        workday.STORED_DETAILS = workday.HYDRATE_UNTIL = None
    with connect() as conn:
        return ingest(conn, boards, fetch, source)


def main() -> int:
    """`python -m src.ingest`: what the scheduled cloud job runs."""
    from . import clouddb
    summary = asyncio.run(refresh(lambda: clouddb.connect("APPLYER_INGEST_URL", 30),
                                  clouddb.setting("APPLYER_RUN_SOURCE", "manual")))
    print("ingest ok: " + " | ".join(f"{k} {v}" for k, v in summary.items()))
    return 0 if summary["failed"] < summary["boards"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
