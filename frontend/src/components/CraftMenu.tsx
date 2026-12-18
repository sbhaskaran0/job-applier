import { useCallback, useEffect, useRef, useState } from 'react'
import type { CSSProperties } from 'react'

export type CraftChoice = 'template' | 'cover_letter' | 'note'

type Job = { company: string; job_title: string; url: string }

interface Props {
  job?: Job
  onCraft: (choice: CraftChoice, job?: Job) => void
  variant?: 'button' | 'compact' | 'inline'   // row button, icon-ish button, or an always-open list (chat picker)
  disabled?: boolean
}

/* There is deliberately no "blank application answers" option: questions are
   unknown until the form is read, so answers only come from a template. */
const OPTIONS: { id: CraftChoice; label: string; hint: string; tile: CSSProperties }[] = [
  {
    id: 'template', label: 'Application template',
    hint: 'Read the posting and form, list every question, fill exact matches only. Nothing is drafted.',
    tile: { background: 'var(--purple-soft)', color: 'var(--purple-text)' },
  },
  {
    id: 'cover_letter', label: 'Cover letter',
    hint: 'An empty letter, with your past letters alongside to start from.',
    tile: { background: 'var(--accent-soft)', color: 'var(--clay-text)' },
  },
  {
    id: 'note', label: 'Note',
    hint: 'A blank page.',
    tile: { background: 'var(--chip)', color: 'var(--text-3)' },
  },
]

const MENU_HEIGHT = 250 // rough; decides whether the popover opens up or down
const MENU_WIDTH = 300

const PenIcon = ({ size = 14 }: { size?: number }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2"
    strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <path d="M12 20h9" /><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z" />
  </svg>
)

/* In the chat picker (inline) a template without a job is allowed: the
   composer is prefilled with "/craft template " for the user to add a URL. */
function OptionList({ job, onPick, role, inline }: {
  job?: Job; onPick: (c: CraftChoice) => void; role?: 'menu'; inline?: boolean
}) {
  return (
    <>
      <div style={{
        fontSize: 10.5, fontWeight: 700, letterSpacing: '.08em', textTransform: 'uppercase',
        color: 'var(--text-5)', padding: '6px 10px 4px',
      }}>Craft from blank</div>
      {OPTIONS.map((o) => {
        const needsUrl = o.id === 'template' && !job?.url && !inline
        const hint = o.id === 'note' && job ? 'A blank page linked to this job.'
          : o.id === 'template' && !job?.url && inline ? 'Starts /craft template: paste the posting URL after it.'
            : needsUrl ? 'Needs a job posting: open this from a posting.' : o.hint
        return (
          <button key={o.id} role={role === 'menu' ? 'menuitem' : undefined} disabled={needsUrl}
            onClick={() => onPick(o.id)}
            style={{
              display: 'flex', alignItems: 'flex-start', gap: 10, width: '100%', padding: '9px 10px',
              borderRadius: 9, border: 'none', background: 'transparent', color: 'var(--ink)',
              textAlign: 'left', cursor: needsUrl ? 'not-allowed' : 'pointer', opacity: needsUrl ? 0.5 : 1,
            }}
            onMouseEnter={(e) => { if (!needsUrl) e.currentTarget.style.background = 'var(--chip)' }}
            onMouseLeave={(e) => { e.currentTarget.style.background = 'transparent' }}
            onFocus={(e) => { if (!needsUrl) e.currentTarget.style.background = 'var(--chip)' }}
            onBlur={(e) => { e.currentTarget.style.background = 'transparent' }}>
            <span style={{
              width: 28, height: 28, borderRadius: 8, display: 'flex', alignItems: 'center',
              justifyContent: 'center', flex: 'none', ...o.tile,
            }}><PenIcon /></span>
            <span style={{ flex: 1, minWidth: 0 }}>
              <span style={{ display: 'block', fontSize: 13, fontWeight: 600 }}>{o.label}</span>
              <span style={{ display: 'block', fontSize: 11.5, color: 'var(--text-4)', marginTop: 1, lineHeight: 1.4 }}>
                {hint}
              </span>
            </span>
          </button>
        )
      })}
    </>
  )
}

