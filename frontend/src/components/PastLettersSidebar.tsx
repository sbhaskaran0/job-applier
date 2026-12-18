import { useEffect, useMemo, useState, type CSSProperties, type ReactNode } from 'react'
import { fetchPastLetters } from '../api'
import type { PastLetter } from '../types'
import { SearchBox } from './PastAnswersSidebar'

/* Left rail beside a blank cover letter: every past letter (sent letters from
   resumes/<slug>/cover_letter.txt and the voice samples in context/), same
   company first, then newest. Click to preview; "Start from this letter"
   replaces the page and offers Undo. Warnings are a heads-up only; the real
   writing checks run on the draft itself. */

interface Props {
  company: string
  onUse: (text: string) => void
  onUndo?: () => void
  onClose?: () => void
}

const MAX_WORDS = 460
const DASH_RE = /[—–]|--/
const PAREN_RE = /\([^)]*\)/

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
function fmtDate(d: string) {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(d || '')
  return m ? `${MONTHS[+m[2] - 1]} ${+m[3]}, ${m[1]}` : 'Undated'
}

const slug = (s: string) => s.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '')

function isSameCompany(letter: PastLetter, company: string) {
  const c = company.trim().toLowerCase()
  if (!c) return false
  if (letter.company.trim().toLowerCase() === c) return true
  const cs = slug(company)
  return !!cs && slug(letter.name).includes(cs)
}

function warnings(letter: PastLetter): string[] {
  const out: string[] = []
  if (DASH_RE.test(letter.text)) out.push('has dashes')
  if (PAREN_RE.test(letter.text)) out.push('has a parenthetical')
  if (letter.word_count > MAX_WORDS) out.push(`${letter.word_count} words, over ${MAX_WORDS}`)
  return out
}

const KIND_META: Record<PastLetter['kind'], { label: string; bg: string; fg: string }> = {
  sent: { label: 'SENT', bg: 'var(--sage-soft)', fg: 'var(--sage-text)' },
  voice: { label: 'VOICE SAMPLE', bg: 'var(--purple-soft)', fg: 'var(--purple-text)' },
}

