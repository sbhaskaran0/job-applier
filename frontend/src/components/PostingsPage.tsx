import { useEffect, useState } from 'react'
import { agoHours, fetchCriteria, formatSalary, formatYears, monogram, refreshPostings } from '../api'
import type { LoadState, Posting, Status } from '../types'
import CraftMenu from './CraftMenu'
import type { CraftChoice } from './CraftMenu'
import JobDetailModal from './JobDetailModal'
import MultiSelect from './MultiSelect'
import RangeSlider from './RangeSlider'
import Toggle from './Toggle'

const STALE_HOURS = 26 // scheduled daily; past this a run was likely missed
// A board that has failed this many refreshes in a row is "dark" (same threshold
// as the digest's STALE flag): its roles are still listed but were not re-checked.
const DARK_BOARD_RUNS = 3
const YOE_RANGE: [number, number] = [0, 15]
const SALARY_RANGE: [number, number] = [60, 400] // $ thousands

const COMMON_METROS = [
  'Los Angeles', 'San Francisco', 'New York', 'Remote', 'Remote · US',
  'Austin', 'Seattle', 'Boston',
]

const DATE_PRESETS = [
  ['any', 'Any time'],
  ['1', 'Past 24h'],
  ['7', 'Past 7 days'],
  ['30', 'Past 30 days'],
] as const

type DatePreset = (typeof DATE_PRESETS)[number][0] | 'custom'

/* Employer grouping. Groups are built from the rows that survive the filters,
   so a group's counts always describe what is on screen. */
const GROUP_SORTS = [
  ['alpha', 'A–Z'],
  ['count', 'Most roles'],
  ['recent', 'Newest'],
] as const

type GroupSort = (typeof GROUP_SORTS)[number][0]

interface EmployerGroup {
  key: string
  company: string
  rows: Posting[]
  newCount: number
  appliedCount: number
  latest: number // newest posted/first-seen time in the group, ms; 0 when unknown
}

const employerKey = (company: string) => company.trim().toLowerCase()

const postedTime = (p: Posting): number => {
  const t = Date.parse(p.posted_at ?? p.first_seen ?? '')
  return Number.isNaN(t) ? 0 : t
}

function groupByEmployer(rows: Posting[], sort: GroupSort): EmployerGroup[] {
  const byKey = new Map<string, EmployerGroup>()
  for (const p of rows) {
    const key = employerKey(p.company)
    let g = byKey.get(key)
    if (!g) {
      g = { key, company: p.company.trim(), rows: [], newCount: 0, appliedCount: 0, latest: 0 }
      byKey.set(key, g)
    }
    g.rows.push(p)
    if (p.already_applied) g.appliedCount += 1
    else if (p.is_new) g.newCount += 1
    g.latest = Math.max(g.latest, postedTime(p))
  }
  const byName = (a: EmployerGroup, b: EmployerGroup) =>
    a.company.localeCompare(b.company, undefined, { sensitivity: 'base' })
  const groups = [...byKey.values()]
  if (sort === 'count') groups.sort((a, b) => b.rows.length - a.rows.length || byName(a, b))
  else if (sort === 'recent') groups.sort((a, b) => b.latest - a.latest || byName(a, b))
  else groups.sort(byName)
  return groups
}

const readPref = (key: string): string | null => {
  try { return localStorage.getItem(key) } catch { return null }
}
const writePref = (key: string, value: string) => {
  try { localStorage.setItem(key, value) } catch { /* private mode */ }
}

const FIELD_LABEL: React.CSSProperties = {
  fontSize: 11, letterSpacing: '.05em', textTransform: 'uppercase',
  color: 'var(--text-5)', marginBottom: 7,
}

interface Props {
  postings: Posting[]
  state: LoadState
  note?: string
  status?: Status | null
  selected: Set<string>
  setSelected: (s: Set<string>) => void
  autonomous: boolean
  setAutonomous: (v: boolean) => void
  openApply: () => void
  reload: () => void
  profileName?: string
  hiddenByCriteria?: number
  // employer (lowercased) -> refresh runs in a row its board has failed
  failingBoards?: Record<string, number>
  openCriteria: () => void
  onCraft?: (choice: CraftChoice, job: { company: string; job_title: string; url: string }) => void
  onOpenDraft?: (draftId: string) => void
}

