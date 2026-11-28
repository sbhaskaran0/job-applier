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

### Cover letters: check for a submission slot before drafting (2026-11-27)

File under the hand-filed epic "Hand-filed session work (2026-10 fixes)".

| Story | Status | Notes |
|---|---|---|
| Only craft a cover letter after confirming the form has somewhere to submit it | todo | see below |

**Why.** On 2026-11-27 `/tailor-application` drafted a Stedi cover letter, the
user reviewed and edited it, and approving it rendered `cover_letter.pdf`. At
apply time the Stedi Ashby form turned out to have no cover-letter file slot
and no letter text field, so the approved letter was never sent. The work was
wasted, and the user was never told before reviewing it.

**Change the order of operations:**
- `/tailor-application`: before step 5 (draft the letter), read the
  application form (`get_posting` returns only the job description, so it
  needs an `open_job`/`read_form` or `snapshot_job` pass). Draft a letter only
  if there is a cover-letter slot: a file input labelled "cover", a
  cover-letter text field, or the Greenhouse "Enter manually" text option. With
  no slot, skip the letter, say why in the report, and still tailor the resume.
- `/apply-batch` Stage B/B.5: add a cover-letter-slot signal to the
  `snapshot_job` receipt (e.g. `cover_slot: file|text|none`) next to
  `freetext_count`, so routing never drafts a letter for a job whose snapshot
  shows `none`.
- `/apply-to-job`: the same check before any letter is drafted.
- Keep the existing fallbacks: a file slot gets the PDF, a text field gets
  `cover_letter_text`, and Greenhouse "Enter manually" stays a manual step.

**Check first:** whether Ashby, Lever or Greenhouse ever show a cover-letter
slot only after the resume upload or the autofill. If they do, the
pre-check must allow for that, or it could skip a letter the form actually
wants.
