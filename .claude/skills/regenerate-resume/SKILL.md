---
name: regenerate-resume
description: Regenerate the base resume.docx and resume.pdf from the user's MASTER resume.txt (edited on Applyer's Resume page). Plans paragraph replace/delete ops against the base resume.docx so its text matches resume.txt while keeping the document's exact formatting, applies them, exports the PDF, and installs both as the profile's base resume. Never edits resume.txt. Use when the user asks to regenerate / rebuild / update the resume PDF, or when the Resume page shows the PDF as stale.
---

# Regenerate the resume from the master `resume.txt`

`resume.txt` in the active profile root is the user's **master copy** of their
resume. They edit it on Applyer's Resume page; nothing re-syncs it from the PDF
any more (`open_job` no longer touches it). This skill carries those edits into
the formatted documents: the base `resume.docx` (the template tailoring edits)
and `resume.pdf` (the default upload). The PDF is **stale** whenever
`resume.txt`'s mtime is newer than `resume.pdf`'s.

**Never modify `resume.txt` in this skill.** It is the source of truth; the
`.docx` and `.pdf` are derived from it.

## Tooling note (read first)

`regenerate_base_resume(edits)` applies replace/delete ops (the same ops as
`tailor_resume`, addressed by `read_resume_template` indices) to the base
`resume.docx` with its formatting preserved, exports the PDF (MS Word, then
docx2pdf, then LibreOffice) and installs both in the profile root. It installs
**nothing** unless the PDF export succeeds, and backs up the previous files to
`<data_dir>/resume_backups/<timestamp>-resume.{docx,pdf}` first. Do not edit
the `.docx` XML by hand, do not regenerate a resume from plain text, and do
not use `tailor_resume` for this (it writes per-job copies under `resumes/`).

## Workflow

1. **Locate the files.** `get_profile_paths()` → `root` (holds `resume.txt`,
   `resume.docx`, `resume.pdf`) and `data_dir`. Read `<root>/resume.txt` in
   full. If it does not exist, stop: there is no master copy to regenerate
   from. Note the mtimes of `resume.txt` and `resume.pdf` (shell `stat` /
   `Get-Item`) so the report can say whether the PDF was stale.
2. **Read the base structure.** `read_resume_template()` → indexed paragraphs
   `{index, text, style, is_bullet, is_empty}`. If it errors that no
   `resume.docx` exists, stop and tell the user to put their formatted
   `resume.docx` in the profile root: regeneration edits that document, it
   never creates one.
3. **Align by content, not by line.** `resume.txt` may have been extracted from
   a PDF originally, so its line breaks need not match the docx paragraphs
   (one bullet can wrap over two lines). Walk both in order, section by
   section (summary, each role, education, skills), and pair each docx
   paragraph with the resume.txt text it corresponds to. Ignore differences
   that are only whitespace, line wrapping or bullet glyphs (`•`, `-`, `▪`).
4. **Plan the ops** against the indexes from step 2:
   - Text changed → `{"op": "replace", "index": N, "text": "<new text>"}`
     (the paragraph keeps its style; only the span that differs from the old
     text is rewritten, so the unchanged prefix and suffix keep their runs'
     formatting, and text written into an empty paragraph takes the
     paragraph mark's font).
   - Paragraph removed from resume.txt → `{"op": "delete", "index": N}`.
   - Unchanged paragraphs get **no op**. Lightest touch: touch only what
     resume.txt actually changed.
   - **Paragraphs added in resume.txt have no insert op** (the tool only
     replaces and deletes). If resume.txt has more items in a section than the
     docx, do not squeeze or re-flow them into neighbouring paragraphs. Stop
     before step 5 and tell the user which lines cannot be placed: they add an
     empty paragraph (e.g. a bullet) in that spot in `resume.docx` once, then
     re-run.
   - **Mixed-format paragraphs:** a paragraph whose runs mix formatting (a bold
     "Skills:" label, a bold title with plain dates) keeps that mix when the
     edit is local (an append, a changed word). A rewrite that spans the
     format boundary puts the new middle text in the run where the change
     starts, so after such an edit say so in the report and check it. If only
     its unchanged part differs by whitespace, leave it alone.
   - **Verify the formatting, not just the text.** After step 5, check that
     each changed paragraph's runs carry the same font/size/bold as their
     neighbours (e.g. python-docx run properties), not only that the text
     matches. A text-only check missed a default-font bullet and an all-bold
     Skills line on 2026-12-20.
   - Copy the user's wording exactly from resume.txt. Do not polish, reorder,
     tailor or "fix" anything: this is a sync, not an edit.
5. **Regenerate.** `regenerate_base_resume(edits=<ops>)`. Check
   `edits_applied` against the number of ops and that `edit_errors` is empty.
   If `installed` is false, stop and report its `note` (Word / LibreOffice
   unavailable, or `resume.docx` held open by Word): the profile's resume files
   are unchanged. Errors in `edit_errors` with `installed: true` mean some ops
   did not apply; report them so the user can re-run after fixing.
6. **Verify.** `read_resume_template()` again and confirm the changed
   paragraphs now read as resume.txt does, and that `resume.pdf`'s mtime is now
   newer than `resume.txt`'s (no longer stale).
7. **Report** briefly: how many paragraphs were replaced / deleted, anything
   that could not be placed or may have lost mixed formatting, the backup
   path, and that per-job tailoring now starts from the regenerated base
   (`/tailor-application`). Earlier tailored resumes under
   `resumes/<job-slug>/` are untouched.

## Rules

- `resume.txt` is read-only here. If it contains something that looks wrong,
  mention it; do not change it.
- Truthful and verbatim: the docx text must equal resume.txt's, nothing added.
- Formatting comes from the base `resume.docx`; never build a resume from
  plain text and never edit document XML directly.
- The master text is copied as written: regeneration does not second-guess
  the user's own resume (role tense, dates, wording).
- **Terminal use** works the same way (no draft or approval step: the user
  asked for the regeneration). In the Applyer web UI the Resume page sends
  `/regenerate-resume`; keep the chat output to the short report.
