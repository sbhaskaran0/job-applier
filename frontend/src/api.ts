import type {
  AccountStatus, ApplicationRecord, ApplicationStats, AssistSource, AssistTarget,
  ConnectionsPayload, ContextFile, Criteria, DocumentFile, Draft, DraftContent,
  DraftKind, DraftSummary, EEOStatus, ExactMatch, HistoryRow, LintResult,
  PastLetter, Posting, PostingDetail, Profile, ProfilesPayload, ResumeStatus,
  Status, TokenVerifyResult, WatchlistCompany,
} from './types'

async function get<T>(path: string): Promise<T> {
  const r = await fetch(path)
  if (!r.ok) throw new Error(`${path}: ${r.status} ${await r.text()}`)
  return r.json()
}

async function send<T>(path: string, method: string, body?: unknown): Promise<T> {
  const r = await fetch(path, {
    method,
    headers: body !== undefined ? { 'Content-Type': 'application/json' } : undefined,
    body: body !== undefined ? JSON.stringify(body) : undefined,
  })
  if (!r.ok) {
    let detail = ''
    try { detail = (await r.json()).detail } catch { /* non-JSON error body */ }
    throw new Error(detail || `${path}: ${r.status}`)
  }
  return r.json()
}

export const fetchStatus = () => get<Status>('/api/status')
export const fetchPostings = () =>
  get<{
    postings: Posting[]; last_refresh: string | null; note?: string
    hidden_by_criteria?: number
    // boards the last refresh could not fetch; `consecutive` counts failed runs in a row
    companies_failed?: { company: string; reason: string; consecutive?: number }[]
  }>('/api/postings')
// `stats` stays optional so callers that only want the array keep typechecking.
export const fetchApplications = () =>
  get<{ applications: ApplicationRecord[]; stats?: ApplicationStats }>('/api/applications')

// Records the company's response on one application (JOB-107). `key` is the
// opaque identity the GET stamps on each row — never construct one client-side.
export const setApplicationOutcome = (key: string, outcome: string, outcome_date = '') =>
  send<{ application: ApplicationRecord; stats: ApplicationStats }>(
    '/api/applications/outcome', 'POST', { key, outcome, outcome_date })
export const fetchProfile = () => get<Profile>('/api/profile')
export const fetchWatchlist = () => get<{ companies: WatchlistCompany[] }>('/api/watchlist')
export const fetchConnections = () => get<ConnectionsPayload>('/api/connections')

/* profiles (multi-user) */
export const fetchProfiles = () => get<ProfilesPayload>('/api/profiles')
export const activateProfile = (id: string) =>
  send<ProfilesPayload>('/api/profiles/activate', 'POST', { id })
export const createProfile = (name: string) =>
  send<ProfilesPayload>('/api/profiles', 'POST', { name })

/* EEO self-identification — statuses only; values never come back */
export const fetchEEO = () => get<EEOStatus>('/api/eeo')
export const saveEEO = (values: Record<string, string>) =>
  send<EEOStatus>('/api/eeo', 'PUT', { values })
export const removeEEO = () => send<EEOStatus>('/api/eeo', 'DELETE')

/* cloud account (M2 — local-only until the hosted backend exists) */
export const fetchAccount = () => get<AccountStatus>('/api/account')
export const verifyToken = (token: string) =>
  send<TokenVerifyResult>('/api/account/verify', 'POST', { token })

/* bug reports — local JSONL the daily dev-loop agent triages */
export const reportBug = (text: string, page: string) =>
  send<{ saved: boolean }>('/api/bug-report', 'POST', { text, page })

/* knowledge base paste + remove (wizard step 4) */
export const pasteContext = (text: string, kind: 'pasted' | 'story', title = '') =>
  send<{ saved: string; context_files: ContextFile[] }>(
    '/api/context/paste', 'POST', { text, kind, title })
export const deleteContext = (name: string) =>
  send<{ removed: string; context_files: ContextFile[] }>(
    `/api/context/${encodeURIComponent(name)}`, 'DELETE')

export async function addWatchlistCompany(url: string) {
  const r = await fetch('/api/watchlist', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ url }),
  })
  if (!r.ok) throw new Error((await r.json()).detail ?? 'could not add company')
  return r.json() as Promise<{ status: string; name?: string; ats?: string; slug?: string }>
}

