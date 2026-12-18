---
name: craft
description: Craft from blank — create EMPTY drafts for the user to write in Applyer's editor, with no agent-written text. `template <posting URL>` reads the posting and its application form and creates a blank cover letter plus an answers page listing every question (short fields pre-filled from exact past-answer matches only; essays and the letter left empty). `cover-letter [URL]` and `note [URL]` create a single blank draft, linked to the job when a URL is given. Use when the user wants to write an application themselves; use tailor-application or apply-to-job when they want the agent to draft.
---

# Craft from blank

You create **empty, reviewable drafts** (cards in the Applyer chat, edited in a
modal) so the **user** can write. You never write the content yourself: no
essay text, no letter text, no note text. The argument is a mode, then an
optional posting URL:

- `template <url>` (the URL is required): an application template.
- `cover-letter [url]`: one blank cover letter.
- `note [url]`: one blank note.

If the mode is missing or unrecognised, ask which of the three the user wants.
If `template` comes without a URL, ask for the posting URL.

## Job identity (all modes with a URL)

Drafts for a job are keyed by the same `(company, job_title, url)` identity as
tailoring, the prep sheet and `applications.json`, so pass the **same** three
values to every `create_draft` call. Get the exact role title from
`get_posting(url)` (its `title`) and the employer name from the posting or the
board URL, as they appear on the posting. If `get_posting` cannot resolve the
URL, use the `job_title` the `snapshot_job` receipt returns (template mode) or
ask the user (blank modes).

## `template <url>`

1. **Read the posting.** `get_posting(url)` for the title (and company, see
   above). You do not need to read the description closely: nothing is drafted.
2. **Read the form once.** `snapshot_job(url, company=<company>)`. It opens the
   posting, reads the form server-side and writes the prep file
   `<prep_dir>/<job-slug>.json` (`{url, company, job_title, ats, fields,
   jd_text}`). **Reuse that file; never call `read_form` / `open_job` again.**
   When the receipt carries `fields` (forms with no free-text field), use
   them; otherwise Read the prep file and take only its `fields`.
   - `status: "parked"` → no file was written. Tell the user why
     (`park_reason`) in one line and stop; offer `/craft cover-letter <url>`
     instead. A Workday posting is walked through entry and sign-in by
     `snapshot_job` itself (see apply-to-job's **Workday flow** for what the
     `auth_status` values mean); an auth park is reported, never retried here.
   - A `recaptcha_warning` is not a block. Ignore it.
3. **Split the fields.** Skip file inputs (resume / cover-letter uploads) and
   blank-label fields (react-select shadow inputs). Then:
   - **Essays** = fields with `multiline: true` (textarea / contenteditable /
     ARIA textbox), i.e. open free text.
   - **Short fields** = everything else (text inputs, selects, radios,
     checkboxes, comboboxes).
4. **Short fields: exact matches only.** For each short field call
   `find_exact_answer(label)`. It returns only past answers whose normalized
   label EQUALS this one ("Country*" == "Country"); a near miss is never
   returned, and you must never substitute one (no `search_history`, no
   `resolve_fields`, no profile guess, no picking an option yourself).
   - Use a match whose `scope` is `evergreen`, or `company` for this same
     company → `source: "exact"`, `value` = its answer.
   - A match whose `scope` is `conditional` (or `company` for a different
     employer) → `source: "confirm"`, same value: the user must confirm it.
   - No match → `source: "need"`, `value: ""`.
   - Several matches: prefer same company, then evergreen, then newest
     `date`. Put the match's `alternates` on the item.
   - Apply the bare-value rule (apply-to-job **Response style rules** 1): a
     demographic / eligibility value is the bare value, never a sentence.
5. **Create the answers page** — one draft listing **every** question:

   ```
   create_draft(kind="answers", company, job_title, url,
                status="blank", origin="template",
                content={"essays": [{"label": <verbatim label>,
                                     "limit_words": <int or null>,
                                     "text": "", "source": "not_started",
                                     "required": <bool>}, ...],
                         "short":  [{"label": <verbatim label>,
                                     "value": "...", "source": "exact|confirm|need",
                                     "options": [...], "alternates": [...],
                                     "required": <bool>}, ...]})
   ```

   - Keys are derived server-side from `label` with `data.label_key` (the same
     normalised label the prep sheet and history use); you may omit `key`.
   - `limit_words`: only when the label or form states a word limit
     ("200 words max" → 200); otherwise null. Never invent one.
   - `options`: the field's options from the prep file when it has them
     (native selects, radios); omit otherwise.
   - Every essay goes in with `text: ""`, `source: "not_started"`. **Never
     call the `answer-crafter` agent and never write essay text**, not even a
     suggestion.
6. **Create the blank cover letter:**
   `create_draft(kind="cover_letter", company, job_title, url, status="blank",
   origin="template", content={"text": ""})`.
7. **Final message: one line**, e.g. "Created a blank cover letter and an
   answers page with 9 questions (4 short fields filled from exact past
   answers); nothing is drafted." No field dumps, no draft text.

## `cover-letter [url]` and `note [url]`

`create_draft(kind="cover_letter" | "note", status="blank", origin="blank",
content={"text": ""} | {"markdown": ""})`, with `company` / `job_title` / `url`
when a URL was given (identity as above), else none (a standalone draft). Do
not read the posting beyond what the identity needs and do not draft anything.
Final message: one line saying the blank draft is ready.

## Rules

- **Nothing is drafted.** This skill writes no essay, letter or note text and
  never spawns `answer-crafter`. The user writes in the editor (where the
  sparkle button can call the agent on request).
- **Exact matches only** for short fields, via `find_exact_answer`. A near miss
  is never a candidate (a "...without visa sponsorship..." answer is not an
  answer to "Will you require visa sponsorship?").
- **No browser actions beyond `snapshot_job`**: no fills, no uploads, no
  submit. Creating a draft supersedes earlier drafts of the same kind for the
  job; say so if the result's `superseded` list is non-empty.
- **No waiting.** Blank drafts do not need approval to finish this skill. If
  the user later approves or requests changes on these drafts, that message
  belongs to whichever flow they start next (apply-to-job, apply-batch).
- **Terminal use (no Applyer web UI):** the drafts are still stored (path:
  `get_profile_paths().drafts_dir`); tell the user they can open them in
  Applyer, or reply in plain text with the answers they want and you record
  them with `propose_revision(draft_id, based_on=<current version>, content)`
  after `get_draft`.
