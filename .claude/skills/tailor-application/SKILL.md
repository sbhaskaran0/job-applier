---
name: tailor-application
description: Generate a bespoke, tailored resume and cover letter for ONE job posting from the context knowledge base and the job text — on demand. Edits the user's resume.docx in place (reorder/re-emphasize/trim bullets, sharpen the summary) preserving its exact formatting, exports a PDF, and drafts a cover letter that matches the user's own writing voice from their past cover letters. Both go to the user as reviewable drafts (cards in the Applyer chat); the cover letter is saved under resumes/<job-key>/ when the user approves it, for the apply flow to pick up. Pass the job posting URL (or pasted posting text) as the argument. Use this only when tailoring is explicitly asked for — the normal apply flow uses the default resume.
---

# Tailor a resume + cover letter for one job

You drive the `job-applier` MCP server to produce a **bespoke resume and cover
letter for a single posting**. You are the reasoner — the tools read the base
document, apply the edits *you* decide, export PDFs, and persist artifacts. This
is an **on-demand** flow (JOB-6): it does **not** run on every application. The
argument is a job URL (or pasted posting text).

Two artifacts, one shared job identity: everything is stored under
`resumes/<job-key>/`, keyed off the SAME `(company, role)` identity
`applications.json` uses — so pass a **consistent** `company` / `job_title` /
`url` to every tool call in this flow. Use the exact role title and company as
they appear on the posting.

## Workflow

1. **Read the job.** If given a URL, `get_posting(url)` (or `open_job` +
   `get_job_text()`) to get the full description. If given pasted text, use it.
   Extract what the role actually values: the domain (fintech / AI / infra /
   payments…), the must-have skills, the seniority, the top 3–5 themes the JD
   keeps returning to. This is the substance you tailor toward — never invent
   experience the user doesn't have to match it.

   **Then check the application form for a cover-letter slot, before any
   letter work.** `get_posting` returns only the job description, never the
   form, so open the application form itself:
   `open_job(<application URL>, new_tab=True, company=...)` (its own tab, so a
   form already filled in another tab is not overwritten; on Lever the form is
   at `<url>/apply`), then `get_job_text()` for the visible page text. A slot
   is any of: a file input labelled "cover", a cover-letter text field, or a
   "Cover Letter" section the page text shows (Greenhouse's "Enter manually"
   option counts, even though pasting there is a manual step). Then
   `close_tab` that tab.
   - **Slot found** → tailor the resume and draft the letter as below.
   - **No slot** → **do not draft a cover letter.** Tailor the resume only,
     and tell the user up front that the form has nowhere to put a letter.
     Draft one anyway only if the user asks for it after hearing that.
   - **Can't tell** (pasted text with no application URL, a Workday or other
     sign-in wall, a form that will not load) → ask the user before drafting
     the letter instead of assuming one is wanted.
   Why: on 2026-11-27 (Stedi) and 2026-12-20 (Clera Agent PM) a letter was
   drafted, reviewed and approved, and then the Ashby form had no place for
   it. A resume upload into Ashby's "Autofill from resume" widget did not
   reveal a cover slot on Clera, so the form as first loaded is the answer
   for Ashby.

2. **Read the base resume.** Call `read_resume_template()`. It returns the base
   `resume.docx` as an indexed paragraph list (`index`, `text`, `style`,
   `is_bullet`). If it errors that no `resume.docx` exists, **stop and tell the
   user** to drop a `resume.docx` in the active profile's root (the base
   template tailoring edits in place) — do the cover letter alone if they still
   want it. `resume.txt` (profile root) is the user's **master copy**: if it is
   newer than `resume.pdf` (the Resume page shows the PDF as stale), the base
   `resume.docx` lags the user's latest edits, so tell the user and suggest
   running `/regenerate-resume` first. Never edit `resume.txt` here.