export async function refreshPostings() {
  const r = await fetch('/api/refresh', { method: 'POST' })
  if (!r.ok) throw new Error((await r.json()).detail ?? 'refresh failed')
  return r.json() as Promise<{
    run_at: string
    total_scanned: number
    new_count: number
    removed_count: number
    relisted_count: number
    boards_failed: string[]
    // current: nothing newer to get · cloud: a cloud run just finished ·
    // pending: one is still going · local: boards were read from this computer
    how: 'current' | 'cloud' | 'pending' | 'local'
    why?: string | null // why no cloud run could be started
  }>
}

export const fetchCriteria = () => get<Criteria>('/api/criteria')
export const fetchPostingDetail = (url: string) =>
  get<PostingDetail>(`/api/posting?url=${encodeURIComponent(url)}`)

export async function updateCriteria(update: Partial<Criteria>) {
  const r = await fetch('/api/criteria', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(update),
  })
  if (!r.ok) throw new Error((await r.json()).detail ?? 'could not save criteria')
  return r.json() as Promise<Criteria>
}

export async function updateProfile(facts: Record<string, string>) {
  const r = await fetch('/api/profile', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ facts }),
  })
  if (!r.ok) throw new Error((await r.json()).detail ?? 'could not save profile')
  return r.json() as Promise<Profile>
}

export async function uploadFile(kind: 'resume' | 'context', file: File) {
  const form = new FormData()
  form.append('file', file)
  const r = await fetch(`/api/upload/${kind}`, { method: 'POST', body: form })
  if (!r.ok) throw new Error((await r.json()).detail ?? 'upload failed')
  return r.json()
}

export function formatSalary(p: Posting): string {
  if (!p.salary_listed || p.salary_min == null) return 'not listed'
  const k = (n: number) => `$${Math.round(n / 1000)}`
  if (p.salary_max != null && p.salary_max !== p.salary_min)
    return `${k(p.salary_min)}–${Math.round(p.salary_max / 1000)}k`
  return `${k(p.salary_min)}k`
}

export function formatYears(p: Posting): string {
  return p.min_years ? `${p.min_years}+ yrs` : '—'
}

export function monogram(name: string): string {
  return name.slice(0, 2)
}

export function agoHours(h: number | null): string {
  if (h == null) return 'never'
  if (h < 1) return `${Math.max(1, Math.round(h * 60))}m ago`
  if (h < 48) return `${Math.round(h)}h ago`
  return `${Math.round(h / 24)}d ago`
}

/* ---------------------------------------------------------------------------
   Document workspace (server/drafts_api.py, server/assist.py)
   Draft writes can fail with a structured body the editor must act on:
     409 {message, draft}                       save conflict -> conflictDraft(e)
     422 {message, lint, missing_overrides}     approval blocked -> approvalBlock(e)
     409 {message, mtime, content}              document changed -> documentConflict(e)
   --------------------------------------------------------------------------- */
export class ApiError extends Error {
  status: number
  detail: unknown
  constructor(status: number, message: string, detail: unknown) {
    super(message)
    this.status = status
    this.detail = detail
  }
}

async function call<T>(path: string, method = 'GET', body?: unknown): Promise<T> {
  const r = await fetch(path, {
    method,
    headers: body !== undefined ? { 'Content-Type': 'application/json' } : undefined,
    body: body !== undefined ? JSON.stringify(body) : undefined,
  })
  if (!r.ok) {
    let detail: unknown = null
    try { detail = (await r.json()).detail } catch { /* non-JSON error body */ }
    const msg = typeof detail === 'string' ? detail
      : (detail && typeof detail === 'object' && 'message' in detail)
        ? String((detail as { message: unknown }).message) : `${path}: ${r.status}`
    throw new ApiError(r.status, msg, detail)
  }
  return r.json()
}

/* 409 on a draft write: someone (usually the agent) saved a newer version. */
export function conflictDraft(e: unknown): Draft | null {
  if (e instanceof ApiError && e.status === 409 && e.detail && typeof e.detail === 'object'
      && 'draft' in e.detail) return (e.detail as { draft: Draft }).draft
  return null
}

