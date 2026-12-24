# Tracker updates pending

taskman answers `401 invalid bearer token` as of 2026-11-18 and
`TASKMAN_API_KEY` is not set in the shell, so the items below are NOT recorded
yet. Once the key is set, resolve existing issues by title with
`mcp__taskman__search_nodes` (`under: "JOB"`); do not treat `JOB-*` numbers in
repo docs as tracker keys (see CLAUDE.md). File new stories under the hand-filed
epic "Hand-filed session work (2026-10 fixes)", not dev-loop's "Loop backlog".

## CRITICAL: prioritize first (filed 2026-12-22)

taskman unreachable this session (connection refused, `TASKMAN_API_KEY` unset).
When filing, create a new hand-filed epic **"Apply-flow guardrails (critical)"**
(not dev-loop's "Loop backlog"), give every story below priority **urgent**, and
work them before any other open story. Origin: the 2026-12-22 autonomous
Greenhouse batch (Vercel / Tailscale / Airbnb). Most failures were procedural
(skill steps skipped), so the fix is to enforce those steps in the tools rather
than rely on prose instructions. Details of the run are in the
"Greenhouse batch incidents (2026-12-22)" section below.

| # | Story | Status | Notes |
|---|---|---|---|
| 1 | Stop `fill_many` / `fill_field` combobox Enter fallbacks from submitting the form | todo | `src/browser.py` ~L2787 (react-select: bare `keyboard.press("Enter")` when the option click throws) and ~L2854 (listbox type+Enter fallback). Wrap both in `_SUBMIT_GUARD_JS` like `_search_round`, or skip Enter when the widget's `aria-expanded` is false. Caused the Vercel premature submit (no resume, no EEO). Test: a fixture form whose option click raises must not fire a submit event. |
| 2 | `snapshot_job` / `read_form` report every file-upload slot with label + required | todo | Greenhouse hides file inputs; Tailscale's required "Cover Letter*" slot (and the Resume slot) never appeared in fields, so Stage B routed no letter and the first submit failed validation. Add `file_slots: [{label, required, target: resume|cover|other}]` to the receipt and count a required cover slot toward crafting-lane routing. |
| 3 | `create_draft(kind="cover_letter")` refuses when the posting has no cover-letter slot | todo | Enforces the skills' "No slot, no letter" rule in code (missed on Stedi 11-27, Clera 12-20). Check the job's prep file / last snapshot for a cover slot (file input labelled cover, or a cover-letter text field); refuse with a clear message otherwise, overridable only with an explicit `force` the user asks for. |
| 4 | `submit_application` pre-flight: refuse while a required field or required upload slot is empty | todo | Name the empty fields in the result (`status: "blocked_required"`) and do not click. Would have caught Tailscale's missing cover letter before the first click and replaces the skill's prose "uncovered required field parks the job". |
| 5 | Re-read and repair after every upload on Greenhouse (autofill race) | todo | Greenhouse "Autofill my application" rewrites fields asynchronously after a resume upload: First Name doubled to "SiddharthSiddharth" on all three jobs (Vercel went out that way despite `verified:true`), Airbnb education overwritten with UCSB Bachelor's 2020. `upload_resume` should wait for autofill to settle and return the fields it changed; text fills should clear before typing and re-verify after blur. |
| 6 | `detect_verification_gate`: require a text hint or >= 4 segmented boxes | todo | False positive on Tailscale (count 1, mode single, empty hint, field count unchanged) sent the run down the email-code path while the real blocker was a validation error. |
| 7 | `fill_verification_code`: fill segmented boxes by element, never by page focus | todo | Typed the first digit into the focused Postal/Zip field (zip became "8"), shifted the rest left, submit stayed disabled. Workaround that worked: `fill_many` each "security input N" by index. |

### Earlier pending items

| Story | Status | Notes |
|---|---|---|
| Workday sign-in: allow `myworkdaysite.com`, file ledger and registry per tenant | done | `workday_tenant_key`; unit-verified, no live run on that address yet |
| Test suite wrote a fake row into the real Workday account registry | done | `tests/test_stale_controls.py` now uses an in-memory registry; row removed, Capital One recorded |
| The unsuccessful run that parked at a `myworkdaysite.com` sign-in | todo | re-run after restarting Claude Code so the server loads the fix; record the outcome on the Workday live-validation story |

Stories from the 2026-10 fixes were filed on 2026-11-13 and are not pending.

### Document workspace (2026-11-26, spec `docs/handoff-document-workspace.md`)

File under a new hand-filed epic "Document workspace". All built in one
session and NOT committed yet: mark `in_review` until committed, `done` after.
Verified: `pytest` 537 passed, `npm run build` clean, headless-browser smoke
run against a throwaway profile, one real `/assist` call.

| Story | Status | Notes |
|---|---|---|
| Drafts core: `src/drafts.py`, REST, MCP tools, `find_exact_answer`, `is_noise_entry` | in_review | tests/test_drafts*.py; noise filter hides 12 rows on the real history (spec said 11; `Pick date...` is also a placeholder) |
| Chat draft cards + cover letter modal; Up next/Continue removed | in_review | approval sends `[approved] draft <id> v<n>`; queue moves on when the step's drafts are approved |
| Answers editor, past-answers rail, Answer history page | in_review | short fields reuse exact matches only; conditional matches block until confirmed |
| Agent revisions (PR view) + save-conflict state | in_review | conflicting user edits are parked as a reviewable proposal, nothing lost |
| Craft from blank: `/craft` skill, Craft menus, past-letters rail | in_review | |
| Live agent edit (sparkle) SSE on letters, answers, notes, documents | in_review | one real call verified on a note |
| Documents page (TipTap) + Resume master copy + `/regenerate-resume` | in_review | `open_job` no longer overwrites resume.txt; new `regenerate_base_resume` MCP tool |
| Batch review + apply-batch drafts/consent + autonomous records | in_review | consent message `[batch consent] submit: ...; fill only: ...`; not run against a live batch yet |
| One-off: drop the 12 noise rows from history.json | todo | `python scripts/drop_history_noise.py --apply`, only with the user's OK |
| Test hygiene: config path pinning leaked tests into the real profile | in_review | fixed `tests/test_cover_letter_lint.py`; stray test files removed from profiles/siddharth |

### Cover letters: check for a submission slot before drafting (2026-11-27)

File under the hand-filed epic "Hand-filed session work (2026-10 fixes)".

| Story | Status | Notes |
|---|---|---|
| Only craft a cover letter after confirming the form has somewhere to submit it | in_progress | skills updated 2026-12-20; `cover_slot` receipt signal still todo; see below |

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

**Progress 2026-12-20.** Missed a second time (Clera Agent PM: letter approved,
Ashby form had no cover slot). The skill half is done: `tailor-application`
step 1 now opens the form in its own tab and checks for a slot before any
letter work (no slot, resume only), and `apply-to-job` / `apply-batch` say
"no slot, no letter". Still todo: the `cover_slot: file|text|none` field on
the `snapshot_job` receipt (code change). Data point for the check below: on
Clera, uploading the resume into Ashby's "Autofill from resume" widget filled
the Resume field and revealed no cover slot.

**Check first:** whether Ashby, Lever or Greenhouse ever show a cover-letter
slot only after the resume upload or the autofill. If they do, the
pre-check must allow for that, or it could skip a letter the form actually
wants.

### Sourcing and Postings page (2026-12-15)

taskman was unreachable this session (connection refused), so these are
pending. File under the hand-filed epic, not the "Loop backlog" epic.

| Story | Status | Notes |
|---|---|---|
| Postings page: group roles by employer, search by employer | in_review | `frontend/src/components/PostingsPage.tsx`, `App.tsx`, `api.ts`; built and checked in a browser against the live store (231 roles, 60 employers); not committed |
| Postings page: tag employers whose board has failed 3+ refreshes | in_review | same files; uses `companies_failed[].consecutive` already in `/api/postings` |
| Discovery: VC (Consider) boards returned no companies, silently | in_review | boards now need a session handshake; fixed in `src/providers/discovery.py`, 7 tests in `tests/test_consider_handshake.py`, all 18 boards read live; boards are read one at a time because parallel reads get HTTP 405; not committed |
| Discovery: 16 more VC boards in `discovery.yaml` (18 total) | in_review | each read with the fixed code on 2026-12-15 |
| Discovery: import published ATS slug lists as a candidate source | in_review | `src/providers/sluglists.py`, `src/discover.py`, `discovery.yaml`, 24 tests in `tests/test_slug_lists.py`; two live runs probed 2,000 listed Ashby boards, 184 with a qualifying role; Greenhouse and Lever list probing verified by tests only; not committed |
| Discovery: report proposed companies already on the watchlist | in_review | membership now decided when the report is written (`build_report` in `src/discover.py`); report capped at 150 rows with VC/YC and list-only counts |
| Watchlist: adopt all discovery proposals (2026-12-17) | in_review | user asked for all of them; `watchlist.yaml` 104 to 429 boards in three commented groups; five that 404'd and one duplicate employer left out; refresh after the add gives 709 feed roles at 345 employers (was 231 at 60); not committed |
| Discovery: drain the remaining listed boards (about 10,600) | todo | about 22 runs at `max_list_probes_per_run: 500`; first live check of Greenhouse and Lever list probing happens here |
| Workday boards dark since 2026-11-16 (Cloudflare challenge on the list API) | todo | slow lane measured and ruled out 2026-12-15; needs a decision, see below |
| Workday: slow fetch lane with family scoping | canceled | built, then backed out: the Cloudflare hosts pass about one request per 8 minutes. Patch, 49 tests and request log parked in `docs/parked/workday-slow-lane/` |
| Cursor board 404 on Ashby for 16 runs | todo | slug `cursor` no longer resolves; repoint or drop from `watchlist.yaml` |
| Adopt new sourcing feeds from the 2026-12 research | todo | `docs/sourcing-research-2026-12.md` |

**Workday boards dark.** 15 of the 20 Workday boards have failed every refresh
since 2026-11-16 with `WorkdayError: http_429`. Measured 2026-12-15: the
response is a Cloudflare managed challenge (`cf-mitigated: challenge`, HTML
body), and it starts after about 8 list requests from this machine even at one
request per second, then persists for at least 40 seconds. A single request
succeeds. Capital One, Salesforce, Expedia, Etsy and Disney still fetch. The
list path (`_list_page` in `src/providers/workday.py`) has no retry or pacing,
so one challenged page fails the whole board. Removal is frozen while a board
fails, so 13,101 Workday rows are still marked active and 22 of the 231 roles
in the feed come from boards last read between 2026-11-15 and 2026-12-03.
`searchText` is not a way out: `"product manager"` in quotes on NVIDIA still
returned 1,222 of about 2,700 rows, so the search is fuzzy.

**Slow lane ruled out (2026-12-15).** Measured with 10-second spacing and long
quiet periods, the Cloudflare hosts pass about one request per 8 minutes;
job-detail requests and the sitemap are challenged the same way. A
family-scoped pass needs 150 to 250 list requests. Capital One, Salesforce and
Expedia are not behind Cloudflare. Open decision for the user: leave the 15
boards dark (and optionally retire their 7,796 stale rows or drop them from
the watchlist), apply the parked patch for the three open boards after
widening its family keywords, or try a one-request-a-day sitemap lane. Detail
in the research doc.

### Standalone deployment (2026-12-15, evaluation `docs/standalone-deployment.md`)

taskman was unreachable this session (connection refused), so these are
pending. File under a new hand-filed epic "Standalone deployment", not the
"Loop backlog" epic. Nothing here is built: every story is `todo`. The IDs in
the Notes column (S1, C3, P2 and so on) are row labels in the evaluation, not
tracker keys.

| Story | Status | Notes |
|---|---|---|
| Evaluate standalone deployment and write the roadmap | done | `docs/standalone-deployment.md`; documents only, not committed |
| **Phase 0, security** | | |
| Chat socket and API: reject other origins, require a per-launch token | todo | S1, S3. `server/chat.py:172` accepts any connection today |
| Restrict the chat agent to job-applier tools and the profile folder | todo | S2. `bypassPermissions` with every built-in tool today; use `tools=`, `disallowed_tools` and a `PreToolUse` hook |
| **Phase 1, cut the cord** | | |
| Run sessions on the user's API key instead of the Claude login | todo | C1. `ClaudeAgentOptions(env=...)`; test first, the docs give no example |
| Product-only runtime folder for skills and the agent; inline tools server | todo | C3. Pattern exists in `server/assist.py:146-153` |
| Keep engine transcripts and settings inside the app data folder | todo | C7. `CLAUDE_CONFIG_DIR`, shorter `cleanupPeriodDays`, drop `"user"` settings |
| Store the API key and Workday password in Windows Credential Manager | todo | S4 |
| Fill EEO fields inside the tool so the values never reach the model | todo | S5. Also correct the README wording and add a privacy notice |
| Separate data root from the code folder (`APPLYER_HOME`) | todo | P3. `src/profiles.py:33` |
| **Phase 2, package** | | |
| One installer with bundled Python and the prebuilt frontend | todo | P1. PyInstaller plus Inno Setup |
| Drive the installed Edge instead of downloading Chromium | todo | P2. `src/browser.py:2045`; needs a live bot-detection check |
| Single-instance launcher: free port, tray icon, app window | todo | P4. Also closes the stale-server problem |
| Update check against the private release page at launch | todo | P6 |
| Lock dependencies with hashes | todo | S7 |
| Test the packaged build on an ARM laptop | todo | P7 |
| **Phase 3, first run for a new person** | | |
| Wizard: API key entry and validation replaces the stub account step | todo | `server/data_api.py:620`; include a cost explanation and a spend meter |
| Onboarding skill: resume and pasted letters into `background.md` and `stories.md` | todo | backlog M3.1, not built |
| Neutral defaults: locations, title filter, watchlist, cover-letter rules | todo | `JobCriteriaCard.tsx:19`, `Onboarding.tsx:740`, `COMMON_METROS` in `PostingsPage.tsx`, `src/providers/watchlist.py:28` |
| Wizard: Connect Gmail step (Google sign-in, token in Credential Manager, mailbox shown and checked against the profile email) | todo | C4. Decided 2026-12-15: connect at setup, not paste-the-code. Needs one Google Cloud sign-in client and each user added as a test user |
| Bundled mail tools server with two narrow read-only tools; update the apply skills to use them | todo | C4. Verification code from a named sender; confirmation email for a named company. No whole-mailbox search |
| Confirm how long a Google sign-in lasts for an unverified project | todo | C4. Decides Google sign-in versus a Gmail app password |
| Standalone behaviour when a Workday widget cannot be operated | todo | C5. Park for the user; no Chrome lane |
| Setup checks for Word or LibreOffice, and Edge | todo | P5. Upload the `.docx` when no PDF export is available |
| Rename "Claude Code" in the UI to "Applyer, powered by Claude" | todo | C6. SDK branding rules |
| One profile per Windows account | todo | S6 |
| Setup acknowledgement on job-site terms; export-diagnostics button | todo | section 4 of the evaluation |
| **Phase 4, shared postings feed** | | |
| Daily hosted job that publishes a compressed feed of active postings | todo | must not apply one user's title filter; the store is 437 MB today |
| Client downloads the feed when newer, falls back to its own fetch | todo | |
| Settle the Workday fetch approach before the feed relies on it | todo | 15 of 20 Workday boards are blocked by a Cloudflare challenge (see the section above); a hosted fetcher may fare worse |
| **Tests to run before Phase 1** | | |
| Four engine unknowns | todo | API key through `env`; start-up without Git Bash; skills from a plugin folder with project settings excluded; Edge against bot checks |

### Resume replace keeps formatting (2026-12-20)

taskman was unreachable this session (connection refused). File under the
hand-filed epic, not the "Loop backlog" epic.

| Story | Status | Notes |
|---|---|---|
| Resume `replace` op keeps mixed formatting and the empty-paragraph font | done | `src/tailor.py` `_set_paragraph_text` rewrites only the changed span; empty paragraphs copy the paragraph mark's font. 4 tests in `tests/test_regenerate_resume.py`; base resume regenerated and checked (Garamond 12, bold "Skills:" only). Commit: see `git log` for "resume replace keeps formatting". |

### Workday widget gaps from the Capital One run (2026-12-21)

taskman was unreachable this session (connection refused). File under the
hand-filed epic, not the "Loop backlog" epic. Details in SESSION_HANDOFF.md,
2026-12-21 entry.

| Story | Status | Notes |
|---|---|---|
| `fill_repeating_section` reports Workday date spinbuttons `not_found` | todo | Capital One My Experience: start `not_found` for all four roles; `fill_many` on the Month/Year spinbuttons from `read_form` worked at once |
| Workday school search does not commit from the tool | todo | comma spelling found nothing; picker spelling is "University of California-Los Angeles" (now in `profile.yaml`, untested with the tool). Consider a short-prefix search plus pick from the visible results |
| Workday Country Phone Code chip reads back empty | todo | `uncommitted`, `observed_value: ""` while the "+1" chip shows; the existing D3 item |
| Workday text inputs report `verified: null` after fill | todo | name, address, postal code, LinkedIn; `read_form` reads them straight after |
| `submit_application` misses the Workday success page | todo | landed on `/jobTasks/completed/application` with "Application Submitted"; returned `attempted`, nothing auto-logged |
| 2026-11-13 Capital One record has `fields: []` | todo | Chrome-lane submits log no answers, so nothing reached history; consider capturing answers in the Chrome lane |

### Greenhouse batch incidents (2026-12-22, autonomous apply-batch)

taskman was unreachable this session (connection refused). File under the
hand-filed epic, not the "Loop backlog" epic.

| Story | Status | Notes |
|---|---|---|
| `fill_many` combobox fallback Enter submits a Greenhouse form | todo | **Severity high.** Vercel PM Agentic Observability was submitted mid-`fill_many` (after the SMS-consent combobox, index 28) before resume upload and optional EEO. Suspect `src/browser.py` ~L2787: react-select option click raises after the menu closed, then the bare `keyboard.press("Enter")` fallback hits a closed menu and submits. Wrap that Enter (and the listbox fallback ~L2854) in `_SUBMIT_GUARD_JS` like `_search_round`, or skip Enter when `aria-expanded` is false. Interim workaround used: upload resume first, fill required comboboxes last. |
| Greenhouse prefill doubles First Name ("SiddharthSiddharth") | todo | Seen on Vercel (confirmation email addressed "SiddharthSiddharth", fill had reported `verified:true`), Tailscale and Airbnb. Greenhouse resume-parse / applicant autofill writes fields asynchronously around our typing; resume upload also overwrote Airbnb's education block (UCSB Bachelor's 2020). Fix: fill text fields after the upload settles and clear before typing, then re-verify. |
| `snapshot_job`/`read_form` miss a required Greenhouse Cover Letter file slot | todo | Tailscale PM Workload Connectivity: "Cover Letter*" (Attach/Dropbox/Enter manually) was required but never listed in fields, so no letter was drafted; the first submit failed validation ("Cover Letter is required") and returned `attempted`. Surface file slots (label + required) in the snapshot receipt so Stage B can route a letter. |
| `detect_verification_gate` false positive (count 1, single, no hint) | todo | Same Tailscale page, before any real gate: reported present with count 1 / mode single / empty text_hint. Require a text hint or >=4 segmented boxes before reporting present. |
| `fill_verification_code` typed the first digit into the focused Postal/Zip field | todo | Segmented 8-box gate: zip became "8", boxes got digits 2-8 shifted left, submit stayed disabled and the tool errored. Workaround that worked: `fill_many` each box by index (Security code, security input 1..7), then refix zip. Tailscale submitted and confirmed after that. |