3. **Plan the resume edits.** Decide which bullets to **reorder** so the most
   JD-relevant experience comes first, which to **re-emphasize** (rewrite to
   foreground the JD's language/metrics — using facts already in the resume),
   which weak/off-target bullets to **drop**, and how to **sharpen the summary**
   for this role. Keep it truthful and grounded in `background.md`
   (`search_context` for specifics) — get role recency/tense right per the
   career timeline in the profile's `context/background.md` (present tense only
   for the current role there; its dates override resume text). Don't pad,
   don't fabricate numbers.
   - Express edits as ops against the paragraph indexes from step 2:
     `{"op":"replace","index":N,"text":"..."}` to rewrite a paragraph (keeps its
     formatting), `{"op":"delete","index":N}` to remove one. **Reordering** =
     `replace` the bullet texts into the new order; **trimming** = `delete` the
     least-relevant. Preserve every factual anchor (titles, dates, metrics).

4. **Apply the resume tailoring.** Call
   `tailor_resume(company, job_title, url, edits)`. Check `edits_applied` /
   `edit_errors`; it saves `resumes/<slug>/resume.docx` and exports
   `resume.pdf`. If `pdf_exported` is false, the `.docx` is still saved and the
   `note` explains why (e.g. Word unavailable) — tell the user they can upload
   the `.docx` or Save-As-PDF manually. Keep the op list and each touched
   paragraph's original text from step 2: the review draft in step 6 needs
   them.

5. **Gather the voice, then draft the cover letter** (only when step 1 found
   a cover-letter slot, or the user asked for a letter anyway). Call
   `get_cover_letter_examples()` — the user's own past cover letters (primary),
   writing samples (secondary), and **`responses`**: their past first-person
   answers to application questions (product/behavioral/strategy prompts), which
   are voice **and** substance. **Match their voice**: sentence rhythm,
   structure, level of formality, how they open and close — not a generic LLM
   cover-letter register. The exemplars supply the *voice*; the JD supplies the
   *substance* (why this company, which of the user's experiences map to this
   role) — and the `responses` often already contain the exact stories/metrics to
   draw on. First person, specific, results-oriented, no clichés. Also ground
   claims in `background.md` / `search_context` (the substance channel).

   **Who drafts and how.** Draft the letter by spawning the **`answer-crafter`**
   subagent (`subagent_type: "answer-crafter"`, `model: "opus"`), or in this
   session if it is already running Opus; ask it to **return the letter text
   only** (it must not save it: approval does that). Follow `context/cover_letter_template.md`
   in the active profile (via `search_context`). **No em dashes.** **Never type the
   letterhead** (name, address, phone, email, date): code renders it when the
   letter is saved. Start at the salutation, end with `Sincerely,` and the full
   name. Run `lint_text(text, kind="cover_letter")` and fix HARD failures before
   creating the draft. Treat SOFT findings as editing prompts.