/* 422 on approve: lint (or an incomplete answer page) blocks approval. */
export function approvalBlock(e: unknown):
  { lint: LintResult; missing_overrides: string[]; message: string } | null {
  if (e instanceof ApiError && e.status === 422 && e.detail && typeof e.detail === 'object'
      && 'lint' in e.detail) {
    return e.detail as { lint: LintResult; missing_overrides: string[]; message: string }
  }
  return null
}

/* 409 on a document / resume.txt write: the file changed on disk. */
export function documentConflict(e: unknown): { mtime: number; content: string } | null {
  if (e instanceof ApiError && e.status === 409 && e.detail && typeof e.detail === 'object'
      && 'mtime' in e.detail) return e.detail as { mtime: number; content: string }
  return null
}

/* Filter by job_slug, or by company/job_title/url (the server derives the
   slug with tailor.job_slug, the same identity tailoring uses). */
export const fetchDrafts = (q: { job_slug?: string; status?: string; kind?: string;
  company?: string; job_title?: string; url?: string } = {}) => {
  const p = new URLSearchParams(Object.entries(q).filter(([, v]) => v) as [string, string][])
  return call<{ drafts: DraftSummary[] }>(`/api/drafts${p.toString() ? `?${p}` : ''}`)
}
export const fetchDraft = (id: string) => call<Draft>(`/api/drafts/${id}`)
export const createBlankDraft = (kind: DraftKind,
  job: { company?: string; job_title?: string; url?: string } = {}) =>
  call<Draft>('/api/drafts', 'POST', { kind, ...job })
/* coalesce = editor autosave: folds into the user's own recent autosave
   version instead of adding one per pause (an agent write in between still
   409s). Explicit saves / pre-approve flushes pass coalesce=false. */
export const saveDraft = (id: string, base_version: number, content: DraftContent, note = '',
  coalesce = false) =>
  call<Draft>(`/api/drafts/${id}`, 'PUT', { base_version, content, note, coalesce })
/* Save conflict -> "Compare and merge": park my unsaved edits as the pending
   revision (draft.proposed, author 'user') and review them like an agent's. */
export const parkMyEdits = (id: string, based_on: number, content: DraftContent) =>
  call<Draft>(`/api/drafts/${id}/proposed`, 'POST', { based_on, content })
export const draftPdfUrl = (id: string) => `/api/drafts/${id}/pdf`
export const approveDraft = (id: string, override_rules: string[] = [], base_version?: number) =>
  call<{ draft: Draft; lint: LintResult; materialised: Record<string, unknown> }>(
    `/api/drafts/${id}/approve`, 'POST', { override_rules, base_version })
export const unapproveDraft = (id: string) => call<Draft>(`/api/drafts/${id}/unapprove`, 'POST', {})
export const restoreDraftVersion = (id: string, version: number, base_version?: number) =>
  call<Draft>(`/api/drafts/${id}/restore`, 'POST', { version, base_version })
export const applyProposed = (id: string, sel: { include?: string[]; include_keys?: string[] },
  base_version?: number) =>
  call<Draft>(`/api/drafts/${id}/proposed/apply`, 'POST', { ...sel, base_version })
export const discardProposed = (id: string) =>
  call<Draft>(`/api/drafts/${id}/proposed/discard`, 'POST', {})

export const lintText = (text: string, kind: 'answer' | 'cover_letter', company = '') =>
  call<LintResult>('/api/lint', 'POST', { text, kind, company })

export const fetchHistory = () =>
  call<{ rows: HistoryRow[]; hidden_noise: number; short_answer_chars: number }>('/api/history')
export const fetchExactAnswers = (question: string) =>
  call<{ question: string; key: string; matches: ExactMatch[] }>(
    `/api/history/exact?question=${encodeURIComponent(question)}`)
export const fetchPastLetters = () => call<{ letters: PastLetter[] }>('/api/cover-letters')

export const fetchDocuments = () =>
  call<{ groups: string[]; files: DocumentFile[];
    resume: ResumeStatus & { name: string; exists: boolean; mtime: number | null } }>('/api/documents')
export const fetchDocument = (name: string) =>
  call<DocumentFile & { content: string }>(`/api/documents/${encodeURIComponent(name)}`)
