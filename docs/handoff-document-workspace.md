# Handoff: document workspace and draft editing

Build spec for the first part of the "whole pipeline inside Applyer" effort: editable drafts in chat, a Documents page, answer history, craft-from-blank and application templates. Written 2026-11-26 from the approved prototype.

**Reference design (Design canvas):** https://claude.ai/artifact/PLf4PvuV9VxcG7p4JXCPQS

The canvas is the visual and behavioural spec. Every artboard is an interactive HTML prototype built from `frontend/src/tokens.css` values, so colours, type, radii and spacing transfer 1:1. It is a reference, not code to copy: rebuild each screen as React components in the existing style (inline styles + the shared classes in `tokens.css`).

| Artboard | What it specifies |
|---|---|
| `Main` | Chat with draft cards; "Waiting on you" bar replacing Up next / Continue; `/craft` chip |
| `ChatEditor` | Cover letter editor **modal**: Write/Source, versions dropdown, writing checks rail, sparkle live-edit, Approve / Request changes |
| `Answers` | Application answers **modal**: one page of essay questions + short fields, past-answers sidebar |
| `ChatCompare` | Agent revision as a pull-request-style change set with per-paragraph Include switches |
| `Documents`, `NewDoc` | Documents page; blank document with live agent drafting |
| `AnswerHistory` | Read-only history grouped by company, General tile first |
| `Resume` | `resume.txt` master + PDF preview + Regenerate |
| `Postings` | Craft menu per posting and in the job description modal |
| `CraftBlank` | Blank cover letter with past-letters sidebar |
| `ChatCraft` | `/craft` picker; application template run in chat |
| `AnswersBlank` | Template answers page: questions listed, nothing written |
| `BatchReview` | One review across many jobs with per-job submit consent |
| `PanelStates` | Version history, "changed underneath you", tailored resume review, autonomous run record (earlier side-panel styling: rebuild these inside the modal shell) |

Follow `CLAUDE.md` throughout: file the work under the hand-filed epic in taskman (`JOB` project, resolve by title, never by a `JOB-*` number from a doc), and only close stories once verified.

---

## 1. Settled decisions

Treat these as decided. Do not reopen them without asking.

| Question | Decision |
|---|---|
| Where editors open | **Modals** centred over the current page (1080 to 1240px wide, full height minus 28px margin, scrim behind). Never a docked side panel. The Watchlist rail stays put. |
| Documents placement | New sidebar page **Documents**, between Applications and Profile. |
| Answer history placement | New sidebar page **Answer history**, after Documents. Read only for now. |
| Warnings | Listed in a checks rail, plus a small label beside the flagged paragraph or answer. No inline text marks. |
| Batch review | Step through one job at a time; every answer for that job on one page. |
| Past versions | Dropdown in the editor header. Restoring creates a new version; nothing is deleted. |
| Agent revisions | Shown like a GitHub PR: Conversation and Changes tabs, sentence-level diff per paragraph, an **Include** switch per changed paragraph, unchanged paragraphs collapsed. Applying writes a new version. No word-level tracked changes. |
| Past-answer relevance (no classifier yet) | Essay question: show **every** saved essay answer (answer > `SHORT_ANSWER_CHARS`), same company first, then newest. No match scores. Short/demographic field: show **only exact matches** on `data._normalize(question)`, plus that entry's `alternates`. A near miss is never shown as a candidate. |
| Approval | "Approve and continue" on a draft is what tells the agent to proceed. It replaces the Up next / Continue buttons. |
| Craft from blank | Available in chat (`/craft` chip and a pen button in the composer) and from each posting (row Craft menu and job description modal). Options: **Application template**, **Cover letter**, **Note**. There is no "blank application answers" option: questions are unknown until the form is read, so answers only come from a template. |
| Application template | A skill. The agent reads the posting and form, then creates an empty cover letter and an answer page listing every question. Short fields fill from exact matches only. It never drafts essays or the letter. |
| Live agent editing | A sparkle button in the top-right corner of every editing surface (letter, each answer, documents). Streams into the page, with Stop, Undo and Keep. |
| Salutation | The user's letters open with "To the <Company> Hiring Team,". Lint already allows this (`COVER_LINT_RULES["salutation_re"]`). |
| Editor library | **TipTap** (ProseMirror) with a Markdown extension for `.md` documents only. Cover letters, answers and `.txt` files use plain paragraph-block textareas, no toolbar. There is no editor dependency in `frontend/package.json` today. |