6. **Hand both to the user as drafts — never print the letter in chat.** This
   is generative output, always gated; the draft cards are the review surface.
   - `create_draft(kind="cover_letter", company, job_title, url,
     content={"text": <letter, salutation to sign-off, no letterhead>})`,
     only when step 5 drafted one. With no cover-letter slot there is only the
     resume draft, and your one line says the form takes no letter.
   - `create_draft(kind="resume_tailoring", company, job_title, url,
     content={"changes": [{"op": "replace"|"delete", "index": N,
     "before": <original paragraph text>, "after": <new text, "" for a
     delete>, "label": <short locator, e.g. "Summary" or "Acme, bullet 2">},
     ...], "pdf_path": <tailor_resume's pdf_path, or "" if not exported>})`.
   Same `company` / `job_title` / `url` as every other call (one job
   identity). Each result carries `draft_id` and `version`; a non-empty
   `superseded` list means an earlier tailoring of this job was replaced, so
   mention it. Then post **one short line** (e.g. "Cover letter and resume
   changes are ready to review.") plus the resume-change summary if useful, and
   **end your turn: wait** for the user.

7. **Wait for the review, then act on it.** The Applyer UI sends exactly one
   of these chat messages per draft decision:
   - `[approved] draft <id> v<n>` → call `get_draft(<id>)` (this records that
     you acted on the approval). Approval itself already **materialised** the
     cover letter: the server saved `resumes/<slug>/cover_letter.txt` and
     `cover_letter.pdf` (letterhead rendered by code) from the version the user
     approved, including their own edits. **Do not call `save_cover_letter`.**
     If `approval.override_rules` is non-empty, note which HARD rules the user
     chose to override. A resume_tailoring approval writes nothing new (the
     tailored resume was saved in step 4); it just confirms it.
   - `[changes requested] draft <id> v<n>: <instruction>` → call
     `get_draft(<id>)` and revise **from its current content** (the user may
     have edited it; never from your own earlier text). Letter: redraft per the
     instruction with the same voice rules and `answer-crafter` spawn as step
     5, `lint_text`, then `propose_revision(<id>, based_on=<n>, content={"text":
     ...}, note=<one line: what changed>)`. Resume: re-plan the ops, re-run
     `tailor_resume` with the full revised op list (it always starts from the
     base), then `propose_revision` with the new `changes` and `pdf_path`. The
     result's `mode` is `appended` (new version) or `proposed` (the user edited
     after v<n>, so they review your change paragraph by paragraph); either
     way, post one line and **wait again**.
   Keep waiting until both drafts are approved (or the user says to stop).
   An `[approved]` for one draft while the other is still open: acknowledge in
   one line and keep waiting.

   **Terminal use (no Applyer web UI):** the user may instead reply in plain
   text: "approve" (or "looks good"), or the changes they want. A change
   request proceeds exactly as above (`get_draft`, revise, `propose_revision`
   with `based_on` = the current version, wait). If they ask to see a draft,
   print it from `get_draft` on request. A plain-text approval does **not**
   approve the draft in the store (approval is a UI action, not an agent tool),
   so nothing was materialised: call `get_draft`, then
   `save_cover_letter(company, job_title, url, text=<its current text>)`
   yourself. It lints and **may refuse** (`saved: false` with a `lint` block,
   nothing written; SOFT findings never block): fix the HARD failures,
   `propose_revision` the fix, and confirm with the user before saving again.
   Use `force=True` only with the user's explicit OK.

8. **Report.** Summarize: which bullets you reordered/re-emphasized/dropped, how
   you sharpened the summary, the cover-letter angle, and the saved paths
   (`resumes/<slug>/`, confirm with `get_job_artifacts`). Note that the next
   `/apply-to-job` or `/apply-batch` for this posting will **automatically**
   pick up these artifacts via `get_job_artifacts` (default resume is used for
   every other job).

## Rules
- **On-demand only.** Never run this as part of a normal apply unless asked.
- **No slot, no letter.** Check the application form for a cover-letter slot
  (step 1) before drafting a letter; never draft one for a form that cannot
  take it unless the user asks after being told.
- **Truthful tailoring.** Reorder, re-emphasize, and trim what's already true;
  never invent roles, dates, metrics, or skills to match a JD.
- **Match the base resume's voice — don't leave AI tells.** Rewritten bullets must
  read like the ones you didn't touch. Mirror the original's syntax and cadence:
  verb-led clauses, comma-joined, `-ing` result tails ("…resulting in / increasing
  …by ~X%"), the same metric phrasing and level of formality. Do NOT introduce
  em-dashes, parenthetical asides/lists, quoted words, colons splicing mid-bullet,
  or buzzy coinages ("0-to-1", "messy, ambiguous problem") if the base doesn't use
  them. Prefer the lightest touch: reorder by swapping original bullet texts
  verbatim, edit as few bullets as possible, and leave already-relevant bullets
  exactly as written. The tailored resume should be indistinguishable in style
  from the user's own — a reader should not be able to tell which bullets changed.
- **Preserve formatting.** Edits go through the `.docx` template in place — never
  regenerate a resume from plain text.
- **Match the user's writing** for the cover letter; it is gated through the
  draft card and saved by the user's approval, never by this skill (except the
  terminal plain-text fallback in step 7).
- **Never print draft text in chat** (letter or resume bullets); the cards
  carry the review. Revisions go through `propose_revision`, never a second
  `create_draft` (that would supersede the user's draft and its edits).
- **No em dashes in the cover letter either** (nor " -- "); it is a hard lint
  failure. Never type the letterhead; code renders it.
- **One identity.** Use consistent `company` / `job_title` / `url` across all
  calls so the resume, cover letter, and the apply-time lookup share one folder.
