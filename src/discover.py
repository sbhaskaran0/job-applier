"""Headless startup discovery: `python -m src.discover`.

Pure Python — no LLM, no browser, no Claude session (same lane as src.refresh).
Enumerates candidate companies from company-list feeds (YC directory, Consider
VC portfolio boards and published ATS slug lists; config in discovery.yaml),
confirms each against the public ATS board APIs, counts roles passing the
job_criteria baseline, and records the result in the candidate_boards ledger
(data/postings.db). Regenerates data/discovery-latest.md proposing watchlist
additions — companies with ≥1 qualifying role that aren't on the watchlist yet.

Nothing is added to watchlist.yaml automatically: the curated watchlist stays
hand-approved. Point add_company at a proposed board to adopt it.

Two probe tiers, each with its own per-run budget so neither starves the other:
  - curated (YC + Consider): `max_probes_per_run`, re-probed after
    `reprobe_after_days`.
  - slug lists (~14,000 boards): `max_list_probes_per_run`. Never-probed boards
    go first, in the order the lists are written in discovery.yaml. A listed
    board with qualifying roles is re-probed after `reprobe_after_days`; one
    that was dead or had none waits `list_reprobe_idle_days`.

Incremental: whatever a run does not reach stays queued for the next run.
"""

import asyncio
import sys
import time
from datetime import datetime, timezone

import httpx

from . import config, store
from .providers import discovery as disc
from .providers import sluglists

DEFAULT_BUDGET = 250
DEFAULT_LIST_BUDGET = 500
DEFAULT_REPROBE_DAYS = 14
DEFAULT_LIST_IDLE_DAYS = 90
DEFAULT_REPORT_ROWS = 150


def _board_key(ats, slug) -> tuple:
    return ((ats or "").lower(), (slug or "").lower())


def current_watchset() -> set:
    """Boards on the watchlist right now, read from watchlist.yaml."""
    return {_board_key(c.get("ats"), c.get("slug"))
            for c in config.load_watchlist() if isinstance(c, dict)}


def _age_days(row: dict | None) -> float | None:
    """Days since the row was last probed; None when it never was."""
    if not row or not row.get("last_probed"):
        return None
    try:
        last = datetime.fromisoformat(row["last_probed"])
    except (ValueError, TypeError):
        return None
    return (datetime.now(timezone.utc) - last).total_seconds() / 86400


def _needs_probe(cand: dict, ledger: dict, reprobe_days: int) -> bool:
    row = ledger.get((cand["source"], cand["source_key"]))
    age = _age_days(row)
    if age is None or row.get("status") == "error":
        return True
    return age >= reprobe_days


def _select(candidates: list[dict], ledger: dict, reprobe_days: int,
            budget: int) -> tuple[list[dict], int]:
    """New candidates first, then stale ones (oldest probe first). Returns
    (to_probe, queued_count) after applying the per-run budget."""
    due = [c for c in candidates if _needs_probe(c, ledger, reprobe_days)]

    def sort_key(c):
        row = ledger.get((c["source"], c["source_key"]))
        # never-probed (no row / no last_probed) sort first via empty string
        return row["last_probed"] if row and row.get("last_probed") else ""

    due.sort(key=sort_key)
    if budget and budget > 0 and len(due) > budget:
        return due[:budget], len(due) - budget
    return due, 0


def _rows_by_board(ledger: dict) -> dict:
    """Freshest ledger row per (ats, slug), whichever source recorded it."""
    out: dict[tuple, dict] = {}
    for row in ledger.values():
        if not (row.get("ats") and row.get("slug")):
            continue
        key = _board_key(row["ats"], row["slug"])
        if key not in out or (row.get("last_probed") or "") > (out[key].get("last_probed") or ""):
            out[key] = row
    return out


def _select_listed(candidates: list[dict], ledger: dict, reprobe_days: int,
                   idle_days: int, budget: int) -> tuple[list[dict], int]:
    """The slug-list tier. A listed board counts as probed if ANY source has
    probed that board (a board first seen on a VC board is not fetched again
    under the list's name). Never-probed boards go first, in the order given
    (the order of the lists in discovery.yaml), then the stalest. A board with
    qualifying roles comes due after `reprobe_days`; a dead one or one with
    none after `idle_days`; a transient error is always due."""
    by_board = _rows_by_board(ledger)
    due: list[tuple[str, dict]] = []
    for c in candidates:
        row = (ledger.get((c["source"], c["source_key"]))
               or by_board.get(_board_key(c["ats"], c["slug"])))
        age = _age_days(row)
        if age is None:
            due.append(("", c))
            continue
        if row.get("status") == "error":
            wait = 0
        elif row.get("status") == "confirmed" and (row.get("qualifying") or 0) >= 1:
            wait = reprobe_days
        else:
            wait = idle_days
        if age >= wait:
            due.append((row["last_probed"], c))
    due.sort(key=lambda pair: pair[0])      # stable: keeps list order among the new
    picked = [c for _, c in due]
    if budget and budget > 0 and len(picked) > budget:
        return picked[:budget], len(picked) - budget
    return picked, 0