Out of scope (unchanged from the design brief): editing `.docx` in the browser, real-time collaboration, PDF editing, per-word tracked changes.

---

## 2. Data model: drafts

New module **`src/drafts.py`**. Storage: one JSON file per draft at `profiles/<id>/data/drafts/<draft_id>.json`, written atomically (temp + `os.replace`, same as other profile JSON). Resolve the dir through `profiles.active()` and expose it in `get_profile_paths`.

```jsonc
{
  "id": "d_20261126_8f3a",           // stable, URL-safe
  "kind": "cover_letter",            // cover_letter | answers | note | resume_tailoring
  "job": {                           // null for a standalone note
    "company": "Stripe",
    "job_title": "Product Manager, Stripe Business Network",
    "url": "https://…",
    "slug": "stripe-product-manager-stripe-business-network"   // tailor.job_slug()
  },
  "status": "draft",                 // blank | draft | approved | superseded
  "origin": "agent",                 // agent | blank | template
  "autonomous": false,               // true when created inside an autonomous run
  "current_version": 2,
  "versions": [
    {"v": 1, "author": "agent", "created_at": "…", "note": "first draft", "based_on": null,
     "content": { /* kind-specific, below */ }},
    {"v": 2, "author": "user",  "created_at": "…", "note": "edited ¶3",   "based_on": 1,
     "content": { }}
  ],
  "proposed": null,                  // a pending agent revision (see §4.4), or null
  "approval": null,                  // {"at", "version", "actor": "user"|"autonomous", "override_rules": ["CL-H09"]}
  "created_at": "…", "updated_at": "…"
}
```

Content by kind:

- `cover_letter`: `{"text": "<body only, letterhead stripped>"}`. Always pass through `tailor.strip_letterhead` on write.
- `answers`: keys are the same **normalized label** the apply-batch prep sheet uses, so a draft maps 1:1 onto a sheet.
  ```jsonc
  {"essays": [{"key": "why are you interested in stripe", "label": "Why are you interested in Stripe?*",
               "limit_words": 200, "text": "", "source": "not_started"}],   // not_started | crafted | history | agent_edit | user
   "short": [{"key": "country", "label": "Country*", "value": "United States",
              "source": "exact"}]}                                           // exact | confirm | typed | need
  ```
  `confirm` = an exact match whose history scope is `conditional`; the user must confirm it.
- `note`: `{"markdown": "…"}`.
- `resume_tailoring`: `{"changes": [{"op", "index", "before", "after", "label"}], "pdf_path": "…"}`. Shown as a list of changes plus the PDF; not editable as a document.

Rules the module enforces:

1. **Writes carry `base_version`.** A UI save with `base_version != current_version` raises a conflict carrying the current draft. Never last-write-wins.
2. **Agent writes never overwrite.** They go through `propose_revision` (see §4.4) when the user has edited since the agent's base version, otherwise they append a new version with `author: "agent"`.
3. **Status transitions:** `blank → draft` on first non-empty save; `draft → approved` only via `approve()`; `approved → draft` via undo-approve (allowed until the agent has consumed it); any → `superseded` only when a newer draft of the same `kind` for the same `job.slug` is created by a re-run (e.g. re-tailoring). Version changes never supersede.
4. **`approve()` lints server-side** (`tailor.lint_cover_letter` for letters, `tailor.lint_text(kind="answer")` per essay). HARD failures block unless `override_rules` lists every failing rule id. Answers also block while any essay is empty or any short field is `need`.
5. **On approval, materialise:**
   - cover letter: `tailor.save_cover_letter(..., force=bool(override_rules))` → `resumes/<slug>/cover_letter.{txt,docx,pdf}`.
   - answers: write each value into the job's prep sheet (`<prep dir>/<slug>.sheet.json`) with `confidence: "fill"`, and `data.save_answer` each essay (`scope="company"`, `company=job.company`) and each `typed` short answer (`scope="evergreen"`).

---

## 3. Backend