export default function PostingsPage({
  postings, state, note, status, selected, setSelected, autonomous, setAutonomous, openApply, reload,
  profileName, hiddenByCriteria, failingBoards, openCriteria, onCraft, onOpenDraft,
}: Props) {
  const [titles, setTitles] = useState<string[]>([])
  const [employers, setEmployers] = useState<string[]>([])
  const [locations, setLocations] = useState<string[]>([])
  // grouped by employer is the default view; the choice is remembered per browser
  const [grouped, setGrouped] = useState(() => readPref('applyer-postings-view') !== 'flat')
  const [groupSort, setGroupSort] = useState<GroupSort>(() => {
    const saved = readPref('applyer-postings-group-sort')
    return GROUP_SORTS.some(([k]) => k === saved) ? (saved as GroupSort) : 'alpha'
  })
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set())
  const [yoe, setYoe] = useState<[number, number]>(YOE_RANGE)
  const [salary, setSalary] = useState<[number, number]>(SALARY_RANGE)
  const [datePreset, setDatePreset] = useState<DatePreset>('any')
  const [dateFrom, setDateFrom] = useState('')
  const [dateTo, setDateTo] = useState('')
  const [includeMissing, setIncludeMissing] = useState(true)
  const [hideApplied, setHideApplied] = useState(false)
  const [titleOptions, setTitleOptions] = useState<string[]>([])
  const [locationOptions, setLocationOptions] = useState<string[]>(COMMON_METROS)
  const [hasCriteria, setHasCriteria] = useState<boolean | null>(null)
  const [detail, setDetail] = useState<Posting | null>(null)
  const [refreshing, setRefreshing] = useState(false)
  const [refreshNote, setRefreshNote] = useState<{ text: string; error: boolean } | null>(null)

  const runRefresh = async () => {
    if (refreshing) return
    setRefreshing(true)
    setRefreshNote(null)
    try {
      const s = await refreshPostings()
      reload()
      const failed = s.boards_failed.length
        ? ` · ${s.boards_failed.length} board(s) failed` : ''
      const counts = `${s.total_scanned.toLocaleString()} scanned · `
        + `${s.new_count} new · ${s.removed_count} removed${failed}`
      const text = {
        current: `Up to date. Last refresh: ${counts}`,
        cloud: `Refreshed — ${counts}`,
        pending: 'The cloud refresh is still running. Its results will appear here on their own.',
        local: `Refreshed — ${counts}`
          + (s.why ? `. Read from this computer because the cloud refresh could not start: ${s.why}` : ''),
      }[s.how]
      setRefreshNote({ text, error: Boolean(s.why) })
    } catch (e) {
      setRefreshNote({ text: e instanceof Error ? e.message : String(e), error: true })
    } finally {
      setRefreshing(false)
    }
  }

  useEffect(() => {
    fetchCriteria().then((c) => {
      setTitleOptions([...new Set([...c.search_titles, ...c.titles])])
      setLocationOptions([...new Set([...c.locations, ...COMMON_METROS])])
      setHasCriteria(c.titles.length > 0 || c.salary_floor != null)
    }).catch(() => setTitleOptions([]))
  }, [])

  /* The filter card is collapsible (collapsed by default, remembered per
     browser) so the roles list keeps the screen; collapsed it shows a
     one-line summary of what is active. */
  const [filtersOpen, setFiltersOpen] = useState(() => {
    try { return localStorage.getItem('applyer-postings-filters') === 'open' } catch { return false }
  })
  const toggleFilters = () => {
    const next = !filtersOpen
    setFiltersOpen(next)
    try { localStorage.setItem('applyer-postings-filters', next ? 'open' : 'closed') } catch { /* private mode */ }
  }
  const activeFilters = [
    titles.length && `${titles.length} title${titles.length > 1 ? 's' : ''}`,
    employers.length && `${employers.length} employer${employers.length > 1 ? 's' : ''}`,
    locations.length && `${locations.length} location${locations.length > 1 ? 's' : ''}`,
    (yoe[0] !== YOE_RANGE[0] || yoe[1] !== YOE_RANGE[1]) && `${yoe[0]}–${yoe[1]} yrs`,
    (salary[0] !== SALARY_RANGE[0] || salary[1] !== SALARY_RANGE[1]) && `$${salary[0]}k–${salary[1]}k`,
    datePreset === 'custom' ? 'custom dates'
      : datePreset !== 'any' && DATE_PRESETS.find(([k]) => k === datePreset)?.[1],
    !includeMissing && 'hiding missing data',
    hideApplied && 'hiding applied',
  ].filter(Boolean) as string[]

  const resetFilters = () => {
    setTitles([]); setEmployers([]); setLocations([])
    setYoe(YOE_RANGE); setSalary(SALARY_RANGE)
    setDatePreset('any'); setDateFrom(''); setDateTo('')
    setIncludeMissing(true); setHideApplied(false)
  }

  const matchesFilters = (p: Posting): boolean => {
    if (!includeMissing && (!p.salary_listed || p.min_years == null)) return false
    if (titles.length
      && !titles.some((t) => p.title.toLowerCase().includes(t.toLowerCase()))) return false
    if (employers.length
      && !employers.some((e) => p.company.toLowerCase().includes(e.toLowerCase()))) return false
    if (locations.length && !locations.some((sel) => {
      const s = sel.toLowerCase()
      if (/remote/.test(s) && (p.remote || p.work_mode === 'remote')) return true
      return (p.locations ?? []).some((l) => l.toLowerCase().includes(s))
        || p.location.toLowerCase().includes(s)
    })) return false
    // full slider range = filter off, so out-of-range values still show
    if (p.min_years != null
      && (yoe[0] > YOE_RANGE[0] || yoe[1] < YOE_RANGE[1])
      && (p.min_years < yoe[0] || p.min_years > yoe[1])) return false
    if (p.salary_listed && p.salary_min != null
      && (salary[0] > SALARY_RANGE[0] || salary[1] < SALARY_RANGE[1])
      && (p.salary_min < salary[0] * 1000 || p.salary_min > salary[1] * 1000)) return false
    if (datePreset === 'custom') {
      if (p.posted_at == null) return true
      const posted = new Date(p.posted_at).getTime()
      if (dateFrom && posted < new Date(`${dateFrom}T00:00:00`).getTime()) return false
      if (dateTo && posted > new Date(`${dateTo}T23:59:59`).getTime()) return false
    } else if (datePreset !== 'any') {
      if (p.posted_at == null) return true
      const daysAgo = (Date.now() - new Date(p.posted_at).getTime()) / 86_400_000
      if (daysAgo > Number(datePreset)) return false
    }
    return true
  }

  // already-applied roles stay in the list (marked with an APPLIED badge and
  // non-selectable) unless the user opts to hide them via the filter toggle
  const pool = hideApplied ? postings.filter((p) => !p.already_applied) : postings
  const visible = pool.filter(matchesFilters)
  const appliedShown = visible.filter((p) => p.already_applied).length
  // employer suggestions come from the whole feed, not the filtered rows, so
  // picking one employer does not empty the list of others to add
  const employerOptions = [...new Set(postings.map((p) => p.company.trim()))]
    .sort((a, b) => a.localeCompare(b, undefined, { sensitivity: 'base' }))
  const groups = groupByEmployer(visible, groupSort)
  const allCollapsed = groups.length > 0 && groups.every((g) => collapsed.has(g.key))

  const toggle = (p: Posting) => {
    if (p.already_applied) return // applied roles aren't re-queueable
    const next = new Set(selected)
    if (next.has(p.url)) next.delete(p.url)
    else next.add(p.url)
    setSelected(next)
  }

  const setView = (isGrouped: boolean) => {
    setGrouped(isGrouped)
    writePref('applyer-postings-view', isGrouped ? 'grouped' : 'flat')
  }
  const setSort = (sort: GroupSort) => {
    setGroupSort(sort)
    writePref('applyer-postings-group-sort', sort)
  }
  const toggleGroup = (key: string) => {
    const next = new Set(collapsed)
    if (next.has(key)) next.delete(key)
    else next.add(key)
    setCollapsed(next)
  }
  // select every queueable role an employer has on screen, or clear them if
  // they are all selected already
  const toggleGroupSelection = (g: EmployerGroup) => {
    const open = g.rows.filter((p) => !p.already_applied)
    const allSelected = open.every((p) => selected.has(p.url))
    const next = new Set(selected)
    for (const p of open) {
      if (allSelected) next.delete(p.url)
      else next.add(p.url)
    }
    setSelected(next)
  }

  const pillStyle = (active: boolean): React.CSSProperties => ({
    fontSize: 12.5, fontWeight: 600, padding: '7px 14px', borderRadius: 20,
    cursor: 'pointer', whiteSpace: 'nowrap',
    border: `1px solid ${active ? 'var(--clay)' : 'var(--border-2)'}`,
    background: active ? 'var(--clay)' : 'var(--chip)',
    color: active ? 'var(--on-clay)' : 'var(--text-2)',
  })

  const dateInputStyle: React.CSSProperties = {
    padding: '6px 8px', border: '1px solid var(--border-2)', borderRadius: 8,
    background: 'var(--bg-app)', color: 'var(--ink)', fontSize: 12.5,
  }

  // Roles from a dark board are kept (a board can recover) but nothing has
  // confirmed they are still open, so say so wherever the employer appears.
  const unverifiedTag = (company: string) => {
    const runs = failingBoards?.[employerKey(company)] ?? 0
    if (runs < DARK_BOARD_RUNS) return null
    return (
      <span className="tag"
        title={`This employer's job board could not be read on the last ${runs} refreshes, so these roles may have closed.`}
        style={{ color: 'var(--amber-text)', background: 'var(--amber-soft)', marginLeft: 8 }}>
        NOT RE-CHECKED · {runs} REFRESHES
      </span>
    )
  }

  const viewPillStyle = (active: boolean): React.CSSProperties => ({
    ...pillStyle(active), fontSize: 12, padding: '5px 11px',
  })

  // One posting row. Inside an employer group the monogram and company name
  // are dropped: the group header already carries them.
  const renderRow = (p: Posting, inGroup: boolean) => {
    const applied = p.already_applied
    const sel = !applied && selected.has(p.url)
    return (
      <div key={p.url} onClick={() => toggle(p)} style={{
        display: 'flex', alignItems: 'center', gap: 14,
        padding: inGroup ? '11px 16px' : '14px 16px',
        marginBottom: inGroup ? 6 : 8, borderRadius: 14, cursor: applied ? 'default' : 'pointer',
        border: `1px solid ${sel ? 'var(--clay)' : 'var(--border-1)'}`,
        background: sel ? 'var(--row-selected)' : 'var(--bg-card)',
        boxShadow: '0 1px 2px rgba(80,60,30,0.03)',
        opacity: applied ? 0.62 : 1,
      }}>
        <div style={{
          width: 22, height: 22, borderRadius: 7, flex: 'none', display: 'flex',
          alignItems: 'center', justifyContent: 'center',
          border: `2px solid ${sel ? 'var(--clay)' : 'var(--border-4)'}`,
          background: sel ? 'var(--clay)' : 'transparent',
          visibility: applied ? 'hidden' : 'visible',
        }}>
          {sel && (
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="var(--on-clay)"
              strokeWidth="3" strokeLinecap="round" strokeLinejoin="round">
              <path d="M20 6 9 17l-5-5" />
            </svg>
          )}
        </div>
        {!inGroup && (
          <div className="mono-tile" style={{ width: 40, height: 40, borderRadius: 10, fontSize: 15 }}>
            {monogram(p.company)}
          </div>
        )}
        <div style={{ flex: 1, minWidth: 0 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 9 }}>
            <span style={{ fontSize: 14.5, fontWeight: 600, color: 'var(--ink)' }}>{p.title}</span>
            <button title="View job description" aria-label={`View job description: ${p.title}`}
              onClick={(e) => { e.stopPropagation(); setDetail(p) }}
              style={{
                display: 'flex', alignItems: 'center', justifyContent: 'center',
                width: 20, height: 20, borderRadius: 6, flex: 'none', padding: 0,
                border: '1px solid var(--border-2)', background: 'var(--chip)',
                color: 'var(--text-3)', cursor: 'pointer',
              }}>
              <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor"
                strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
                <path d="m9 18 6-6-6-6" />
              </svg>
            </button>
            {p.is_new && !applied && (
              <span className="tag" style={{ color: 'var(--sage-text)', background: 'var(--sage-soft)' }}>NEW</span>
            )}
            {applied && (
              <span className="tag" style={{ color: 'var(--clay-text)', background: 'var(--accent-soft)' }}>APPLIED</span>
            )}
          </div>
          <div style={{ fontSize: 12.5, color: 'var(--text-3)', marginTop: 3 }}>
            {!inGroup && `${p.company} · `}{p.location}
            {/* JOB-138: country-scope-only rows pass the baseline on an
                unknown, not on a match — say so next to the location so
                the row never reads as a clean one. */}
            {p.location_indeterminate && (
              <span className="tag" style={{
                color: 'var(--text-4)', background: 'var(--chip)', marginLeft: 5,
              }}>LOCATION UNVERIFIED</span>
            )}
            {' · '}{formatYears(p)}
            {!inGroup && unverifiedTag(p.company)}
          </div>
        </div>
        <div style={{ textAlign: 'right', flex: 'none', marginLeft: 10 }}>
          <div style={{ fontSize: 13.5, fontWeight: 600, color: 'var(--ink)' }}>{formatSalary(p)}</div>
          <div style={{
            fontSize: 11, color: 'var(--text-5)', textTransform: 'uppercase',
            letterSpacing: '0.05em', marginTop: 2,
          }}>{p.ats}</div>
        </div>
        {onCraft && (
          <CraftMenu variant="compact"
            job={{ company: p.company, job_title: p.title, url: p.url }}
            onCraft={(choice, job) => job && onCraft(choice, job)} />
        )}
      </div>
    )
  }

  const renderGroup = (g: EmployerGroup) => {
    const isCollapsed = collapsed.has(g.key)
    const open = g.rows.filter((p) => !p.already_applied)
    const selectedHere = open.filter((p) => selected.has(p.url)).length
    const allSelected = open.length > 0 && selectedHere === open.length
    const summary = [
      `${g.rows.length} role${g.rows.length > 1 ? 's' : ''}`,
      g.newCount > 0 && `${g.newCount} new`,
      g.appliedCount > 0 && `${g.appliedCount} applied`,
      selectedHere > 0 && `${selectedHere} selected`,
    ].filter(Boolean).join(' · ')
    return (
      <section key={g.key} style={{ marginBottom: 14 }}>
        <div role="button" tabIndex={0} aria-expanded={!isCollapsed}
          aria-label={`${g.company}, ${summary}`}
          onClick={() => toggleGroup(g.key)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); toggleGroup(g.key) }
          }}
          style={{
            display: 'flex', alignItems: 'center', gap: 12, padding: '9px 14px',
            marginBottom: isCollapsed ? 0 : 6, borderRadius: 12, cursor: 'pointer',
            background: 'var(--bg-app)', border: '1px solid var(--border-2)',
          }}>
          <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="var(--text-4)"
            strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"
            style={{ flex: 'none', transform: isCollapsed ? 'rotate(-90deg)' : undefined }}>
            <path d="m6 9 6 6 6-6" />
          </svg>
          <div className="mono-tile" style={{ width: 32, height: 32, borderRadius: 9, fontSize: 13, flex: 'none' }}>
            {monogram(g.company)}
          </div>
          <div style={{ flex: 1, minWidth: 0 }}>
            <span style={{ fontSize: 14.5, fontWeight: 600, color: 'var(--ink)' }}>{g.company}</span>
            <span style={{ fontSize: 12.5, color: 'var(--text-3)', marginLeft: 10 }}>{summary}</span>
            {unverifiedTag(g.company)}
          </div>
          {open.length > 0 && (
            <button onClick={(e) => { e.stopPropagation(); toggleGroupSelection(g) }}
              onKeyDown={(e) => e.stopPropagation()}
              style={{
                fontSize: 12, fontWeight: 600, color: 'var(--clay-text)', flex: 'none',
                background: 'none', border: 'none', cursor: 'pointer', padding: 0,
              }}>
              {allSelected ? 'Clear' : open.length > 1 ? `Select all ${open.length}` : 'Select'}
            </button>
          )}
        </div>
        {!isCollapsed && (
          <div style={{ marginLeft: 18 }}>
            {g.rows.map((p) => renderRow(p, true))}
          </div>
        )}
      </section>
    )
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', flex: 1, minHeight: 0, position: 'relative' }}>
      <header className="page-header">
        <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
          <h1>Postings</h1>
          <button onClick={runRefresh} disabled={refreshing}
            title="Fetch every watchlist board and update the postings store"
            style={{
              display: 'flex', alignItems: 'center', gap: 7, padding: '6px 13px',
              borderRadius: 9, fontSize: 12.5, fontWeight: 600,
              border: '1px solid var(--border-2)', background: 'var(--chip)',
              color: 'var(--text-2)', cursor: refreshing ? 'default' : 'pointer',
              opacity: refreshing ? 0.65 : 1,
            }}>
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none"
              stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round"
              style={refreshing ? { animation: 'spin 1s linear infinite' } : undefined}>
              <path d="M21 12a9 9 0 1 1-2.64-6.36" />
              <path d="M21 3v6h-6" />
            </svg>
            {refreshing ? 'Refreshing…' : 'Refresh'}
          </button>
        </div>
        {state === 'ready' && (
          <p>
            {visible.length} of {pool.length} roles match
            {groups.length > 0 && ` at ${groups.length} employer${groups.length > 1 ? 's' : ''}`}
            {appliedShown > 0 && ` · ${appliedShown} already applied`}
            {' · select to queue an application'}
          </p>
        )}
        {refreshing && (
          <p style={{ color: 'var(--text-4)' }}>
            Getting the latest postings. If the job boards need reading again, this takes a few minutes…
          </p>
        )}
        {refreshNote && (
          <p style={{ color: refreshNote.error ? 'var(--amber-text)' : 'var(--sage-text)' }}>
            {refreshNote.text}
          </p>
        )}
        {note && <p style={{ color: 'var(--amber-text)' }}>{note}</p>}
        {status?.store_age_hours != null && (
          <p style={{
            color: status.store_age_hours > STALE_HOURS ? 'var(--amber-text)' : 'var(--text-4)',
          }}>
            Postings last refreshed {agoHours(status.store_age_hours)}
          </p>
        )}
        {status?.health && !status.health.ok && (
          <p style={{ color: 'var(--amber-text)' }}>
            Last refresh failed: {new Date(status.health.run_at).toLocaleString()}
          </p>
        )}

        <div style={{
          marginTop: filtersOpen ? 16 : 12, background: 'var(--bg-card)', border: '1px solid var(--border-1)',
          borderRadius: filtersOpen ? 16 : 12, padding: filtersOpen ? '16px 18px' : '10px 14px', maxWidth: 920,
          boxShadow: '0 1px 2px rgba(80,60,30,0.04)',
        }}>
          <div style={{
            display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12,
            marginBottom: filtersOpen ? 14 : 0,
          }}>
            <button onClick={toggleFilters} aria-expanded={filtersOpen} style={{
              display: 'flex', alignItems: 'center', gap: 7, minWidth: 0, flex: 1,
              fontSize: 12.5, fontWeight: 600, color: 'var(--text-2)',
              background: 'none', border: 'none', cursor: 'pointer', padding: 0, textAlign: 'left',
            }}>
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" style={{ flex: 'none' }}
                stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                <polygon points="22 3 2 3 10 12.46 10 19 14 21 14 12.46 22 3" />
              </svg>
              Filter roles
              {!filtersOpen && (
                <span style={{
                  fontWeight: 400, color: 'var(--text-4)', whiteSpace: 'nowrap',
                  overflow: 'hidden', textOverflow: 'ellipsis',
                }}>
                  · {activeFilters.length ? activeFilters.join(' · ') : 'none active'}
                </span>
              )}
              <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor"
                strokeWidth="2.4" strokeLinecap="round" aria-hidden="true"
                style={{ flex: 'none', transform: filtersOpen ? 'rotate(180deg)' : undefined }}>
                <path d="m6 9 6 6 6-6" />
              </svg>
            </button>
            {(filtersOpen || activeFilters.length > 0) && (
              <button onClick={resetFilters} style={{
                fontSize: 12, fontWeight: 600, color: 'var(--clay-text)', flex: 'none',
                background: 'none', border: 'none', cursor: 'pointer', padding: 0,
              }}>Reset filters</button>
            )}
          </div>

          {filtersOpen && (<>

          <div style={{ marginBottom: 16 }}>
            <div style={FIELD_LABEL}>Job title</div>
            <MultiSelect
              placeholder="Search job titles…" options={titleOptions}
              selected={titles} onChange={setTitles}
              chipBg="var(--accent-soft)" chipColor="var(--clay-text)"
            />
          </div>
          <div style={{ marginBottom: 16 }}>
            <div style={FIELD_LABEL}>Employer</div>
            <MultiSelect
              placeholder="Search employers…" options={employerOptions}
              selected={employers} onChange={setEmployers}
              chipBg="var(--purple-soft)" chipColor="var(--purple-text)"
            />
          </div>
          <div style={{ marginBottom: 16 }}>
            <div style={FIELD_LABEL}>Location</div>
            <MultiSelect
              placeholder="Search locations…" options={locationOptions}
              selected={locations} onChange={setLocations}
              chipBg="var(--sage-soft)" chipColor="var(--sage-text)"
            />
          </div>

          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '16px 24px' }}>
            <RangeSlider label="Years of experience" min={YOE_RANGE[0]} max={YOE_RANGE[1]}
              step={1} value={yoe} onChange={setYoe} unit="yrs" />
            <RangeSlider label="Salary range" min={SALARY_RANGE[0]} max={SALARY_RANGE[1]}
              step={5} value={salary} onChange={setSalary} unit="k" />

            <div style={{ gridColumn: '1 / -1' }}>
              <div style={FIELD_LABEL}>Posted date</div>
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                {DATE_PRESETS.map(([k, label]) => (
                  <button key={k} style={pillStyle(datePreset === k)}
                    onClick={() => { setDatePreset(k); setDateFrom(''); setDateTo('') }}>
                    {label}
                  </button>
                ))}
                <span style={{
                  marginLeft: 'auto', display: 'flex', alignItems: 'center', gap: 7,
                  fontSize: 12, color: 'var(--text-4)',
                }}>
                  From
                  <input type="date" value={dateFrom} style={dateInputStyle}
                    onChange={(e) => { setDateFrom(e.target.value); setDatePreset('custom') }} />
                  –
                  To
                  <input type="date" value={dateTo} style={dateInputStyle}
                    onChange={(e) => { setDateTo(e.target.value); setDatePreset('custom') }} />
                </span>
              </div>
            </div>

            <div style={{
              gridColumn: '1 / -1', display: 'flex', alignItems: 'center', gap: 11,
              borderTop: '1px solid var(--divider)', paddingTop: 14,
            }}>
              <Toggle on={includeMissing} onChange={setIncludeMissing} />
              <div>
                <div style={{ fontSize: 12.5, fontWeight: 600, color: 'var(--text-2)' }}>
                  Include jobs with missing data
                </div>
                <div style={{ fontSize: 11.5, color: 'var(--text-4)' }}>
                  Keep roles with no listed salary or unstated experience — otherwise
                  the range filters hide them.
                </div>
              </div>
            </div>

            <div style={{
              gridColumn: '1 / -1', display: 'flex', alignItems: 'center', gap: 11,
              borderTop: '1px solid var(--divider)', paddingTop: 14,
            }}>
              <Toggle on={hideApplied} onChange={setHideApplied} />
              <div>
                <div style={{ fontSize: 12.5, fontWeight: 600, color: 'var(--text-2)' }}>
                  Hide roles you've already applied to
                </div>
                <div style={{ fontSize: 11.5, color: 'var(--text-4)' }}>
                  Applied roles are shown with an APPLIED badge and can't be re-queued;
                  turn this on to drop them from the list.
                </div>
              </div>
            </div>
          </div>
          </>)}
        </div>
      </header>

      <div style={{ flex: 1, overflowY: 'auto', overflowX: 'hidden', padding: '18px 34px 120px' }}>
        <div style={{ maxWidth: 920 }}>
          {/* per-profile criteria banner — quieter than a posting row: it's chrome */}
          {hasCriteria !== null && (
            <div style={{
              display: 'flex', alignItems: 'center', gap: 9, marginBottom: 12,
              background: 'var(--bg-app)', border: '1px solid var(--border-2)',
              borderRadius: 11, padding: '10px 15px',
            }}>
              <span style={{
                width: 7, height: 7, borderRadius: '50%', flex: 'none',
                background: hasCriteria ? 'var(--clay)' : 'var(--dot-faint)',
              }} />
              <span style={{ fontSize: 13, color: 'var(--text-3)', flex: 1, minWidth: 0 }}>
                {hasCriteria ? (
                  <>
                    Showing roles matching{' '}
                    <b style={{ color: 'var(--text-2)' }}>
                      {profileName ? `${profileName}’s criteria` : 'your criteria'}
                    </b>
                    {hiddenByCriteria != null
                      && ` — ${hiddenByCriteria.toLocaleString()} hidden by your criteria`}
                  </>
                ) : (
                  'No criteria set yet — showing every role on the watchlist'
                )}
              </span>
              <button onClick={openCriteria} style={{
                background: 'none', border: 'none', padding: 0, cursor: 'pointer',
                fontSize: 12.5, fontWeight: 600, color: 'var(--clay-text)', flex: 'none',
              }}>
                {hasCriteria ? 'Edit criteria' : 'Set your criteria'}
              </button>
            </div>
          )}
          {visible.length > 0 && (
            <div style={{
              display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', marginBottom: 12,
            }}>
              <span style={{ ...FIELD_LABEL, marginBottom: 0 }}>View</span>
              <button style={viewPillStyle(grouped)} aria-pressed={grouped}
                onClick={() => setView(true)}>By employer</button>
              <button style={viewPillStyle(!grouped)} aria-pressed={!grouped}
                onClick={() => setView(false)}>All roles</button>
              {grouped && (<>
                <span style={{ ...FIELD_LABEL, marginBottom: 0, marginLeft: 12 }}>Sort employers</span>
                {GROUP_SORTS.map(([k, label]) => (
                  <button key={k} style={viewPillStyle(groupSort === k)} aria-pressed={groupSort === k}
                    onClick={() => setSort(k)}>{label}</button>
                ))}
                <button
                  onClick={() => setCollapsed(allCollapsed ? new Set() : new Set(groups.map((g) => g.key)))}
                  style={{
                    marginLeft: 'auto', fontSize: 12, fontWeight: 600, color: 'var(--clay-text)',
                    background: 'none', border: 'none', cursor: 'pointer', padding: 0,
                  }}>
                  {allCollapsed ? 'Expand all' : 'Collapse all'}
                </button>
              </>)}
            </div>
          )}
          {grouped ? groups.map(renderGroup) : visible.map((p) => renderRow(p, false))}
          {state === 'loading' && (
            <div role="status" style={{
              display: 'flex', alignItems: 'center', gap: 10,
              color: 'var(--text-3)', fontSize: 13.5, padding: '30px 4px',
            }}>
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" aria-hidden="true"
                stroke="var(--clay)" strokeWidth="2.6" strokeLinecap="round"
                style={{ animation: 'spin 1s linear infinite' }}>
                <path d="M21 12a9 9 0 1 1-6.2-8.56" />
              </svg>
              Loading postings…
            </div>
          )}
          {state !== 'loading' && !visible.length && (
            <div style={{ color: 'var(--text-4)', fontSize: 13, padding: '30px 4px' }}>
              {state === 'failed' ? 'Postings could not be loaded. Reload the page to try again.'
                : postings.length ? 'No postings match these filters.'
                  : 'No postings yet. Use Refresh to read the job boards.'}
            </div>
          )}
        </div>
      </div>

      {selected.size > 0 && (
        <div style={{
          position: 'absolute', left: '50%', bottom: 26, transform: 'translateX(-50%)',
          display: 'flex', alignItems: 'center', gap: 16, background: '#2B2723',
          color: '#F6F1E8', padding: '12px 14px 12px 20px', borderRadius: 16,
          boxShadow: '0 10px 30px rgba(43,39,35,0.28)', animation: 'fadeUp .25s ease', zIndex: 20,
        }}>
          <span style={{ fontSize: 13.5, fontWeight: 500 }}>{selected.size} roles selected</span>
          <div style={{ width: 1, height: 20, background: '#4B443C' }} />
          <label style={{ display: 'flex', alignItems: 'center', gap: 7, cursor: 'pointer' }}>
            <input type="checkbox" checked={autonomous}
              onChange={(e) => setAutonomous(e.target.checked)}
              style={{ accentColor: '#D9A441', width: 14, height: 14 }} />
            <span style={{ fontSize: 12.5, color: '#E4C98E', fontWeight: 600 }}>Autonomous</span>
          </label>
          <button onClick={openApply} style={{
            background: '#BC5A3C', color: '#FCEFE7', border: 'none', padding: '9px 18px',
            borderRadius: 11, fontSize: 13.5, fontWeight: 600, cursor: 'pointer',
          }}>Apply via Claude Code →</button>
          <button onClick={() => setSelected(new Set())} style={{
            background: 'transparent', color: '#A79E90', border: 'none',
            cursor: 'pointer', fontSize: 18, padding: '0 4px',
          }}>×</button>
        </div>
      )}

      {detail && (
        <JobDetailModal posting={detail} onClose={() => setDetail(null)}
          onCraft={onCraft} onOpenDraft={onOpenDraft} />
      )}
    </div>
  )
}
