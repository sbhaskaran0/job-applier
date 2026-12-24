# Workday slow fetch lane (parked 2026-12-15)

Built, tested, then backed out. It is not applied to the tree.

**Why parked:** the lane paces requests to Workday boards so the Cloudflare
challenge is not triggered. Measured on 2026-12-15, the Cloudflare-fronted
hosts pass about one request every 8 minutes from this machine, and a
family-scoped pass needs 150 to 250 list requests. Applied as it is, the lane
would defer those boards every day without ever reading them. Measurements and
the remaining options are in `docs/sourcing-research-2026-12.md`, section
"Workday boards are dark".

**Contents**

- `workday-slow-lane.patch`: changes to `src/providers/workday.py`,
  `src/providers/watchlist.py`, `src/refresh.py`, `src/store.py`,
  `server/data_api.py` and two existing test files. Adds a process-wide
  request pacer, bounded retry on a challenge, deferral that is not counted as
  a board failure, job-family scoping with a per-board `families:` override in
  `watchlist.yaml`, retiring rows that fall out of scope, a Refresh button
  that skips Workday, and the `--no-workday`, `--workday-only` and
  `--workday-budget-min` flags. It migrates `data/postings.db` to schema v6
  (four nullable columns).
- `test_workday_lane.py`: 49 tests for the lane. Belongs in `tests/` once the
  patch is applied.
- `request-log.jsonl`: every measurement request, with status and headers.

**Renumber first:** the store reached schema v6 with other columns on
2026-12-23, so this patch's migration must become v7, and `git apply` will no
longer succeed on `src/store.py` unchanged.

**To apply:** `git apply docs/parked/workday-slow-lane/workday-slow-lane.patch`,
then copy the test file into `tests/`. `git apply --check` passed on
2026-12-15; with the patch applied all 34 test suites passed.

**Known gap before any use:** the default family keywords drop real matches.
All 20 of Expedia's title-matched roles sit under "Technology Group" and were
dropped in a dry run; Salesforce lost 3 of 24.