export const documentUrl = (name: string) => `/api/documents/${encodeURIComponent(name)}`
export const saveDocument = (name: string, content: string, base_mtime: number | null) =>
  call<DocumentFile>(`/api/documents/${encodeURIComponent(name)}`, 'PUT', { content, base_mtime })
export const createDocument = (name: string, folder = 'About you') =>
  call<DocumentFile & { content: string }>('/api/documents', 'POST', { name, folder })

export const fetchResumeText = () =>
  call<ResumeStatus & { content: string; mtime: number | null; exists: boolean }>('/api/resume/text')
export const saveResumeText = (content: string, base_mtime: number | null) =>
  call<ResumeStatus & { mtime: number }>('/api/resume/text', 'PUT', { content, base_mtime })
export const fetchResumeStatus = () => call<ResumeStatus>('/api/resume/status')
export const RESUME_PDF_URL = '/api/resume/pdf'

/* Live agent edit (sparkle). POST + server-sent events read off the fetch
   stream. Abort the signal to Stop: nothing is saved server-side.
   Events: start, delta {text}, reset {} (discard the streamed preamble: the
   agent is calling a tool), tool {name}, done {...}, error {message, draft?}. */
export interface AssistHandlers {
  onDelta: (text: string) => void
  onReset?: () => void
  onTool?: (name: string) => void
}
export interface AssistDone {
  text: string
  lint: LintResult
  draft?: Draft               // drafts: the new agent version (already saved)
  previous_version?: number   // drafts: Undo = restoreDraftVersion(id, previous_version)
  content?: string            // documents: the full new document text (not saved)
}

export async function streamAssist(
  url: string,
  body: { instruction: string; target: AssistTarget; base_version?: number;
    sources?: AssistSource[]; text?: string },
  handlers: AssistHandlers,
  signal?: AbortSignal,
): Promise<AssistDone> {
  const r = await fetch(url, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body), signal,
  })
  if (!r.ok || !r.body) {
    let detail = ''
    try { detail = (await r.json()).detail } catch { /* ignore */ }
    throw new ApiError(r.status, detail || `agent edit failed: ${r.status}`, detail)
  }
  const reader = r.body.getReader()
  const dec = new TextDecoder()
  let buf = ''
  for (;;) {
    const { value, done } = await reader.read()
    if (done) break
    buf += dec.decode(value, { stream: true })
    let idx: number
    while ((idx = buf.indexOf('\n\n')) >= 0) {
      const chunk = buf.slice(0, idx)
      buf = buf.slice(idx + 2)
      let event = 'message'
      let data = ''
      for (const line of chunk.split('\n')) {
        if (line.startsWith('event: ')) event = line.slice(7).trim()
        else if (line.startsWith('data: ')) data += line.slice(6)
      }
      const payload = data ? JSON.parse(data) : {}
      if (event === 'delta') handlers.onDelta(payload.text ?? '')
      else if (event === 'reset') handlers.onReset?.()
      else if (event === 'tool') handlers.onTool?.(payload.name ?? '')
      else if (event === 'error') throw new ApiError(409, payload.message ?? 'agent edit failed', payload)
      else if (event === 'done') return payload as AssistDone
    }
  }
  throw new Error('The agent edit ended without a result.')
}

export const draftAssistUrl = (id: string) => `/api/drafts/${id}/assist`
export const documentAssistUrl = (name: string) =>
  `/api/documents/${encodeURIComponent(name)}/assist`

/* The chat messages the UI sends after an approval / change request. Skills
   wait for exactly these strings, then call get_draft. */
export const approvedMessage = (id: string, v: number) => `[approved] draft ${id} v${v}`
export const changesRequestedMessage = (id: string, v: number, instruction: string) =>
  `[changes requested] draft ${id} v${v}: ${instruction.trim()}`

/* Text helpers shared by the editors and the revision view; they match
   src/drafts.py blocks(): ¶n = the n-th blank-line-separated block. */
export const splitBlocks = (text: string): string[] =>
  (text ?? '').trim().split(/\n\s*\n/).map((b) => b.trim()).filter(Boolean)
export const joinBlocks = (blocks: string[]) =>
  blocks.map((b) => b.trim()).filter(Boolean).join('\n\n')
export const wordCount = (text: string) => (text.match(/\S+/g) ?? []).length
