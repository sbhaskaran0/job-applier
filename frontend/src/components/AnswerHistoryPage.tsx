import { useEffect, useMemo, useState, type CSSProperties, type ReactNode } from 'react'
import { fetchHistory, monogram, wordCount } from '../api'
import type { HistoryRow } from '../types'
import { ScopeTag, SearchBox } from './PastAnswersSidebar'

/* Read-only view of the profile's data/history.json, grouped by the company
   each answer was written for. The General tile (answers with no company)
   comes first and is highlighted; the other companies follow by their most
   recent answer. The server already drops rows that look like captured noise. */

type Kind = 'all' | 'long' | 'short'
type ScopeFilter = 'all' | HistoryRow['scope']

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
function fmtDate(d: string) {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(d || '')
  return m ? `${MONTHS[+m[2] - 1]} ${+m[3]}, ${m[1]}` : 'Undated'
}

const cleanLabel = (q: string) => q.replace(/\s*\*\s*$/, '')
const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`
const latestDate = (rows: HistoryRow[]) => rows.reduce((max, r) => ((r.date || '') > max ? r.date : max), '')
const byNewest = (a: HistoryRow, b: HistoryRow) => (b.date || '').localeCompare(a.date || '')

const REUSE_SHORT: Record<HistoryRow['scope'], string> = {
  evergreen: 'Reused anywhere',
  company: 'Reused for this company',
  conditional: 'Asks before reuse',
}

function reuseRule(row: HistoryRow): string {
  if (row.scope === 'evergreen') {
    return 'Evergreen answers are reused on any form, but only where the question is an exact match.'
  }
  if (row.scope === 'company') {
    return row.company
      ? `Company answers are reused for ${row.company}. On other companies' forms this one is offered only as a starting point for an essay.`
      : 'This answer is not tied to a company, so it is never reused as is. It is offered as a starting point for essays.'
  }
  return 'Conditional answers depend on your situation, so reusing one always needs your confirmation.'
}

const CLAMP: CSSProperties = {
  display: '-webkit-box', WebkitLineClamp: 2, WebkitBoxOrient: 'vertical', overflow: 'hidden',
}

interface Group {
  key: string // '' = General
  rows: HistoryRow[]
  latest: string
}

