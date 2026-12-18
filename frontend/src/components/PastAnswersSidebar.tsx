import { useEffect, useMemo, useState, type CSSProperties, type ReactNode } from 'react'
import { fetchExactAnswers, fetchHistory, wordCount } from '../api'
import type { ExactMatch, HistoryRow } from '../types'

/* Left rail inside the answers editor modal. Two modes, driven by the
   focused field:
   - essay: every saved essay answer (no relevance scores until a classifier
     exists), same company first, then newest. Search + scope filter, click to
     preview, "Use for Qn" with Undo.
   - short: ONLY exact matches on the normalised question label (the server
     does the matching with data._normalize), plus each match's alternates as
     earlier wordings. A near miss is never offered. */

interface Props {
  mode: 'essay' | 'short'
  question: string // the focused field's label
  company: string // the job's company ('' if none)
  targetLabel: string // e.g. "Q2" -> button text "Use for Q2"
  onUse: (text: string) => void
  onUndo?: () => void // shown as "Undo" right after a Use
  onClose?: () => void
}

type Scope = HistoryRow['scope']
type ScopeFilter = 'all' | Scope

const SCOPE_META: Record<Scope, { label: string; bg: string; fg: string }> = {
  evergreen: { label: 'EVERGREEN', bg: 'var(--sage-soft)', fg: 'var(--sage-text)' },
  company: { label: 'COMPANY', bg: 'var(--purple-soft)', fg: 'var(--purple-text)' },
  conditional: { label: 'CONDITIONAL', bg: 'var(--amber-soft)', fg: 'var(--amber-text)' },
}

export function ScopeTag({ scope }: { scope: Scope }) {
  const m = SCOPE_META[scope] ?? SCOPE_META.conditional
  return <span className="tag" style={{ background: m.bg, color: m.fg }}>{m.label}</span>
}

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
function fmtDate(d: string) {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(d || '')
  return m ? `${MONTHS[+m[2] - 1]} ${+m[3]}, ${m[1]}` : 'Undated'
}

const sameCompany = (a: string, b: string) =>
  !!a.trim() && a.trim().toLowerCase() === b.trim().toLowerCase()

const cleanLabel = (q: string) => q.replace(/\s*\*\s*$/, '')

const CLAMP: CSSProperties = {
  display: '-webkit-box', WebkitLineClamp: 2, WebkitBoxOrient: 'vertical', overflow: 'hidden',
}

const SCOPE_FILTERS: { value: ScopeFilter; label: string }[] = [
  { value: 'all', label: 'All' },
  { value: 'evergreen', label: 'Evergreen' },
  { value: 'company', label: 'Company' },
  { value: 'conditional', label: 'Conditional' },
]

