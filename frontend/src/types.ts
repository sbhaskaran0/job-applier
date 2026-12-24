export type Page =
  | 'chat' | 'postings' | 'applications' | 'documents' | 'history' | 'profile' | 'connections'

export interface Posting {
  company: string
  title: string
  location: string
  // JOB-138: the board named only a country, so this posting passed the
  // location baseline on "we don't know where" rather than on a match.
  location_indeterminate?: boolean
  locations: string[]
  work_mode: 'remote' | 'hybrid' | 'onsite'
  remote: boolean
  salary_min: number | null
  salary_max: number | null
  salary_listed: boolean
  min_years: number | null
  url: string
  first_seen: string
  posted_at: string | null
  is_new: boolean
  already_applied: boolean
  ats: string
  snippet: string
}

export interface PostingDetail {
  url: string
  found: boolean
  source: 'store' | 'live'
  description?: string
  title?: string
  note?: string
}

export interface Criteria {
  titles: string[]
  search_titles: string[]
  locations: string[]
  acceptable_seniority: string[]
  excluded_seniority: string[]
  salary_floor: number | null
  date_posted_days: number | null
  remote_ok: boolean
  yoe: [number, number]
}

export interface ApplicationRecord {
  company: string
  job_title: string
  url: string
  date: string
  status: 'submitted' | 'manual_submission' | 'attempted' | 'parked' | string
  fields?: { question: string; answer: string }[]
  // JOB-107: orthogonal to `status` — did the company ever come back? Optional
  // because records logged before outcomes existed carry neither field; every
  // reader defaults a missing outcome to 'none'.
  outcome?: string
  outcome_date?: string
  // Opaque row identity stamped by the API; the target of a POST /applications/outcome.
  key?: string
}

export interface ApplicationCompanyStats {
  submitted: number
  responded: number
  by_outcome: Record<string, number>
}

export interface ApplicationStats {
  total: number
  submitted: number
  responded: number
  // responded / submitted as a fraction. 0.0 is a real answer, not "no data".
  response_rate: number
  by_outcome: Record<string, number>
  by_company: Record<string, ApplicationCompanyStats>
}

export interface WatchlistCompany {
  name: string
  ats: string
  slug: string
  active: number
  qualifying: number
}

export interface Connection {
  id: string
  name: string
  mono: string
  required: boolean
  connected: boolean
  short: string
  desc: string
}

export interface ConnectionsPayload {
  connections: Connection[]
  gmail_account: string | null
  note: string
}

export interface ContextFile {
  name: string
  kind: string
  size: number
}

export interface Profile {
  facts: Record<string, string>
  eeo_fields_present: string[]
  completeness: number
  resume_pdf: boolean
  resume_docx: boolean
  context_files: ContextFile[]
  profile_id: string
  profile_dir: string
  created: string
}

export interface ProfileSummary {
  id: string
  name: string
  applications: number
  completeness: number
  resume: boolean
  last_used: string | null
  created: string | null
  active: boolean
}

export interface ProfilesPayload {
  profiles: ProfileSummary[]
  active_id: string | null
}

export type EEOFieldStatus = 'set' | 'prefer_not' | 'not_set'

export interface EEOStatus {
  present: boolean
  fields: { key: string; label: string; status: EEOFieldStatus }[]
}

export interface AccountDevice {
  label: string
  created: string
  last_used: string
  current: boolean
}

export interface AccountStatus {
  linked: boolean
  email?: string
  provider?: string
  offline?: boolean
  last_synced?: string
  devices?: AccountDevice[]
  note?: string
}

export interface TokenVerifyResult {
  ok: boolean
  reason?: 'invalid' | 'unreachable' | string
  detail?: string
  email?: string
  device_label?: string
}

export interface Status {
  last_refresh: string | null
  store_age_hours: number | null
  new_qualifying: number
  watchlist_count: number
  health?: { run_at: string; ok: boolean; error?: string } | null
  /** Hosted-database uploads; null when this install keeps everything local. */
  cloud?: { waiting: number; error: string | null } | null
}

/* Chat */
export interface RunStep {
  label: string
  status: 'done' | 'active' | 'warn' | 'pending'
}

export interface RunCard {
  chip: string
  title: string
  steps: RunStep[]
  footer?: string
}

export interface ChatMessage {
  role: 'user' | 'agent'
  text?: string
  run?: RunCard
  /* A draft card: ids only, the card fetches /api/drafts/{id} itself. */
  draft?: { id: string; event: 'created' | 'revised' }
}