export default function AnswerHistoryPage() {
  const [rows, setRows] = useState<HistoryRow[] | null>(null)
  const [error, setError] = useState('')
  const [hidden, setHidden] = useState(0)
  const [query, setQuery] = useState('')
  const [kind, setKind] = useState<Kind>('all')
  const [scope, setScope] = useState<ScopeFilter>('all')
  const [selId, setSelId] = useState<number | null>(null)
  const [openState, setOpenState] = useState<Record<string, boolean>>({})

  useEffect(() => {
    let live = true
    fetchHistory()
      .then((r) => {
        if (!live) return
        setRows(r.rows)
        setHidden(r.hidden_noise ?? 0)
        // Start on the newest General answer, or the newest answer overall.
        const general = r.rows.filter((x) => !x.company.trim()).sort(byNewest)
        const first = general[0] ?? [...r.rows].sort(byNewest)[0]
        setSelId(first ? first.id : null)
      })
      .catch((e) => { if (live) setError((e as Error).message) })
    return () => { live = false }
  }, [])

  const all = useMemo(() => rows ?? [], [rows])
  const q = query.trim().toLowerCase()
  const filtered = useMemo(() => all.filter((r) =>
    (kind === 'all' || (kind === 'long' ? r.is_essay : !r.is_essay))
    && (scope === 'all' || r.scope === scope)
    && (!q || `${r.question} ${r.answer} ${r.company}`.toLowerCase().includes(q)),
  ), [all, kind, scope, q])

  const groups = useMemo<Group[]>(() => {
    const byCompany = new Map<string, HistoryRow[]>()
    for (const r of filtered) {
      const k = r.company.trim()
      byCompany.set(k, [...(byCompany.get(k) ?? []), r])
    }
    const list = [...byCompany.entries()].map(([key, rs]) => ({
      key, rows: [...rs].sort(byNewest), latest: latestDate(rs),
    }))
    const general = list.filter((g) => g.key === '')
    const companies = list.filter((g) => g.key !== '')
      .sort((a, b) => b.latest.localeCompare(a.latest) || a.key.localeCompare(b.key))
    return [...general, ...companies]
  }, [filtered])

  const selected = all.find((r) => r.id === selId) ?? null
  const selCompany = selected?.company.trim() ?? ''
  const isOpen = (key: string) => (q ? true : openState[key] ?? (key === '' || key === selCompany))

  const essays = all.filter((r) => r.is_essay).length
  const kinds: { value: Kind; label: string }[] = [
    { value: 'all', label: `All · ${all.length}` },
    { value: 'long', label: `Long-form · ${essays}` },
    { value: 'short', label: `Short fields · ${all.length - essays}` },
  ]
  const scopeCount = (s: HistoryRow['scope']) => all.filter((r) => r.scope === s).length
  const scopes: { value: ScopeFilter; label: string }[] = [
    { value: 'all', label: 'Any scope' },
    { value: 'evergreen', label: `Evergreen · ${scopeCount('evergreen')}` },
    { value: 'company', label: `Company · ${scopeCount('company')}` },
    { value: 'conditional', label: `Conditional · ${scopeCount('conditional')}` },
  ]
  const companyCount = groups.filter((g) => g.key !== '').length

  return (
    <div style={{ display: 'flex', flexDirection: 'column', flex: 1, minHeight: 0 }}>
      <header className="page-header" style={{ display: 'flex', alignItems: 'center', gap: 16, flexWrap: 'wrap' }}>
        <div style={{ flex: 1, minWidth: 280 }}>
          <h1>Answer history</h1>
          <p>
            Grouped by the company each answer was written for. General answers come first, then
            companies by most recent answer.
          </p>
        </div>
        <span style={{
          display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 12, fontWeight: 600,
          color: 'var(--text-3)', background: 'var(--chip)', border: '1px solid var(--border-2)',
          padding: '5px 10px', borderRadius: 20,
        }}>
          <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4"
            strokeLinecap="round" aria-hidden="true">
            <rect x="5" y="11" width="14" height="10" rx="2" /><path d="M8 11V7a4 4 0 0 1 8 0v4" />
          </svg>
          Read only · data/history.json
        </span>
        <div style={{ width: 260, maxWidth: '100%' }}>
          <SearchBox value={query} onChange={setQuery} placeholder="Search questions, answers, companies" />
        </div>
      </header>

      <div style={{
        padding: '12px 34px', borderBottom: '1px solid var(--border-1)',
        display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap',
      }}>
        {kinds.map((k) => (
          <button key={k.value} className={kind === k.value ? 'chip on' : 'chip'}
            aria-pressed={kind === k.value} onClick={() => setKind(k.value)}>{k.label}</button>
        ))}
        <span style={{ width: 1, height: 20, background: 'var(--border-3)', margin: '0 6px' }} />
        {scopes.map((s) => (
          <button key={s.value} className={scope === s.value ? 'chip on' : 'chip'}
            aria-pressed={scope === s.value} onClick={() => setScope(s.value)}>{s.label}</button>
        ))}
        <span style={{ marginLeft: 'auto', fontSize: 12, color: 'var(--text-4)' }}>
          {hidden > 0
            ? `${hidden} captured form entries (security codes, search box labels) hidden`
            : 'Captured form entries (security codes, search box labels) are hidden.'}
        </span>
      </div>

      <div style={{ flex: 1, minHeight: 0, display: 'flex', flexWrap: 'wrap' }}>
        <nav aria-label="Saved answers by company" style={{
          flex: '1 1 380px', maxWidth: 460, minWidth: 0, height: '100%', overflowY: 'auto',
          borderRight: '1px solid var(--border-1)', background: 'var(--bg-rail)',
          padding: '12px 12px 20px', display: 'flex', flexDirection: 'column', gap: 8,
        }}>
          {error && <Muted>Could not load answer history: {error}</Muted>}
          {!error && rows === null && <Muted>Loading answer history…</Muted>}
          {rows !== null && (
            <div style={{ padding: '0 4px 2px', fontSize: 12, color: 'var(--text-4)' }}>
              {plural(filtered.length, 'answer')} · {companyCount} {companyCount === 1 ? 'company' : 'companies'}
            </div>
          )}
          {groups.map((g) => (
            <CompanyTile key={g.key || '(general)'} group={g} open={isOpen(g.key)} selId={selId}
              onToggle={() => setOpenState((s) => ({ ...s, [g.key]: !isOpen(g.key) }))}
              onPick={setSelId} />
          ))}
          {rows !== null && !groups.length && (
            <Muted>{all.length ? 'No saved answers match.' : 'No saved answers yet.'}</Muted>
          )}
        </nav>

        <section aria-label="Answer detail" style={{
          flex: '999 1 480px', minWidth: 0, height: '100%', overflowY: 'auto', padding: '26px 34px 34px',
        }}>
          {selected ? <Detail row={selected} /> : rows !== null && (
            <Muted>Pick an answer to see it in full.</Muted>
          )}
        </section>
      </div>
    </div>
  )
}

