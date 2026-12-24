import { useEffect, useRef, useState } from 'react'
import { agoHours } from '../api'
import type { Page, Profile, ProfileSummary, Status } from '../types'

const NAV: { key: Page; label: string; icon: JSX.Element }[] = [
  {
    key: 'chat', label: 'Jobs',
    icon: <path d="M21 11.5a8.38 8.38 0 0 1-8.5 8.5 8.5 8.5 0 0 1-3.9-.9L3 21l1.9-5.6A8.5 8.5 0 1 1 21 11.5z" />,
  },
  {
    key: 'postings', label: 'Postings',
    icon: <><rect x="3" y="4" width="18" height="4" rx="1" /><rect x="3" y="11" width="18" height="4" rx="1" /><rect x="3" y="18" width="12" height="3" rx="1" /></>,
  },
  {
    key: 'applications', label: 'Applications',
    icon: <><path d="M9 11l3 3L22 4" /><path d="M21 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11" /></>,
  },
  {
    key: 'documents', label: 'Documents',
    icon: <><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" /><path d="M14 2v6h6M8 13h8M8 17h6" /></>,
  },
  {
    key: 'history', label: 'Answer history',
    icon: <><path d="M3 12a9 9 0 1 0 3-6.7L3 8" /><path d="M3 3v5h5M12 7v5l3 2" /></>,
  },
  {
    key: 'profile', label: 'Profile',
    icon: <><circle cx="12" cy="8" r="4" /><path d="M4 21a8 8 0 0 1 16 0" /></>,
  },
  {
    key: 'connections', label: 'Connections',
    icon: <><path d="M9 12a3 3 0 0 0 3 3M9 9l6 6" /><circle cx="6" cy="6" r="3" /><circle cx="18" cy="18" r="3" /></>,
  },
]

interface Props {
  page: Page
  setPage: (p: Page) => void
  status: Status | null
  profile: Profile | null
  profiles: ProfileSummary[]
  newCount: number
  toReview: number
  pendingConnections: number
  theme: 'light' | 'dark'
  setTheme: (t: 'light' | 'dark') => void
  onSwitchRequest: (p: ProfileSummary) => void
  onNewProfile: () => void
  onReportBug: () => void
}

