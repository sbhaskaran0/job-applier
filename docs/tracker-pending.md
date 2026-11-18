# Tracker updates pending

taskman answers `401 invalid bearer token` as of 2026-11-18 and
`TASKMAN_API_KEY` is not set in the shell, so the items below are NOT recorded
yet. Once the key is set, resolve existing issues by title with
`mcp__taskman__search_nodes` (`under: "JOB"`); do not treat `JOB-*` numbers in
repo docs as tracker keys (see CLAUDE.md). File new stories under the hand-filed
epic "Hand-filed session work (2026-10 fixes)", not dev-loop's "Loop backlog".

| Story | Status | Notes |
|---|---|---|
| Workday sign-in: allow `myworkdaysite.com`, file ledger and registry per tenant | done | `workday_tenant_key`; unit-verified, no live run on that address yet |
| Test suite wrote a fake row into the real Workday account registry | done | `tests/test_stale_controls.py` now uses an in-memory registry; row removed, Capital One recorded |
| The unsuccessful run that parked at a `myworkdaysite.com` sign-in | todo | re-run after restarting Claude Code so the server loads the fix; record the outcome on the Workday live-validation story |

Stories from the 2026-10 fixes were filed on 2026-11-13 and are not pending.