function CompanyTile({ group, open, selId, onToggle, onPick }: {
  group: Group
  open: boolean
  selId: number | null
  onToggle: () => void
  onPick: (id: number) => void
}) {
  const general = group.key === ''
  return (
    <div style={{
      background: 'var(--bg-card)', borderRadius: 12, overflow: 'hidden', flex: 'none',
      border: `1px solid ${general ? 'var(--clay)' : 'var(--border-1)'}`,
      boxShadow: general ? '0 0 0 3px var(--accent-soft)' : 'none',
    }}>
      <button onClick={onToggle} aria-expanded={open} style={{
        display: 'flex', alignItems: 'center', gap: 11, width: '100%', border: 'none',
        background: 'transparent', padding: '11px 12px', cursor: 'pointer', color: 'var(--ink)',
        fontFamily: 'inherit',
      }}>
        {general ? (
          <span className="mono-tile" style={{ width: 32, height: 32, background: 'var(--clay)', color: 'var(--on-clay)' }}>
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"
              strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <circle cx="12" cy="12" r="9" /><path d="M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18" />
            </svg>
          </span>
        ) : (
          <span className="mono-tile" style={{ width: 32, height: 32, fontSize: 14 }}>{monogram(group.key)}</span>
        )}
        <span style={{ flex: 1, minWidth: 0, textAlign: 'left' }}>
          <span style={{ display: 'block', fontSize: 14, fontWeight: 700 }}>{general ? 'General answers' : group.key}</span>
          <span style={{ display: 'block', fontSize: 12, color: 'var(--text-4)', marginTop: 1 }}>
            {general
              ? 'Not tied to a company'
              : `Last answered ${group.latest ? fmtDate(group.latest) : 'undated'}`}
          </span>
        </span>
        <span style={{
          fontSize: 11.5, fontWeight: 700, background: 'var(--chip)', color: 'var(--text-2)',
          padding: '2px 8px', borderRadius: 10,
        }}>{group.rows.length}</span>
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="var(--text-4)" strokeWidth="2.4"
          strokeLinecap="round" aria-hidden="true">
          <path d={open ? 'm6 15 6-6 6 6' : 'm6 9 6 6 6-6'} />
        </svg>
      </button>
      {open && (
        <div style={{ borderTop: '1px solid var(--border-1)' }}>
          {group.rows.map((r, i) => {
            const on = r.id === selId
            return (
              <button key={r.id} onClick={() => onPick(r.id)} aria-current={on || undefined} style={{
                display: 'block', width: '100%', textAlign: 'left', border: 'none', cursor: 'pointer',
                borderTop: i ? '1px solid var(--border-1)' : 'none', padding: '11px 14px',
                color: 'var(--ink)', fontFamily: 'inherit',
                background: on ? 'var(--row-selected)' : 'transparent',
                boxShadow: on ? 'inset 3px 0 0 var(--clay)' : 'none',
              }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 4 }}>
                  <ScopeTag scope={r.scope} />
                  <span style={{ fontSize: 11.5, color: 'var(--text-4)' }}>{plural(wordCount(r.answer), 'word')}</span>
                  <span style={{ marginLeft: 'auto', fontSize: 11.5, color: 'var(--text-4)' }}>{fmtDate(r.date)}</span>
                </div>
                <div style={{ ...CLAMP, fontSize: 13.5, fontWeight: 600, lineHeight: 1.35 }}>{cleanLabel(r.question)}</div>
                <div style={{ ...CLAMP, fontSize: 12.5, color: 'var(--text-3)', marginTop: 3, lineHeight: 1.4 }}>{r.answer}</div>
              </button>
            )
          })}
        </div>
      )}
    </div>
  )
}