export default function Sidebar({
  page, setPage, status, profile, profiles, newCount, toReview, pendingConnections,
  theme, setTheme, onSwitchRequest, onNewProfile, onReportBug,
}: Props) {
  const name = profile?.facts.full_name?.trim() || profile?.profile_id || '—'
  const initials = name.split(/\s+/).map((w) => w[0]).join('').slice(0, 2).toUpperCase()
  const [menuOpen, setMenuOpen] = useState(false)
  const menuRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!menuOpen) return
    const onDown = (e: MouseEvent) => {
      if (!menuRef.current?.contains(e.target as Node)) setMenuOpen(false)
    }
    document.addEventListener('mousedown', onDown)
    return () => document.removeEventListener('mousedown', onDown)
  }, [menuOpen])

  return (
    <aside style={{
      width: 248, flex: 'none', background: 'var(--bg-sidebar)',
      borderRight: '1px solid var(--border-3)', display: 'flex',
      flexDirection: 'column', padding: '22px 16px',
    }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 11, padding: '4px 8px 22px' }}>
        <div style={{
          width: 34, height: 34, borderRadius: 10, background: 'var(--clay)',
          display: 'flex', alignItems: 'center', justifyContent: 'center', flex: 'none',
        }}>
          <div style={{
            width: 13, height: 13, border: '2.5px solid var(--on-clay)',
            borderRadius: '50%', borderTopColor: 'transparent', transform: 'rotate(-45deg)',
          }} />
        </div>
        <div>
          <div className="serif" style={{ fontSize: 19, fontWeight: 600, letterSpacing: '-0.01em', lineHeight: 1 }}>
            Applyer
          </div>
          <div style={{ fontSize: 11, color: 'var(--text-4)', marginTop: 3, letterSpacing: '0.02em' }}>
            job agent · Claude Code
          </div>
        </div>
      </div>

      <nav style={{ display: 'flex', flexDirection: 'column', gap: 3 }}>
        {NAV.map((n) => {
          const active = page === n.key
          return (
            <button
              key={n.key}
              onClick={() => setPage(n.key)}
              style={{
                display: 'flex', alignItems: 'center', gap: 11, width: '100%',
                padding: '9px 11px', borderRadius: 10, border: 'none',
                cursor: 'pointer', fontSize: 13.5, fontWeight: 500, textAlign: 'left',
                background: active ? 'var(--bg-card)' : 'transparent',
                color: active ? 'var(--ink)' : 'var(--text-3)',
                boxShadow: active ? '0 1px 2px rgba(80,60,30,0.06)' : 'none',
              }}
            >
              <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor"
                strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">{n.icon}</svg>
              <span>{n.label}</span>
              {n.key === 'chat' && toReview > 0 && (
                <span style={{
                  marginLeft: 'auto', fontSize: 11, fontWeight: 700,
                  background: 'var(--amber-soft)', color: 'var(--amber-text)',
                  padding: '1px 7px', borderRadius: 8, whiteSpace: 'nowrap',
                }}>{toReview} to review</span>
              )}
              {n.key === 'postings' && newCount > 0 && (
                <span style={{
                  marginLeft: 'auto', fontSize: 11, fontWeight: 700,
                  background: 'var(--sage-soft)', color: 'var(--sage-text)',
                  padding: '1px 7px', borderRadius: 8,
                }}>{newCount}</span>
              )}
              {n.key === 'connections' && pendingConnections > 0 && (
                <span style={{
                  marginLeft: 'auto', fontSize: 11, fontWeight: 700,
                  background: 'var(--accent-soft)', color: 'var(--clay-text)',
                  padding: '1px 7px', borderRadius: 8,
                }}>{pendingConnections}</span>
              )}
            </button>
          )
        })}
      </nav>

      <div style={{ marginTop: 'auto', display: 'flex', flexDirection: 'column', gap: 12 }}>
        <div style={{
          background: 'var(--bg-app)', border: '1px solid var(--border-2)',
          borderRadius: 12, padding: '12px 13px',
        }}>
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
            <span style={{
              fontSize: 11, fontWeight: 600, color: 'var(--text-4)',
              letterSpacing: '0.06em', textTransform: 'uppercase',
            }}>Refresh</span>
            <span style={{
              width: 7, height: 7, borderRadius: '50%',
              background: status?.last_refresh ? 'var(--sage)' : 'var(--dot-faint)',
              animation: 'pulseDot 2.4s infinite',
            }} />
          </div>
          <div style={{ fontSize: 12.5, color: 'var(--text-2)', marginTop: 6, lineHeight: 1.4 }}>
            {status ? (
              <>
                Watchlist synced{' '}
                <b style={{ color: 'var(--ink)' }}>{agoHours(status.store_age_hours)}</b>
                {' '}· {status.new_qualifying} new roles
              </>
            ) : 'Status not loaded yet'}
          </div>
          {status?.cloud?.error && (
            <div title={status.cloud.error} style={{
              fontSize: 12, color: 'var(--amber-text)', marginTop: 4, lineHeight: 1.4,
            }}>
              {status.cloud.waiting > 0
                ? `${status.cloud.waiting} saved here, not uploaded yet`
                : 'Last upload had a problem'}
            </div>
          )}
        </div>
        <div ref={menuRef} style={{ position: 'relative', display: 'flex', alignItems: 'center', gap: 4 }}>
          {menuOpen && (
            <div style={{
              position: 'absolute', bottom: 'calc(100% + 10px)', left: 0, width: 290,
              background: 'var(--bg-card)', border: '1px solid var(--border-3)',
              borderRadius: 14, boxShadow: '0 18px 44px rgba(0,0,0,.42)',
              padding: 8, zIndex: 60, animation: 'fadeUp .18s ease',
            }}>
              <div style={{
                fontSize: 10.5, fontWeight: 700, letterSpacing: '.08em',
                textTransform: 'uppercase', color: 'var(--text-5)', padding: '7px 10px 5px',
              }}>Profiles on this machine</div>
              {profiles.map((p) => (
                <button
                  key={p.id}
                  onClick={() => {
                    setMenuOpen(false)
                    if (!p.active) onSwitchRequest(p)
                  }}
                  style={{
                    display: 'flex', alignItems: 'center', gap: 10, width: '100%',
                    padding: '9px 10px', borderRadius: 10, border: 'none',
                    cursor: p.active ? 'default' : 'pointer', textAlign: 'left',
                    background: p.active ? 'var(--row-selected)' : 'transparent',
                  }}
                >
                  <div style={{
                    width: 28, height: 28, borderRadius: '50%', flex: 'none',
                    background: p.active ? 'var(--clay)' : 'var(--accent-soft)',
                    color: p.active ? 'var(--on-clay)' : 'var(--clay-text)',
                    display: 'flex', alignItems: 'center', justifyContent: 'center',
                    fontWeight: 600, fontSize: 11,
                  }}>
                    {p.name.split(/\s+/).map((w) => w[0]).join('').slice(0, 2).toUpperCase()}
                  </div>
                  <div style={{ flex: 1, minWidth: 0, lineHeight: 1.25 }}>
                    <div style={{
                      fontSize: 13, fontWeight: 600, color: 'var(--ink)',
                      whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
                    }}>{p.name}</div>
                    <div style={{ fontSize: 11, color: 'var(--text-4)' }}>
                      {p.applications} application{p.applications === 1 ? '' : 's'} ·{' '}
                      {p.resume ? 'resume synced' : `setup ${p.completeness}%`}
                    </div>
                  </div>
                  {p.active && (
                    <span style={{
                      display: 'flex', alignItems: 'center', gap: 5, fontSize: 11.5,
                      fontWeight: 600, color: 'var(--sage-text)', flex: 'none',
                    }}>
                      <span style={{ width: 6, height: 6, borderRadius: '50%', background: 'var(--sage)' }} />
                      Active
                    </span>
                  )}
                </button>
              ))}
              <div style={{ height: 1, background: 'var(--divider)', margin: '6px 4px' }} />
              <button
                onClick={() => { setMenuOpen(false); onNewProfile() }}
                style={{
                  display: 'flex', alignItems: 'center', gap: 10, width: '100%',
                  padding: '9px 10px', borderRadius: 10, border: 'none',
                  cursor: 'pointer', textAlign: 'left', background: 'transparent',
                }}
              >
                <div style={{
                  width: 28, height: 28, borderRadius: '50%', flex: 'none',
                  border: '2px dashed var(--border-4)', color: 'var(--text-4)',
                  display: 'flex', alignItems: 'center', justifyContent: 'center', fontSize: 15,
                }}>+</div>
                <span style={{ fontSize: 13, fontWeight: 600, color: 'var(--text-2)' }}>New profile…</span>
              </button>
              <button
                onClick={() => { setMenuOpen(false); setPage('profile') }}
                style={{
                  display: 'block', width: '100%', padding: '7px 10px 8px 48px',
                  borderRadius: 10, border: 'none', cursor: 'pointer', textAlign: 'left',
                  background: 'transparent', fontSize: 12.5, fontWeight: 600,
                  color: 'var(--text-3)',
                }}
              >Manage profile</button>
            </div>
          )}
          <button
            onClick={() => setMenuOpen((o) => !o)}
            style={{
              flex: 1, minWidth: 0, display: 'flex', alignItems: 'center', gap: 9,
              background: menuOpen ? 'var(--chip)' : 'transparent',
              border: 'none', padding: '6px 8px', borderRadius: 9, cursor: 'pointer',
              color: 'var(--text-3)',
            }}
          >
            <div style={{
              width: 30, height: 30, borderRadius: '50%', background: 'var(--clay)',
              color: 'var(--on-clay)', display: 'flex', alignItems: 'center',
              justifyContent: 'center', fontWeight: 600, fontSize: 12, flex: 'none',
            }}>{initials}</div>
            <div style={{ textAlign: 'left', lineHeight: 1.2, flex: 1, minWidth: 0 }}>
              <div style={{
                fontSize: 13, fontWeight: 600, color: 'var(--ink)',
                whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
              }}>{name}</div>
              <div style={{ fontSize: 11, color: 'var(--text-4)' }}>Active profile</div>
            </div>
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="var(--text-4)"
              strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" style={{ flex: 'none' }}>
              <path d={menuOpen ? 'm6 15 6-6 6 6' : 'm6 9 6 6 6-6'} />
            </svg>
          </button>
          <button
            onClick={onReportBug}
            title="Report a bug"
            style={{
              background: 'transparent', border: '1px solid var(--border-2)',
              borderRadius: 9, width: 30, height: 30, cursor: 'pointer',
              color: 'var(--text-4)', flex: 'none', display: 'flex',
              alignItems: 'center', justifyContent: 'center',
            }}
          >
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor"
              strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
              <rect x="8" y="6" width="8" height="12" rx="4" />
              <path d="M10 6a2 2 0 0 1 4 0M3 13h5m8 0h5M5 6l3 2m11-2-3 2M5 20l3-2m11 2-3-2" />
            </svg>
          </button>
          <button
            onClick={() => setTheme(theme === 'dark' ? 'light' : 'dark')}
            title={`Switch to ${theme === 'dark' ? 'light' : 'dark'} theme`}
            style={{
              background: 'transparent', border: '1px solid var(--border-2)',
              borderRadius: 9, width: 30, height: 30, cursor: 'pointer',
              color: 'var(--text-4)', fontSize: 13, flex: 'none',
            }}
          >{theme === 'dark' ? '☀' : '☾'}</button>
        </div>
      </div>
    </aside>
  )
}