export default function PastAnswersSidebar({
  mode, question, company, targetLabel, onUse, onUndo, onClose,
}: Props) {
  const [used, setUsed] = useState('') // what the last Use put in, for the Undo bar

  // A different field (or mode) means the Undo bar no longer refers to it.
  useEffect(() => setUsed(''), [mode, question, targetLabel])

  function use(text: string, source: string) {
    onUse(text)
    setUsed(source)
  }

  const ruleText = mode === 'essay'
    ? `Long-form question: showing every saved essay answer. ${
      company ? `${company} answers first, then newest.` : 'Newest first.'}`
    : 'Short field: only answers to this exact question are shown.'

  return (
    <aside aria-label="Past answers" style={{
      width: 300, flex: 'none', height: '100%', minHeight: 0, display: 'flex', flexDirection: 'column',
      borderRight: '1px solid var(--border-1)', background: 'var(--bg-rail)',
    }}>
      <div style={{
        padding: '14px 14px 10px', borderBottom: '1px solid var(--border-1)',
        display: 'flex', flexDirection: 'column', gap: 9,
      }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <HistoryIcon />
          <span style={{ fontSize: 13.5, fontWeight: 700 }}>Choose from past answers</span>
          {onClose && (
            <button className="iconbtn" onClick={onClose} aria-label="Close past answers"
              style={{ marginLeft: 'auto', width: 26, height: 26 }}>
              <CloseIcon />
            </button>
          )}
        </div>
        {question && (
          <div style={{ fontSize: 12, color: 'var(--text-3)', lineHeight: 1.45 }}>
            For <b style={{ color: 'var(--ink)' }}>{targetLabel}</b>: {cleanLabel(question)}
          </div>
        )}
        <div style={{
          fontSize: 11.5, color: 'var(--text-3)', background: 'var(--chip)', borderRadius: 8,
          padding: '6px 9px', lineHeight: 1.4,
        }}>{ruleText}</div>
      </div>

      {used && onUndo && (
        <div style={{
          margin: '8px 8px 0', display: 'flex', alignItems: 'center', gap: 10, padding: '8px 11px',
          borderRadius: 10, background: 'var(--chip)', fontSize: 12, color: 'var(--text-2)',
        }}>
          <span style={{ flex: 1, minWidth: 0 }}>Used {used} for {targetLabel}.</span>
          <button className="linkbtn" onClick={() => { onUndo(); setUsed('') }}>Undo</button>
        </div>
      )}

      {mode === 'essay'
        ? <EssayList company={company} targetLabel={targetLabel} onUse={use} />
        : <ExactList question={question} company={company} onUse={use} />}

      <div style={{
        padding: '10px 14px', borderTop: '1px solid var(--border-1)', fontSize: 11.5,
        color: 'var(--text-4)', lineHeight: 1.45,
      }}>
        {mode === 'essay'
          ? 'A relevance classifier will narrow essays later. Browse everything in Answer history.'
          : 'Exact matches come from your saved answer history.'}
      </div>
    </aside>
  )
}

/* ---------------------------------------------------------------- essay -- */

function EssayList({ company, targetLabel, onUse }: {
  company: string
  targetLabel: string
  onUse: (text: string, source: string) => void
}) {
  const [rows, setRows] = useState<HistoryRow[] | null>(null)
  const [error, setError] = useState('')
  const [query, setQuery] = useState('')
  const [scope, setScope] = useState<ScopeFilter>('all')
  const [open, setOpen] = useState<number | null>(null)

  useEffect(() => {
    let live = true
    fetchHistory()
      .then((r) => { if (live) setRows(r.rows) })
      .catch((e) => { if (live) setError((e as Error).message) })
    return () => { live = false }
  }, [])

  const essays = useMemo(() => (rows ?? []).filter((r) => r.is_essay), [rows])
  const shown = useMemo(() => {
    const q = query.trim().toLowerCase()
    return essays
      .filter((r) => scope === 'all' || r.scope === scope)
      .filter((r) => !q || `${r.question} ${r.answer} ${r.company}`.toLowerCase().includes(q))
      .sort((a, b) =>
        Number(sameCompany(b.company, company)) - Number(sameCompany(a.company, company))
        || (b.date || '').localeCompare(a.date || ''))
  }, [essays, query, scope, company])

  return (
    <>
      <div style={{ padding: '10px 14px 8px', display: 'flex', flexDirection: 'column', gap: 8 }}>
        <SearchBox value={query} onChange={setQuery} placeholder="Search essay answers" />
        <div role="group" aria-label="Scope" style={{ display: 'flex', gap: 5, flexWrap: 'wrap' }}>
          {SCOPE_FILTERS.map((f) => (
            <button key={f.value} className={scope === f.value ? 'chip on' : 'chip'}
              aria-pressed={scope === f.value} onClick={() => setScope(f.value)}
              style={{ fontSize: 11.5, padding: '3px 9px' }}>
              {f.label}
            </button>
          ))}
        </div>
      </div>
      <div style={{
        flex: 1, minHeight: 0, overflowY: 'auto', padding: '0 8px 8px',
        display: 'flex', flexDirection: 'column', gap: 2,
      }}>
        {error && <Muted>Could not load answer history: {error}</Muted>}
        {!error && rows === null && <Muted>Loading answer history…</Muted>}
        {rows !== null && (
          <div style={{ fontSize: 11.5, color: 'var(--text-4)', padding: '2px 6px 6px' }}>
            {shown.length} of {essays.length} essay answers
          </div>
        )}
        {shown.map((r) => {
          const on = open === r.id
          const same = sameCompany(r.company, company)
          return (
            <div key={r.id}>
              <button onClick={() => setOpen(on ? null : r.id)} aria-expanded={on} style={itemStyle(on)}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 4 }}>
                  {same && (
                    <span className="tag" style={{ background: 'var(--accent-soft)', color: 'var(--clay-text)' }}>
                      {r.company.toUpperCase()}
                    </span>
                  )}
                  <ScopeTag scope={r.scope} />
                  <span style={{ marginLeft: 'auto', fontSize: 11, color: 'var(--text-4)' }}>{fmtDate(r.date)}</span>
                </div>
                <div style={{ ...CLAMP, fontSize: 13, fontWeight: 600, lineHeight: 1.35 }}>
                  {cleanLabel(r.question)}
                </div>
                <div style={{ fontSize: 11.5, color: 'var(--text-4)', marginTop: 3 }}>
                  {r.company || 'Generic'} · {wordCount(r.answer)} words
                </div>
              </button>
              {on && (
                <Preview text={r.answer}>
                  <button className="btn-primary" style={{ padding: '6px 11px', fontSize: 12 }}
                    onClick={() => { onUse(r.answer, `your ${r.company || 'generic'} answer`); setOpen(null) }}>
                    Use for {targetLabel}
                  </button>
                  <span style={{ fontSize: 11.5, color: 'var(--text-4)' }}>Replaces the current response.</span>
                </Preview>
              )}
            </div>
          )
        })}
        {rows !== null && !shown.length && (
          <Muted>{essays.length ? 'No essay answers match the search.' : 'No essay answers saved yet.'}</Muted>
        )}
      </div>
    </>
  )
}