function Detail({ row }: { row: HistoryRow }) {
  const facts: [string, string][] = [
    ['Company', row.company || 'Any company'],
    ['Saved', fmtDate(row.date)],
    ['Length', plural(wordCount(row.answer), 'word')],
    ['Kind', row.is_essay ? 'Long-form' : 'Short field'],
  ]
  return (
    <div style={{ maxWidth: 760, display: 'flex', flexDirection: 'column', gap: 16 }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
        <ScopeTag scope={row.scope} />
        <span style={{ fontSize: 12.5, color: 'var(--text-4)' }}>{REUSE_SHORT[row.scope] ?? REUSE_SHORT.conditional}</span>
      </div>
      <h2 className="serif" style={{ fontSize: 24, fontWeight: 600, margin: 0, lineHeight: 1.3, letterSpacing: '-0.01em' }}>
        {cleanLabel(row.question)}
      </h2>
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(140px, 1fr))', gap: 8 }}>
        {facts.map(([label, value]) => (
          <div key={label} style={{
            display: 'flex', flexDirection: 'column', gap: 2, padding: '10px 12px', minWidth: 0,
            border: '1px solid var(--border-1)', borderRadius: 10, background: 'var(--bg-card)',
          }}>
            <span style={{
              fontSize: 11, fontWeight: 700, letterSpacing: '0.06em', textTransform: 'uppercase', color: 'var(--text-4)',
            }}>{label}</span>
            <span style={{ fontSize: 13.5, fontWeight: 600, overflowWrap: 'anywhere' }}>{value}</span>
          </div>
        ))}
      </div>
      <div className="serif" style={{
        background: 'var(--bg-card)', border: '1px solid var(--border-1)', borderRadius: 12,
        padding: '20px 24px', fontSize: 16, lineHeight: 1.65, whiteSpace: 'pre-wrap', color: 'var(--ink)',
        overflowWrap: 'anywhere',
      }}>{row.answer}</div>
      {row.alternates.length > 0 && (
        <div>
          <div style={{
            fontSize: 11, fontWeight: 700, letterSpacing: '0.06em', textTransform: 'uppercase',
            color: 'var(--text-4)', marginBottom: 6,
          }}>Earlier wordings</div>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
            {row.alternates.map((alt, i) => (
              <div key={i} style={{
                fontSize: 13, color: 'var(--text-2)', padding: '8px 12px', borderRadius: 9,
                border: '1px solid var(--border-1)', background: 'var(--bg-card)', whiteSpace: 'pre-wrap',
              }}>{alt}</div>
            ))}
          </div>
        </div>
      )}
      <div style={{
        display: 'flex', gap: 10, alignItems: 'flex-start', padding: '12px 14px', borderRadius: 10,
        background: 'var(--chip)', fontSize: 12.5, color: 'var(--text-2)', lineHeight: 1.5,
      }}>
        <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="var(--text-3)" strokeWidth="2"
          strokeLinecap="round" aria-hidden="true" style={{ flex: 'none', marginTop: 1 }}>
          <circle cx="12" cy="12" r="9" /><path d="M12 11v5M12 8h.01" />
        </svg>
        <span>
          {reuseRule(row)} To use it in an application, open that application's answers and pick it
          from <b>Choose from past answers</b>.
        </span>
      </div>
      <div style={{ fontSize: 12, color: 'var(--text-4)' }}>Editing saved answers comes later.</div>
    </div>
  )
}

function Muted({ children }: { children: ReactNode }) {
  return <div style={{ padding: '20px 8px', fontSize: 13, color: 'var(--text-4)', lineHeight: 1.5 }}>{children}</div>
}