### 3.1 `src/data.py`

- **`find_exact_answer(question) -> list[dict]`**: entries whose `_normalize(question)` equals the input's, each with `alternates`. Short answers only (≤ `SHORT_ANSWER_CHARS`).
- **`is_noise_entry(entry) -> bool`**: true for captured form chrome, not answers. On the real `history.json` (201 rows) this is 11 rows: `Security code`, `security input 1…7`, `Start typing...`, `Search schools...`, `cards[<guid>][field0]`. Match on label patterns (placeholder-like labels ending in `...`, `security (code|input)`, bracketed GUID keys). `save_answer` must refuse these going forward; `search_history` and the history API exclude them. Add a one-off script under `scripts/` (like `repair_history_markup.py`) to drop existing noise rows, run only with the user's OK.

### 3.2 REST endpoints (`server/data_api.py`, prefix `/api`)

| Method | Path | Notes |
|---|---|---|
| GET | `/drafts?job_slug=&status=&kind=` | Summaries for cards and the posting's "Drafts for this job" line |
| GET | `/drafts/{id}` | Full draft incl. versions |
| POST | `/drafts` | Create blank: `{kind, company?, job_title?, url?}` → `status: "blank"`, `origin: "blank"` |
| PUT | `/drafts/{id}` | `{base_version, content, note?}` → new user version; **409** with the current draft on mismatch |
| POST | `/drafts/{id}/approve` | `{override_rules: []}` → **422** with the lint result when blocked |
| POST | `/drafts/{id}/unapprove` | Only while not yet consumed |
| POST | `/drafts/{id}/restore` | `{version}` → new version copying that content |
| POST | `/drafts/{id}/proposed/apply` | `{include: ["¶1", "¶3"]}` or `{include_keys: [...]}` for answers → merged new version, clears `proposed` |
| POST | `/drafts/{id}/proposed/discard` | |
| POST | `/drafts/{id}/assist` | **SSE** live agent edit, see §3.4 |
| POST | `/lint` | `{text, kind}` → wraps `lint_cover_letter` / `lint_text`. The editor calls it (debounced ~400ms) instead of reimplementing rules |
| GET | `/history` | Noise-filtered rows with `scope`, `company`, `date`, `alternates`, `is_essay` |
| GET | `/history/exact?question=` | `find_exact_answer` |
| GET | `/cover-letters` | Past letters for the sidebar: every `resumes/*/cover_letter.txt` (kind `sent`, mtime as date) plus `cover_letter_examples()["cover_letters"]` (kind `voice`). Letterhead stripped. Sort is client-side. |
| GET | `/documents` | Context files grouped: About you (`.md`), Past answers (`.txt`), Examples and samples (`.pdf`), plus `resume.txt`. Reuse `_context_files()` |
| GET | `/documents/{name}` | Text with `mtime`, or the raw PDF (`FileResponse`) for the viewer |
| PUT | `/documents/{name}` | `{content, base_mtime}` → 409 when the file changed underneath. `.md`/`.txt` only |
| POST | `/documents` | Create blank `{name, folder}`; `.md` only; same name hygiene as `context_paste` |
| GET/PUT | `/resume/text` | Master copy, `base_mtime` guarded |
| GET | `/resume/status` | `{pdf_stale, txt_mtime, pdf_mtime}` |

### 3.3 MCP tools (`src/mcp_server.py`, thin wrappers over `src/drafts.py`)

- `create_draft(kind, company, job_title, url, content, status="draft", origin="agent")` → `{draft_id, status, version}`
- `get_draft(draft_id)` → always the **current** version (the user may have edited it)
- `propose_revision(draft_id, based_on, content, note)` → becomes `proposed` when the user edited after `based_on`, else a new agent version
- `list_drafts(company, job_title, url)`
- `find_exact_answer(question)`

Approval is **not** an agent tool. The agent learns about it from the chat message the UI sends (§3.5). Autonomous runs call `create_draft(..., status="approved")`, which records `approval.actor = "autonomous"`.

### 3.4 Live agent edit (sparkle), `POST /drafts/{id}/assist`

