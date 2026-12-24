"""Compare recent hosted refreshes: `python scripts/compare_refreshes.py [n]`.

For each of the last n runs (default 10), how many boards of each system were
read, and which failed in the cloud but not in the latest run from a machine.
Used to decide whether the cloud job can replace a local schedule.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import clouddb  # noqa: E402

_FETCHES = ("SELECT r.run_no, r.source, b.ats, c.name || ' (' || b.slug || ')' AS board, "
            "f.result FROM sourcing.board_fetches f "
            "JOIN sourcing.refresh_runs r ON r.id = f.run_id "
            "JOIN sourcing.boards b ON b.id = f.board_id "
            "JOIN sourcing.companies c ON c.id = b.company_id WHERE r.run_no = ANY(%s)")


def main() -> int:
    limit = int(sys.argv[1]) if len(sys.argv) > 1 else 10
    with clouddb.connect() as conn:
        runs = conn.execute(
            "SELECT * FROM sourcing.refresh_runs r WHERE EXISTS (SELECT 1 FROM "
            "sourcing.board_fetches f WHERE f.run_id = r.id) "
            "ORDER BY run_no DESC LIMIT %s", (limit,)).fetchall()
        fetches = conn.execute(_FETCHES, ([r["run_no"] for r in runs],)).fetchall()
    systems = sorted({f["ats"] for f in fetches})
    print(f"{'run':>5}  {'time (UTC)':<17}{'source':<9}{'scanned':>8}{'new':>6}{'removed':>9}  "
          + "  ".join(f"{s:<12}" for s in systems) + "(boards read / tried)")
    for r in runs:
        cells = []
        for s in systems:
            mine = [f["result"] for f in fetches if f["run_no"] == r["run_no"] and f["ats"] == s]
            cells.append(f"{sum(x != 'failed' for x in mine)}/{len(mine)}".ljust(12))
        print(f"{r['run_no']:>5}  {r['run_at']:%Y-%m-%d %H:%M} {r['source']:<9}"
              f"{r['total_scanned']:>8}{r['new_count']:>6}{r['removed_count']:>9}  "
              + "  ".join(cells))
    latest = {kind: next((r["run_no"] for r in runs if (r["source"] == "cloud") == kind), None)
              for kind in (True, False)}
    if None not in latest.values():
        failed = {kind: {f["board"] for f in fetches
                         if f["run_no"] == no and f["result"] == "failed"}
                  for kind, no in latest.items()}
        print("\nFailed in the cloud only: " + (", ".join(sorted(failed[True] - failed[False])) or "none"))
        print("Failed locally only:      " + (", ".join(sorted(failed[False] - failed[True])) or "none"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