export default function PastLettersSidebar({ company, onUse, onUndo, onClose }: Props) {
  const [letters, setLetters] = useState<PastLetter[] | null>(null)
  const [error, setError] = useState('')
  const [query, setQuery] = useState('')
  const [open, setOpen] = useState<string | null>(null)
  const [used, setUsed] = useState('') // label of the letter last started from

  useEffect(() => {
    let live = true
    fetchPastLetters()
      .then((r) => { if (live) setLetters(r.letters) })
      .catch((e) => { if (live) setError((e as Error).message) })
    return () => { live = false }
  }, [])

  const shown = useMemo(() => {
    const q = query.trim().toLowerCase()
    return (letters ?? [])
      .filter((l) => !q || `${l.company} ${l.job_title} ${l.name} ${l.text}`.toLowerCase().includes(q))
      .sort((a, b) =>
        Number(isSameCompany(b, company)) - Number(isSameCompany(a, company))
        || (b.date || '').localeCompare(a.date || ''))
  }, [letters, query, company])

  function start(letter: PastLetter) {
    onUse(letter.text)
    setUsed(letter.company || letter.name)
    setOpen(null)
  }

  return (
    <aside aria-label="Past cover letters" style={{
      width: 300, flex: 'none', height: '100%', minHeight: 0, display: 'flex', flexDirection: 'column',
      borderRight: '1px solid var(--border-1)', background: 'var(--bg-rail)',
    }}>
      <div style={{
        padding: '14px 14px 10px', borderBottom: '1px solid var(--border-1)',
        display: 'flex', flexDirection: 'column', gap: 9,
      }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="var(--text-3)" strokeWidth="2"
            strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" style={{ flex: 'none' }}>
            <path d="M3 12a9 9 0 1 0 3-6.7L3 8" /><path d="M3 3v5h5M12 7v5l3 2" />
          </svg>
          <span style={{ fontSize: 13.5, fontWeight: 700 }}>Your past cover letters</span>
          <span style={{ marginLeft: 'auto', fontSize: 11.5, color: 'var(--text-4)' }}>
            {letters ? `${letters.length} letters` : ''}
          </span>
          {onClose && (
            <button className="iconbtn" onClick={onClose} aria-label="Close past cover letters"
              style={{ width: 26, height: 26 }}>
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor"
                strokeWidth="2.4" strokeLinecap="round" aria-hidden="true">
                <path d="M6 6l12 12M18 6 6 18" />
              </svg>
            </button>
          )}
        </div>
        <div style={{
          fontSize: 11.5, color: 'var(--text-3)', background: 'var(--chip)', borderRadius: 8,
          padding: '6px 9px', lineHeight: 1.4,
        }}>
          Showing every past letter. {company ? `${company} first, then newest.` : 'Newest first.'}
        </div>
        <SearchBox value={query} onChange={setQuery} placeholder="Search letters" />
      </div>

      {used && onUndo && (
        <div style={{
          margin: '8px 8px 0', display: 'flex', alignItems: 'center', gap: 10, padding: '8px 11px',
          borderRadius: 10, background: 'var(--chip)', fontSize: 12, color: 'var(--text-2)',
        }}>
          <span style={{ flex: 1, minWidth: 0 }}>Started from your {used} letter.</span>
          <button className="linkbtn" onClick={() => { onUndo(); setUsed('') }}>Undo</button>
        </div>
      )}

      <div style={{
        flex: 1, minHeight: 0, overflowY: 'auto', padding: 8,
        display: 'flex', flexDirection: 'column', gap: 2,
      }}>
        {error && <Muted>Could not load past letters: {error}</Muted>}
        {!error && letters === null && <Muted>Loading past letters…</Muted>}
        {shown.map((l) => {
          const on = open === l.id
          const kind = KIND_META[l.kind] ?? KIND_META.sent
          const warn = warnings(l)
          return (
            <div key={l.id}>
              <button onClick={() => setOpen(on ? null : l.id)} aria-expanded={on} style={itemStyle(on)}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 4 }}>
                  {isSameCompany(l, company) && (
                    <span className="tag" style={{ background: 'var(--accent-soft)', color: 'var(--clay-text)' }}>
                      {company.toUpperCase()}
                    </span>
                  )}
                  <span className="tag" style={{ background: kind.bg, color: kind.fg }}>{kind.label}</span>
                  <span style={{ marginLeft: 'auto', fontSize: 11, color: 'var(--text-4)' }}>{fmtDate(l.date)}</span>
                </div>
                <div style={{ fontSize: 13, fontWeight: 600, lineHeight: 1.35, overflowWrap: 'anywhere' }}>
                  {l.company || l.name}
                </div>
                {l.job_title && (
                  <div style={{
                    fontSize: 12, color: 'var(--text-3)', marginTop: 1,
                    whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
                  }}>{l.job_title}</div>
                )}
                <div style={{ fontSize: 11.5, color: 'var(--text-4)', marginTop: 3 }}>
                  {l.word_count} words{warn.length ? ' · has warnings' : ''}
                </div>
              </button>
              {on && (
                <div style={{
                  margin: '2px 4px 8px', padding: '11px 12px', borderRadius: 10,
                  background: 'var(--bg-card)', border: '1px solid var(--border-3)',
                }}>
                  <div className="serif" style={{
                    fontSize: 13, lineHeight: 1.55, color: 'var(--text-2)', maxHeight: 240,
                    overflowY: 'auto', whiteSpace: 'pre-wrap',
                  }}>{l.text}</div>
                  {warn.length > 0 && (
                    <div style={{ fontSize: 11.5, color: 'var(--amber-text)', marginTop: 8, lineHeight: 1.4 }}>
                      Heads up: {warn.join(', ')}. Writing checks will flag it.
                    </div>
                  )}
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginTop: 10, flexWrap: 'wrap' }}>
                    <button className="btn-primary" style={{ padding: '6px 11px', fontSize: 12 }}
                      onClick={() => start(l)}>
                      Start from this letter
                    </button>
                    <span style={{ fontSize: 11.5, color: 'var(--text-4)' }}>Replaces the page.</span>
                  </div>
                </div>
              )}
            </div>
          )
        })}
        {letters !== null && !shown.length && (
          <Muted>{letters.length ? 'No letters match the search.' : 'No past cover letters yet.'}</Muted>
        )}
      </div>

      <div style={{
        padding: '10px 14px', borderTop: '1px solid var(--border-1)', fontSize: 11.5,
        color: 'var(--text-4)', lineHeight: 1.45,
      }}>
        From resumes/*/cover_letter.txt and the letters in context/.
      </div>
    </aside>
  )
}

function itemStyle(on: boolean): CSSProperties {
  return {
    display: 'block', width: '100%', textAlign: 'left', borderRadius: 10, padding: '10px 11px',
    cursor: 'pointer', color: 'var(--ink)', fontFamily: 'inherit',
    border: `1px solid ${on ? 'var(--border-3)' : 'transparent'}`,
    background: on ? 'var(--bg-card)' : 'transparent',
    boxShadow: on ? '0 1px 2px rgba(0,0,0,.08)' : 'none',
  }
}

function Muted({ children }: { children: ReactNode }) {
  return <div style={{ fontSize: 12.5, color: 'var(--text-4)', padding: 14, lineHeight: 1.5 }}>{children}</div>
}