export default function CraftMenu({ job, onCraft, variant = 'button', disabled }: Props) {
  const [open, setOpen] = useState(false)
  // Window coordinates of the popover. It is position:fixed so no scrolling
  // list (overflow clipping) or sticky page header can hide it.
  const [pos, setPos] = useState<CSSProperties>({})
  const root = useRef<HTMLDivElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  const compact = variant === 'compact'

  /* Anchor the popover to the button: below it, or above when there is no
     room below. Returns false once the button has left the viewport. */
  const place = useCallback((): boolean => {
    const el = trigger.current
    if (!el) return false
    const r = el.getBoundingClientRect()
    if (r.bottom < 0 || r.top > window.innerHeight) return false
    const up = r.bottom + MENU_HEIGHT > window.innerHeight && r.top > MENU_HEIGHT
    const left = compact ? r.right - MENU_WIDTH : r.left
    setPos({
      left: Math.max(8, Math.min(left, window.innerWidth - MENU_WIDTH - 8)),
      ...(up ? { bottom: window.innerHeight - r.top + 8 } : { top: r.bottom + 6 }),
    })
    return true
  }, [compact])

  useEffect(() => {
    if (!open) return
    const onDown = (e: MouseEvent) => {
      if (root.current && !root.current.contains(e.target as Node)) setOpen(false)
    }
    // Follow the button while the list scrolls; close once it is off screen.
    const onMove = () => { if (!place()) setOpen(false) }
    // Capture phase so Escape closes only the menu, not an enclosing modal
    // that also listens for Escape on window.
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return
      e.stopPropagation()
      setOpen(false)
      trigger.current?.focus()
    }
    document.addEventListener('mousedown', onDown)
    window.addEventListener('keydown', onKey, true)
    window.addEventListener('scroll', onMove, true)
    window.addEventListener('resize', onMove)
    return () => {
      document.removeEventListener('mousedown', onDown)
      window.removeEventListener('keydown', onKey, true)
      window.removeEventListener('scroll', onMove, true)
      window.removeEventListener('resize', onMove)
    }
  }, [open, place])

  const pick = (c: CraftChoice) => {
    setOpen(false)
    onCraft(c, job)
  }

  if (variant === 'inline') {
    return (
      <div onClick={(e) => e.stopPropagation()} style={{ display: 'flex', flexDirection: 'column' }}>
        <OptionList job={job} onPick={pick} inline />
      </div>
    )
  }

  const toggle = () => {
    if (!open) place()
    setOpen(!open)
  }

  return (
    // Stop clicks reaching ancestors: posting rows toggle selection on click.
    <div ref={root} onClick={(e) => e.stopPropagation()} style={{ position: 'relative', flex: 'none' }}>
      <button ref={trigger} onClick={toggle} disabled={disabled} aria-haspopup="menu" aria-expanded={open}
        title="Craft from blank"
        style={{
          display: 'inline-flex', alignItems: 'center', gap: 6, fontWeight: 600, borderRadius: compact ? 9 : 11,
          fontSize: compact ? 12.5 : 13.5, padding: compact ? '6px 11px' : '10px 16px',
          border: `1px solid ${open ? 'var(--clay)' : 'var(--border-2)'}`,
          background: open ? 'var(--accent-soft)' : 'var(--bg-app)',
          color: open ? 'var(--clay-text)' : 'var(--text-2)',
          cursor: disabled ? 'not-allowed' : 'pointer', opacity: disabled ? 0.45 : 1,
        }}>
        <PenIcon />
        {compact ? 'Craft' : 'Craft from blank'}
        {!compact && (
          <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4"
            strokeLinecap="round" aria-hidden="true"><path d="m6 9 6 6 6-6" /></svg>
        )}
      </button>
      {open && (
        <div role="menu" aria-label="Craft from blank" style={{
          position: 'fixed', width: MENU_WIDTH, zIndex: 90, padding: 6,
          background: 'var(--bg-card)', border: '1px solid var(--border-3)', borderRadius: 12,
          boxShadow: '0 18px 44px rgba(0,0,0,.35)', ...pos,
        }}>
          <OptionList job={job} onPick={pick} role="menu" />
        </div>
      )}
    </div>
  )
}