/* ---------------------------------------------------------------- short -- */

function ExactList({ question, company, onUse }: {
  question: string
  company: string
  onUse: (text: string, source: string) => void
}) {
  const [matches, setMatches] = useState<ExactMatch[] | null>(null)
  const [error, setError] = useState('')

  useEffect(() => {
    let live = true
    setMatches(null)
    setError('')
    if (!question.trim()) {
      setMatches([])
      return
    }
    fetchExactAnswers(question)
      .then((r) => { if (live) setMatches(r.matches) })
      .catch((e) => { if (live) setError((e as Error).message) })
    return () => { live = false }
  }, [question])

  // Each match contributes its answer, then its alternates as earlier wordings.
  const options = (matches ?? []).flatMap((m) =>
    [m.answer, ...m.alternates].map((answer, i) => ({ answer, earlier: i > 0, match: m })))

  return (
    <div style={{
      flex: 1, minHeight: 0, overflowY: 'auto', padding: 12,
      display: 'flex', flexDirection: 'column', gap: 8,
    }}>
      {error && <Muted>Could not look up past answers: {error}</Muted>}
      {!error && matches === null && <Muted>Looking for an exact match…</Muted>}
      {options.map(({ answer, earlier, match }, i) => (
        <div key={i} style={{
          border: '1px solid var(--border-3)', borderRadius: 11, background: 'var(--bg-card)',
          padding: '12px 13px', display: 'flex', flexDirection: 'column', gap: 7,
        }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
            <span className="tag" style={earlier
              ? { background: 'var(--chip)', color: 'var(--text-3)' }
              : { background: 'var(--sage-soft)', color: 'var(--sage-text)' }}>
              {earlier ? 'EARLIER WORDING' : 'EXACT MATCH'}
            </span>
            {match.scope === 'conditional' && <ScopeTag scope="conditional" />}
            <span style={{ marginLeft: 'auto', fontSize: 11, color: 'var(--text-4)' }}>
              {match.company || 'Any company'} · {fmtDate(match.date)}
            </span>
          </div>
          <div style={{ fontSize: 14.5, fontWeight: 600, whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>
            {answer}
          </div>
          {match.scope === 'conditional' && (
            <div style={{ fontSize: 11.5, color: 'var(--amber-text)', lineHeight: 1.4 }}>
              Situation-dependent. Confirm it still holds{company ? ` for ${company}` : ''} before using it.
            </div>
          )}
          <div>
            <button className="btn-primary" style={{ padding: '5px 10px', fontSize: 12 }}
              onClick={() => onUse(answer, earlier ? 'an earlier wording' : 'the exact match')}>
              Use this
            </button>
          </div>
        </div>
      ))}
      {matches !== null && !options.length && (
        <div style={{
          padding: '14px 12px', border: '1px dashed var(--border-4)', borderRadius: 11,
          display: 'flex', flexDirection: 'column', gap: 6,
        }}>
          <div style={{ fontSize: 13, fontWeight: 600 }}>No exact match</div>
          <div style={{ fontSize: 12, color: 'var(--text-3)', lineHeight: 1.5 }}>
            Nothing in your history answers this exact question. Answers to similar questions are never
            offered here: an answer about working <i>without</i> visa sponsorship is not offered for a
            question asking whether you <i>require</i> visa sponsorship. Type the answer once and it is saved
            for next time.
          </div>
        </div>
      )}
    </div>
  )
}

/* ------------------------------------------------------------- shared ui -- */

function itemStyle(on: boolean): CSSProperties {
  return {
    display: 'block', width: '100%', textAlign: 'left', borderRadius: 10, padding: '10px 11px',
    cursor: 'pointer', color: 'var(--ink)', fontFamily: 'inherit',
    border: `1px solid ${on ? 'var(--border-3)' : 'transparent'}`,
    background: on ? 'var(--bg-card)' : 'transparent',
    boxShadow: on ? '0 1px 2px rgba(0,0,0,.08)' : 'none',
  }
}

function Preview({ text, children }: { text: string; children: ReactNode }) {
  return (
    <div style={{
      margin: '2px 4px 8px', padding: '11px 12px', borderRadius: 10,
      background: 'var(--bg-card)', border: '1px solid var(--border-3)',
    }}>
      <div className="serif" style={{
        fontSize: 13.5, lineHeight: 1.55, color: 'var(--text-2)', maxHeight: 220,
        overflowY: 'auto', whiteSpace: 'pre-wrap',
      }}>{text}</div>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginTop: 10, flexWrap: 'wrap' }}>
        {children}
      </div>
    </div>
  )
}

export function SearchBox({ value, onChange, placeholder }: {
  value: string
  onChange: (v: string) => void
  placeholder: string
}) {
  return (
    <div style={{
      display: 'flex', alignItems: 'center', gap: 7, background: 'var(--bg-card)',
      border: '1px solid var(--border-3)', borderRadius: 9, padding: '6px 10px',
    }}>
      <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="var(--text-4)" strokeWidth="2.2"
        strokeLinecap="round" aria-hidden="true">
        <circle cx="11" cy="11" r="7" /><path d="m20 20-3.5-3.5" />
      </svg>
      <input aria-label={placeholder} value={value} onChange={(e) => onChange(e.target.value)}
        placeholder={placeholder} style={{
          flex: 1, minWidth: 0, border: 'none', outline: 'none', background: 'transparent',
          fontSize: 12.5, color: 'var(--ink)',
        }} />
    </div>
  )
}

function Muted({ children }: { children: ReactNode }) {
  return <div style={{ fontSize: 12.5, color: 'var(--text-4)', padding: 14, lineHeight: 1.5 }}>{children}</div>
}

function HistoryIcon() {
  return (
    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="var(--text-3)" strokeWidth="2"
      strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" style={{ flex: 'none' }}>
      <path d="M3 12a9 9 0 1 0 3-6.7L3 8" /><path d="M3 3v5h5M12 7v5l3 2" />
    </svg>
  )
}

function CloseIcon() {
  return (
    <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4"
      strokeLinecap="round" aria-hidden="true">
      <path d="M6 6l12 12M18 6 6 18" />
    </svg>
  )
}