Body: `{instruction, target}` where `target` is `{"paragraph": 1}`, `{"essay_key": "…"}`, `{"document": true}` or `{"whole": true}`. Runs a **separate one-shot** `claude_agent_sdk` query (not the chat session, so it never collides with a running turn or the browser lock):

- `model="opus"`, system prompt = body of `.claude/agents/answer-crafter.md`, tools limited to the read-only job-applier set (`search_context`, `search_history`, `get_cover_letter_examples`, `get_profile_field`, `lint_text`, `get_posting`).
- Context passed in: the draft's current content, the posting (when linked), the sources the user ticked in the editor (posting, `background.md`, `stories.md`, template, voice samples, answer history).
- Stream text deltas as SSE (`include_partial_messages=True`; confirm the installed SDK version supports it, else stream per completed text block).
- On completion the server lints, then appends a version with `author: "agent"`, `note: instruction`. The client's Undo calls `restore` with the previous version.
- Reuse `chat._connect_lock` around `connect()` (the Windows ARM64 concurrent-spawn crash applies here too).

### 3.5 Chat bridge (`server/chat.py`, `frontend/src/chat.ts`)

- Import `UserMessage` / `ToolResultBlock` and inspect tool results. When a result comes from `create_draft` or `propose_revision`, parse its JSON and send `{"type": "draft", "draft_id", "event": "created"|"revised"}`.
- `chat.ts`: a new `ChatMessage` variant `draft` that renders a **draft card** (title, kind tag, job, status pill, word count / answer progress) and fetches `/api/drafts/{id}`.
- **Approval resumes the agent:** after `POST /approve` succeeds, the UI sends the user message `[approved] draft <id> v<n>`. After "Request changes" it sends `[changes requested] draft <id> v<n>: <instruction>`. Skills wait for these strings and then call `get_draft`. Remove the "Up next / Continue" UI. The queue in `App.tsx` (the `/tailor-application` then `/apply-batch` chain) continues when the drafts the current turn produced are all approved.
- Keep messages small: the draft card carries ids only, never draft text (the 32 MiB `max_buffer_size` lesson).

### 3.6 Resume master copy: change of direction

Today `config.sync_resume_text_from_pdf()` overwrites `resume.txt` from `resume.pdf` when the PDF is newer, and `open_job` calls it at the start of every apply session (`src/browser.py` ~line 2062). With `resume.txt` as the master copy, that would silently discard the user's edits.

- Remove the call from `open_job`. Keep the function only for onboarding, when no `resume.txt` exists yet.
- "Regenerate resume" = a new skill `/regenerate-resume`: read `resume.txt`, `read_resume_template()`, emit replace/delete ops against the base `resume.docx`, save, `_export_pdf`. The PDF is stale whenever `resume.txt` mtime > `resume.pdf` mtime.
- Tailoring keeps reading the master text.

---

## 4. Skills

### 4.1 New: `/craft` (`.claude/skills/craft/SKILL.md`)

Arguments: `template|cover-letter|note`, then a posting URL (required for `template`).