/* ---- Document workspace: drafts (src/drafts.py) ---- */
export type DraftKind = 'cover_letter' | 'answers' | 'note' | 'resume_tailoring'
export type DraftStatus = 'blank' | 'draft' | 'approved' | 'superseded'
export type EssaySource = 'not_started' | 'crafted' | 'history' | 'agent_edit' | 'user'
export type ShortSource = 'exact' | 'confirm' | 'typed' | 'need'

export interface DraftJob {
  company: string
  job_title: string
  url: string
  slug: string
}

export interface Essay {
  key: string
  label: string
  limit_words: number | null
  text: string
  source: EssaySource
  required?: boolean
  provenance?: string
}

export interface ShortField {
  key: string
  label: string
  value: string
  source: ShortSource
  options?: string[]
  alternates?: string[]
  required?: boolean
  matched_question?: string
}

export interface ResumeChange {
  op: string
  index?: number
  before?: string
  after?: string
  label?: string
}

export interface DraftContent {
  text?: string                       // cover_letter (body only, no letterhead)
  markdown?: string                   // note
  essays?: Essay[]                    // answers
  short?: ShortField[]                // answers
  changes?: ResumeChange[]            // resume_tailoring
  pdf_path?: string                   // resume_tailoring
}

export interface DraftVersion {
  v: number
  author: 'agent' | 'user'
  created_at: string
  note: string
  based_on: number | null
  content: DraftContent
}

export interface DraftApproval {
  at: string
  version: number
  actor: 'user' | 'autonomous'
  override_rules: string[]
  consumed_at: string | null
}

export interface ProposedRevision {
  based_on: number
  content: DraftContent
  note: string
  created_at: string
  /* 'user' = my own edits parked by a save conflict ("Compare and merge") */
  author: 'agent' | 'user'
}

export interface Draft {
  id: string
  kind: DraftKind
  job: DraftJob | null
  status: DraftStatus
  origin: 'agent' | 'blank' | 'template'
  autonomous: boolean
  current_version: number
  versions: DraftVersion[]
  proposed: ProposedRevision | null
  approval: DraftApproval | null
  created_at: string
  updated_at: string
  superseded_by?: string
}

export interface DraftStats {
  word_count?: number
  essays_total?: number
  essays_done?: number
  short_total?: number
  short_need?: number
  short_confirm?: number
  changes?: number
}

export interface DraftSummary {
  id: string
  kind: DraftKind
  job: DraftJob | null
  status: DraftStatus
  origin: 'agent' | 'blank' | 'template'
  autonomous: boolean
  current_version: number
  approval: DraftApproval | null
  created_at: string
  updated_at: string
  has_proposed: boolean
  stats: DraftStats
}

export interface LintFinding {
  id: string                          // CL-H05, CL-S07, TX-H01, TX-H02, TX-S01
  severity: 'HARD' | 'SOFT'
  message: string
  excerpt: string
  key?: string                        // answers: which essay
}

export interface LintResult {
  ok: boolean
  hard: string[]
  soft: string[]
  findings: LintFinding[]
  blocking?: string[]                 // approval only: not overridable
  word_count?: number
  paragraphs?: number
}

export interface HistoryRow {
  id: number
  question: string
  answer: string
  key: string
  scope: 'evergreen' | 'company' | 'conditional'
  company: string
  date: string
  alternates: string[]
  is_essay: boolean
}

export interface ExactMatch {
  question: string
  answer: string
  scope: 'evergreen' | 'company' | 'conditional'
  company: string
  date: string
  alternates: string[]
}

export interface PastLetter {
  id: string
  kind: 'sent' | 'voice'
  name: string
  company: string
  job_title: string
  date: string
  text: string
  word_count: number
}

export interface DocumentFile {
  name: string
  group: 'About you' | 'Past answers' | 'Examples and samples'
  ext: 'md' | 'txt' | 'pdf'
  size: number
  mtime: number
  editable: boolean
}

export interface ResumeStatus {
  txt_mtime: number | null
  pdf_mtime: number | null
  pdf_stale: boolean
  has_docx: boolean
}

export type AssistTarget =
  | { paragraph: number }
  | { essay_key: string }
  | { whole: true }
  | { document: true }

export type AssistSource = 'posting' | 'background' | 'stories' | 'template' | 'voice' | 'history'

/** Whether a page's data has arrived; an empty list means nothing until it has. */
export type LoadState = 'loading' | 'ready' | 'failed'