async def run() -> dict:
    started = time.monotonic()
    cfg = config.load_discovery_config()
    baseline = config.load_search_criteria().get("baseline", {})
    limits = cfg.get("limits") or {}
    budget = limits.get("max_probes_per_run", DEFAULT_BUDGET)
    list_budget = limits.get("max_list_probes_per_run", DEFAULT_LIST_BUDGET)
    concurrency = limits.get("probe_concurrency", 8)
    reprobe_days = limits.get("reprobe_after_days", DEFAULT_REPROBE_DAYS)
    idle_days = limits.get("list_reprobe_idle_days", DEFAULT_LIST_IDLE_DAYS)

    watchset = current_watchset()

    candidates, source_errors = await disc.gather_candidates(cfg)
    enumerate_seconds = round(time.monotonic() - started, 1)
    by_source: dict[str, int] = {}
    for c in candidates:
        by_source[c["source"]] = by_source.get(c["source"], 0) + 1

    curated = [c for c in candidates if not sluglists.is_list_source(c["source"])]
    # a listed board already on the watchlist has nothing to propose: no probe
    listed = [c for c in candidates if sluglists.is_list_source(c["source"])
              and _board_key(c["ats"], c["slug"]) not in watchset]

    ledger = store.load_candidates()
    probe_curated, queued_curated = _select(curated, ledger, reprobe_days, budget)
    probe_listed, queued_listed = _select_listed(listed, ledger, reprobe_days,
                                                 idle_days, list_budget)
    # curated first: its probes reach the semaphore ahead of the list tier's
    to_probe = probe_curated + probe_listed

    sem = asyncio.Semaphore(concurrency)
    breaker: dict[str, int] = {}
    results = []
    probe_started = time.monotonic()
    if to_probe:
        async with httpx.AsyncClient(timeout=disc._TIMEOUT,
                                     headers={"User-Agent": disc._UA},
                                     follow_redirects=True) as client:
            results = await asyncio.gather(*(
                disc.probe_candidate(client, c, baseline, watchset, sem, breaker)
                for c in to_probe))
    probe_seconds = round(time.monotonic() - probe_started, 1)
    skipped = sum(1 for r in results if r is None)
    results = [r for r in results if r is not None]

    conn = store.connect()
    try:
        for r in results:
            store.upsert_candidate(conn, r)
        conn.commit()
    finally:
        conn.close()

    def is_list(r):
        return sluglists.is_list_source(r["source"])

    return {
        "candidates_seen": len(candidates),
        "by_source": by_source,
        "probed": len(results),
        "probed_curated": sum(1 for r in results if not is_list(r)),
        "probed_listed": sum(1 for r in results if is_list(r)),
        "queued": queued_curated + queued_listed + skipped,
        "queued_curated": queued_curated,
        "queued_listed": queued_listed,
        "skipped_rate_limited": skipped,
        "source_errors": source_errors,
        "confirmed_this_run": sum(1 for r in results if r["status"] == "confirmed"),
        "dead_this_run": sum(1 for r in results if r["status"] == "dead"),
        "errors_this_run": sum(1 for r in results if r["status"] == "error"),
        "qualifying_this_run": sum(1 for r in results if r["status"] == "confirmed"
                                   and r["qualifying"] >= 1),
        "seconds": round(time.monotonic() - started, 1),
        "enumerate_seconds": enumerate_seconds,
        "probe_seconds": probe_seconds,
    }


# --------------------------------------------------------------------------- #
# report
# --------------------------------------------------------------------------- #
def _fmt_int(n) -> str:
    return f"{n:,}" if isinstance(n, int) else str(n)


def _cell(text) -> str:
    """Text safe inside one Markdown table cell (names come from outside)."""
    return " ".join(str(text or "").replace("|", "/").split())


def _one_row_per_board(confirmed: list[dict]) -> list[dict]:
    """A board can sit in the ledger under two sources (probed from a slug
    list, later seen on a VC board). Show it once: the curated source's row
    wins the attribution, then the most recent probe."""
    best: dict[tuple, dict] = {}
    for r in confirmed:
        key = _board_key(r["ats"], r["slug"])
        rank = (not sluglists.is_list_source(r["source"]), r.get("last_probed") or "")
        if key not in best or rank > best[key][0]:
            best[key] = (rank, r)
    return [r for _, r in best.values()]


