"""One-time copy of this machine's data into the hosted database.

    python scripts/migrate_to_neon.py            report only, writes nothing
    python scripts/migrate_to_neon.py --apply    copy

Copies the postings store in one transaction, then applications and answers
through the normal upload path. Safe to re-run: the postings half is skipped
once the database holds postings, and uploads are upserts by id. The local
files are only read, except that application and answer records gain an `id`
(the originals are kept as *.before-cloud).
"""

import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import clouddb, config, data, ingest, personal, store  # noqa: E402
from src.providers import locations                              # noqa: E402

_REMOVED_TEXT_CUTOFF = "-30 days"
_COLUMNS = ("id", "board_id", "company_id", "external_id", "title", "title_norm",
            "location", "remote", "work_mode", "salary_min", "salary_max",
            "salary_source", "min_years", "min_years_source", "url", "posted",
            "posted_at", "first_seen", "removed_at", "missed_runs", "meta_hash",
            "jd_hash", "changed_run", "description")


def _boards(local) -> dict[tuple, dict]:
    """{(ats, slug): {name, active}}: the watchlist, plus boards that were
    dropped from it but still have postings."""
    out = {(r["ats"], r["slug"]): {"name": r["company"], "active": False}
           for r in local.execute(
               "SELECT ats, slug, max(company) AS company FROM postings GROUP BY ats, slug")}
    for c in config.load_watchlist():
        if c.get("slug"):
            out[((c.get("ats") or "").lower(), c["slug"])] = {"name": c["name"], "active": True}
    return out


def _rows(local, boards: dict, run_no: int, places: list):
    ids = {}
    for lr in local.execute("SELECT ats, slug, job_id, name, kind FROM posting_locations "
                            "ORDER BY rowid"):
        ids.setdefault((lr["ats"], lr["slug"], lr["job_id"]), []).append((lr["name"], lr["kind"]))
    for r in local.execute(
            "SELECT *, removed_at IS NULL OR removed_at > "
            f"strftime('%Y-%m-%dT%H:%M:%S', 'now', '{_REMOVED_TEXT_CUTOFF}') AS keep_text "
            "FROM postings"):
        board, pid = boards[(r["ats"], r["slug"])], data.new_id()
        key = (r["ats"], r["slug"], r["job_id"])
        places += [(pid, i, n, k) for i, (n, k) in enumerate(ids.get(key, ()))]
        api_pay = r["salary_source"] == "api"
        meta = ingest.meta_hash({**dict(r), "salary_min": r["salary_min"] if api_pay else None,
                                 "salary_max": r["salary_max"] if api_pay else None})
        text = ingest._text(r["description"]) or None
        yield (pid, board["id"], board["company_id"], r["job_id"], ingest._text(r["title"]),
               data.role_key("", r["title"])[1], ingest._text(r["location"]),
               bool(r["remote"]), r["work_mode"], r["salary_min"], r["salary_max"],
               r["salary_source"], r["min_years"], r["min_years_source"], r["url"],
               ingest._text(r["posted"]) or None,
               r["posted_at"] or locations.parse_posted(r["posted"]),
               r["first_seen"], r["removed_at"], r["missed_runs"], meta,
               ingest.jd_hash(text), run_no, text if r["keep_text"] else None)


def copy_postings(conn, local) -> None:
    boards = _boards(local)
    ids = ingest.company_ids(conn, {b["name"] for b in boards.values()})
    for b in boards.values():
        b.update(id=data.new_id(), company_id=ids[b["name"]])
    ingest._copy(conn, "boards", ("id", "company_id", "ats", "slug", "active"),
                 ((b["id"], b["company_id"], *key, b["active"]) for key, b in boards.items()))
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO refresh_runs (id, run_at, source, total_scanned, "
            "new_count, removed_count, relisted_count) VALUES (%s,%s,'laptop',%s,%s,%s,%s)",
            [(data.new_id(), r["run_at"], r["total_scanned"] or 0, r["new_count"] or 0,
              r["removed_count"] or 0, r["relisted_count"] or 0)
             for r in local.execute("SELECT * FROM refresh_runs ORDER BY rowid")])
    run_no = conn.execute("SELECT max(run_no) AS n FROM refresh_runs").fetchone()["n"]
    places: list = []
    ingest._copy(conn, "postings", _COLUMNS, _rows(local, boards, run_no, places))
    ingest._copy(conn, "posting_locations", ("posting_id", "position", "name", "kind"), places)
    ingest._copy(conn, "location_observations", ("raw", "canonical", "kind", "seen", "last_seen"),
                 (tuple(r) for r in local.execute(
                     "SELECT raw, canonical, kind, seen, last_seen FROM location_observations")))
    ingest._set_primaries(conn, run_no)


def _count(conn, table: str) -> int:
    return conn.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"]


def main() -> int:
    apply = "--apply" in sys.argv[1:]
    local = store.connect()
    apps = personal.split_earlier(config.load_applications())
    answers, facts = config.load_history(), config.load_user_profile()
    boards = _boards(local)
    print("On this machine")
    print(f"  boards       {len(boards)} ({sum(b['active'] for b in boards.values())} on the watchlist)")
    for t in ("postings", "posting_locations", "location_observations",
              "candidate_boards", "refresh_runs"):
        print(f"  {t:<21} {local.execute(f'SELECT count(*) FROM {t}').fetchone()[0]}")
    print(f"  applications {len(config.load_applications())}, or {len(apps)} once earlier "
          "applications to the same job have their own record")
    held = [e for e in answers if personal.is_private(e.get("question", ""), facts)]
    print(f"  answers      {len(answers)}, of which {len(held)} stay local (EEO, form chrome)")
    fields = Counter(personal.is_private(f.get("question", ""), facts)
                     for a in apps for f in a.get("fields") or [])
    print(f"  form answers {sum(fields.values())}, of which {fields[True]} stay local")
    if not apply:
        print("Report only. Run again with --apply to copy.")
        return 0

    with clouddb.connect(timeout=30) as conn:
        conn.execute("SET search_path = sourcing")
        if _count(conn, "postings"):
            print("Postings are already in the database; skipping that half.")
        else:
            copy_postings(conn, local)
            conn.commit()
    print("Uploading applications and answers")
    print("  " + json.dumps(personal.push()))
    with clouddb.connect(timeout=30) as conn:
        print("In the database")
        for t in ("sourcing.companies", "sourcing.boards", "sourcing.postings",
                  "sourcing.posting_locations", "sourcing.location_observations",
                  "sourcing.refresh_runs", "applying.applications",
                  "applying.application_answers", "applying.answers"):
            print(f"  {t:<34} {_count(conn, t)}")
        size = conn.execute("SELECT pg_size_pretty(pg_database_size(current_database())) AS s")
        print(f"  size {size.fetchone()['s']}")
        unlinked = conn.execute(
            "SELECT c.name, a.title, a.applied_on FROM applying.applications a "
            "JOIN sourcing.companies c ON c.id = a.company_id "
            "WHERE a.posting_id IS NULL ORDER BY a.applied_on").fetchall()
        print(f"  applications not linked to a posting: {len(unlinked)}")
        for r in unlinked:
            print(f"    {r['applied_on']} {r['name']}: {r['title']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