- `template`: `get_posting` → `snapshot_job` (writes the prep file; reuse it, don't re-read the form) → split fields into essays (`multiline` / free-text) and short fields → `find_exact_answer` per short field (`exact`, or `confirm` when the match is `conditional`, else `need`) → `create_draft(kind="answers", status="blank", origin="template")` and `create_draft(kind="cover_letter", status="blank", origin="template", content={"text": ""})`. **Never** call `answer-crafter` and never write essay text. Final message: one line saying nothing is drafted.
- `cover-letter` / `note`: just `create_draft(..., status="blank", origin="blank")`.

### 4.2 Changes to existing skills

- **`tailor-application`:** after drafting, `create_draft(kind="cover_letter")` and `create_draft(kind="resume_tailoring")` instead of printing the letter. Wait for `[approved]` / `[changes requested]`. On changes, revise and call `propose_revision(based_on=<version the user saw>)`, then wait again. Call `save_cover_letter` only after approval (approval materialises it, §2 rule 5).
- **`apply-to-job`:** gather every crafted essay for the job into **one** `answers` draft (not one per question) and wait for `[approved]`. Short fields keep the existing cascade, but history reuse for them must go through `find_exact_answer` only.
- **`apply-batch`:** after Stage-A/B prep, create one `answers` draft (and letter draft if any) per job from each sheet. The consolidated upfront approval becomes the Batch review screen. Submit only jobs whose drafts are approved **and** whose per-job consent is ticked. Autonomous mode creates the drafts pre-approved (`approval.actor = "autonomous"`) so they can be inspected afterwards.
- **`answer-crafter` agent:** unchanged, but it must never call `create_draft` itself (keep it read-only); the calling skill owns draft writes.

---

## 5. Frontend

New files under `frontend/src/components/` (names are suggestions):

- **`DraftCard.tsx`**: chat card for each draft kind and status (`Blank` and `Superseded` render muted; superseded is struck through).
- **`DraftModal.tsx`**: the modal shell. Header (kind tag, job, status pill, versions dropdown, Write/Source, close), body, checks rail, footer. Esc closes. Focus is trapped while open.
- **`LetterEditor.tsx`**: paragraph-block textareas, salutation/sign-off detection, letterhead strip ("added from your profile on export"), Source view (raw text). Checks come from `/api/lint`. HARD failures show a "Fix in ¶n" link only for mechanical fixes (dash, parenthetical).
- **`AnswersEditor.tsx`**: essays (label, limit, response box with past-answers and sparkle buttons, word count, checks, provenance line) and the short-field grid with source badges `Exact match` / `Confirm` / `You` / `Needs you`.
- **`PastAnswersSidebar.tsx`**: left rail with two modes, driven by the focused field: essay (all essays, search + scope filters, preview, "Use for Qn" with Undo) or short (exact matches + earlier wordings, explicit "No exact match" empty state).
- **`PastLettersSidebar.tsx`**: same pattern for letters, from `/api/cover-letters`. Same company first, then newest; warnings for dashes, parentheticals, > 460 words; "Start from this letter" with Undo.
- **`RevisionReview.tsx`**: PR view. Diff by sentence within each paragraph (LCS; the prototype's implementation is in `ChatCompare.dc.html`), hunk header with +/− counts, a "Reverts your vN edit" warning when the agent's base predates a user edit, Include switches, Include all / Exclude all, collapsed unchanged paragraphs, apply box.
- **`AgentAssist.tsx`**: the sparkle popover (instruction field, quick prompts, Write live), streaming state banner (Stop), done banner (Undo / Keep). Read-only while streaming.
- **`DocumentsPage.tsx`**: file list by group, TipTap for `.md` (toolbar H1, H2, B, I, lists, link; Write/Markdown toggle), plain textarea for `.txt`, PDF viewer (iframe/object of `/api/documents/{name}`) marked View only, New document (`untitled.md` with filename + folder fields and the agent popover open).
- **`AnswerHistoryPage.tsx`**: filters (All / Long-form / Short fields; scope), search, company tiles (General tile first and highlighted; others by most recent answer date), detail pane with reuse rule text and "Editing saved answers comes later".
- **`ResumePage.tsx`** (reached from Documents): `resume.txt` editor + PDF preview, stale banner, Regenerate (sends `/regenerate-resume` to chat and shows the run state inline).
- **`CraftMenu.tsx`**: shared menu used on posting rows, in `JobDetailModal`, and in the chat composer picker.
- **`BatchReview.tsx`**: per the `BatchReview` artboard, rebuilt inside the modal shell.

Edits to existing files:

- `Sidebar.tsx`: add Documents and Answer history to `NAV`; Jobs badge "N to review" = count of drafts in `draft` status awaiting the user.
- `ChatPage.tsx`: render draft messages; replace the queue box with the "Waiting on you" bar ("Review N drafts" opens the first); add the `/craft` chip and the composer pen button.
- `PostingsPage.tsx` / `JobDetailModal.tsx`: Craft button per row, "Craft from blank" in the modal footer, "Drafts for this job" line from `GET /api/drafts?job_slug=`.
- `types.ts` / `api.ts`: `Draft`, `DraftSummary`, `DraftVersion`, `LintResult`, `HistoryRow`, `PastLetter`, `DocumentFile` and their fetchers.

States the UI must cover, all present in the canvas: empty/blank, agent streaming, done with Undo, HARD lint blocking with "Approve anyway", approved (read-only, Undo), changes requested (sent), revision pending, save conflict ("The agent saved vN while you were editing": Compare and merge / Keep mine as new version / Discard mine), autonomous record (read-only, "Approved by run").

---

## 6. Gotchas

- **Do not port the prototype's writing checks.** They are simplified stand-ins. The real rules are `COVER_LINT_RULES` (CL-H01..H12 HARD, CL-S01..S12 SOFT) and `lint_text`. Notably CL-H09 allows parentheses in the opener's first sentence, and the SOFT lexicon flags phrases the prototype's sample drafts use ("welcome the chance", "nearly zero", "rather than", "Thank you for your consideration"). Render rule ids and messages from `/api/lint`.
- **The MCP server is a separate process** (spawned by the CLI), so no in-process event bus can tell the web server a draft changed. Use the tool-result hook in `chat.py` for chat-originated changes, and refetch on modal open/focus, plus the 409 path, for everything else.
- **`resume.txt` direction flip**: see §3.6. This is the one change that can destroy user data if missed.
- **Normalisation must match**: exact matching, prep-sheet keys and answer-draft keys all use the same normalised label. Reuse `data._normalize`; do not write a second normaliser.
- **History noise**: until `is_noise_entry` lands, the exact-match lookup will happily return a one-digit "security code" answer.
- **Large payloads**: never put draft text, JDs or form dumps in WS messages (see `MAX_SDK_MESSAGE_BYTES` history in `chat.py`).
- **Profiles-less checkout / CI**: `src/drafts.py` must work against the `_scratch` placeholder profile (no `profile.yaml`), and approval materialisation must fail loudly there, not silently.
- **Letterhead**: never stored in draft text; `strip_letterhead` on every write.

---

## 7. Build order

Each milestone ends green on `pytest` and `npm run build`, with a tracker update per `CLAUDE.md`.

1. **Drafts core**: `src/drafts.py`, REST endpoints, MCP tools, `find_exact_answer`, `is_noise_entry`. Tests: version/conflict rules, status transitions, approve blocked by HARD lint unless overridden, materialisation to `resumes/<slug>/` and the prep sheet, exact match on decorated labels ("Country*" == "Country"), the 11 noise rows.
2. **Chat drafts + letter modal**: `draft` WS message, `DraftCard`, `DraftModal`, `LetterEditor`, `/api/lint` checks, versions + restore, approve/request-changes messages, remove Up next / Continue. Update `tailor-application`.
3. **Answers**: `AnswersEditor`, `PastAnswersSidebar` (essay vs exact), `AnswerHistoryPage`. Update `apply-to-job`.
4. **Revisions**: `propose_revision`, `RevisionReview`, save-conflict state.
5. **Craft from blank**: `POST /drafts`, `/craft` skill, `CraftMenu` in postings, modal and composer, `PastLettersSidebar`, `AnswersBlank` state.
6. **Live agent edit**: `/assist` SSE + `AgentAssist` on letters, answers and documents.
7. **Documents + resume**: `DocumentsPage` (TipTap), blank documents, `ResumePage`, `/regenerate-resume`, remove the PDF→txt sync from `open_job`.
8. **Batch + autonomous**: `BatchReview`, apply-batch drafts and consent, autonomous run records.

## 8. Acceptance checks (end to end)

- `/tailor-application <url>` produces two draft cards and no letter text in chat. Editing ¶3, then Approve, writes `resumes/<slug>/cover_letter.*` with the edited text, and the agent continues without any typed reply.
- A letter with an em dash cannot be approved until it's fixed or "Approve anyway" is ticked; the override is recorded on the draft.
- Request changes after a user edit opens the PR view with the user's paragraph flagged "Reverts your vN edit" and its switch off by default.
- Saving while the agent wrote a newer version shows the conflict state; nothing is lost on any of the three choices.
- On a form asking "Will you now or in the future require visa sponsorship?", the short field shows Needs you, and the history "…without visa sponsorship…" answer is not offered.
- `/craft template <url>` creates a blank letter and an answers draft whose questions match the form, with zero essay text written.
- Editing `resume.txt`, then starting an application, leaves the edit intact; the PDF shows stale until Regenerate runs.
- Answer history hides the 11 noise rows and lists General first.