def build_report(summary: dict) -> str:
    """Render data/discovery-latest.md from the full ledger (not just this run),
    so the report is a standing view of every confirmed candidate.

    "Already on the watchlist" is decided here, from watchlist.yaml as it is
    now — not from the flag stored when the board was probed, which goes stale
    the moment a proposal is adopted."""
    ledger = store.load_candidates()
    rows = list(ledger.values())
    watchset = current_watchset()
    limits = config.load_discovery_config().get("limits") or {}
    max_rows = limits.get("report_max_rows", DEFAULT_REPORT_ROWS)

    confirmed = _one_row_per_board([r for r in rows if r["status"] == "confirmed"])

    def on_watchlist(r):
        return _board_key(r["ats"], r["slug"]) in watchset

    proposals = sorted(
        [r for r in confirmed if r["qualifying"] >= 1 and not on_watchlist(r)],
        key=lambda r: (-r["qualifying"], -r["title_matched"], r["company"] or ""))
    on_wl = [r for r in confirmed if on_watchlist(r)]
    from_lists = sum(1 for r in proposals if sluglists.is_list_source(r["source"]))

    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    lines = [
        "# Startup discovery",
        "",
        f"Ran **{now}** — {summary['candidates_seen']:,} candidates enumerated, "
        f"{summary['probed']} probed this run "
        f"({summary['confirmed_this_run']} newly confirmed), "
        f"{summary['queued']} queued for next run.",
        "",
        f"## Proposed watchlist additions ({len(proposals)})",
        "",
        "_Confirmed boards with ≥1 role passing your baseline, not yet on the "
        "watchlist. Adopt one with `add_company <url>`._",
        "",
    ]
    if proposals:
        lines += [f"_{len(proposals) - from_lists} from a VC board or YC (a quality "
                  f"signal), {from_lists} from a published slug list only "
                  f"(`sluglist:` in the Source column)._", ""]
        shown = proposals[:max_rows] if max_rows and max_rows > 0 else proposals
        lines += ["| Company | Qualifying | Title-matched | Active | Source | Board URL |",
                  "|---|---|---|---|---|---|"]
        for r in shown:
            lines.append(
                f"| {_cell(r['company'])} | {r['qualifying']} | {r['title_matched']} | "
                f"{r['active_count']} | {_cell(r['source'])} | "
                f"{disc.board_url(r['ats'], r['slug'])} |")
        rest = proposals[len(shown):]
        if rest:
            rest_lists = sum(1 for r in rest if sluglists.is_list_source(r["source"]))
            lines += ["", f"_...and {len(rest)} more with {rest[0]['qualifying']} or "
                      f"fewer qualifying roles ({len(rest) - rest_lists} from a VC "
                      f"board or YC, {rest_lists} from a slug list only). Raise "
                      f"`limits.report_max_rows` in discovery.yaml to list them "
                      f"(0 = no cap)._"]
    else:
        lines.append("_None yet — run again after the queue drains, or add more "
                     "sources to discovery.yaml._")

    # source yield summary
    by_source: dict[str, dict] = {}
    for r in rows:
        s = by_source.setdefault(r["source"], {"seen": 0, "qualifying": 0})
        s["seen"] += 1
        s[r["status"]] = s.get(r["status"], 0) + 1
        if r["status"] == "confirmed" and r["qualifying"] >= 1:
            s["qualifying"] += 1

    lines += ["", "## Source yield (whole ledger)", "",
              "| Source | Probed | Confirmed | With qualifying roles | Unresolved | Dead | Error |",
              "|---|---|---|---|---|---|---|"]
    for src in sorted(by_source):
        s = by_source[src]
        lines.append(f"| {_cell(src)} | {s['seen']} | {s.get('confirmed', 0)} | "
                     f"{s['qualifying']} | {s.get('unresolved', 0)} | "
                     f"{s.get('dead', 0)} | {s.get('error', 0)} |")

    lines += ["", f"_{len(on_wl)} confirmed board(s) already on the watchlist "
              f"(counted, not proposed)._"]
    if summary.get("queued_listed") or summary.get("probed_listed"):
        lines += ["", f"_Slug lists: {summary.get('probed_listed', 0)} probed this "
                  f"run, {summary.get('queued_listed', 0)} still queued._"]
    if summary.get("skipped_rate_limited"):
        lines += ["", f"_{summary['skipped_rate_limited']} probe(s) skipped this run "
                  f"after an ATS kept failing; they stay queued._"]
    if summary["source_errors"]:
        lines += ["", "## Source errors", ""]
        for e in summary["source_errors"]:
            lines.append(f"- {_cell(e['source'])}: {_cell(e['reason'])}")
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    summary = asyncio.run(run())
    config.DISCOVERY_REPORT_PATH.write_text(build_report(summary), encoding="utf-8")
    # ASCII only: scheduled runs print to a cp1252 Windows console.
    print(f"discover ok: {summary['candidates_seen']:,} candidates | "
          f"{summary['probed']} probed ({summary['probed_curated']} curated, "
          f"{summary['probed_listed']} listed) | "
          f"{summary['confirmed_this_run']} confirmed "
          f"({summary['qualifying_this_run']} with qualifying roles) | "
          f"{summary['dead_this_run']} dead | {summary['errors_this_run']} errors "
          f"| {summary['queued']} queued ({summary['queued_listed']} listed) "
          f"| {summary['seconds']}s (enumerate {summary['enumerate_seconds']}s, "
          f"probe {summary['probe_seconds']}s) "
          f"-> {config.DISCOVERY_REPORT_PATH}")
    for src in sorted(summary["by_source"]):
        print(f"  source: {src} - {summary['by_source'][src]:,} candidates")
    for e in summary["source_errors"]:
        print(f"  source error: {e['source']} - {e['reason']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
