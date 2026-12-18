import { useEffect, useRef, useState, type ReactNode } from 'react'
import type { LintFinding } from '../types'

/* Cover letter editor: one auto-growing plain textarea per blank-line block
   (¶n = the n-th block, the same numbering the server, the revision view and
   "[changes requested]" messages use). The salutation and the sign-off are
   detected and labelled; the letterhead is never part of the text (it is
   rendered from the profile on export). Source view = the raw text. */

const SALUTATION_RE = /^(To the \S.*? Hiring Team,|Dear \S.*?[,:])$/
const SIGNOFF_RE = /^Sincerely,/

const splitRaw = (text: string) => (text ? text.split(/\n[ \t]*\n/) : [''])
const joinRaw = (blocks: string[]) => blocks.join('\n\n')
const ws = (s: string) => s.replace(/\s+/g, ' ').trim()

export function blockLabel(blocks: string[], i: number): string {
  const b = (blocks[i] ?? '').trim()
  if (i === 0 && SALUTATION_RE.test(b)) return 'Salutation'
  if (i === blocks.length - 1 && SIGNOFF_RE.test(b)) return 'Sign-off'
  return `¶${i + 1}`
}

/* Which block (0-based) a lint finding points at, from its excerpt. */
export function findingBlock(blocks: string[], f: LintFinding): number | null {
  const ex = ws(f.excerpt || '')
  if (!ex) return null
  const probes = [ex, ex.slice(-50), ex.slice(25, 55), ex.slice(0, 30)].filter((p) => p.length >= 8)
  for (const p of probes) {
    const i = blocks.findIndex((b) => ws(b).includes(p))
    if (i >= 0) return i
  }
  return null
}

/* Mechanical fixes offered as "Fix in ¶n": dashes and parentheticals only. */
export const FIXABLE = new Set(['CL-H05', 'CL-H09', 'TX-H01'])
export function mechanicalFix(id: string, text: string): string {
  if (id === 'CL-H05' || id === 'TX-H01') {
    return text.replace(/\s*[‒–—―]\s*/g, ', ').replace(/\s*(?<!-)--(?!-)\s*/g, ', ')
  }
  if (id === 'CL-H09') {
    return text.replace(/\s*\(([^()]*)\)/g, (_m, inner: string) => `, ${inner.trim()},`)
      .replace(/,\s*([.,;:!?])/g, '$1')
  }
  return text
}

interface Props {
  text: string
  onChange: (text: string) => void
  readOnly: boolean
  mode: 'write' | 'source'
  profileName: string
  findings: LintFinding[]
  /* live agent edit: preview replaces this block (or the whole letter) */
  streaming?: { block: number | null; preview: string } | null
  onFocusBlock?: (block: number | null) => void
  cornerSlot?: ReactNode       // the sparkle button, top-right of the surface
}

export default function LetterEditor({
  text, onChange, readOnly, mode, profileName, findings, streaming, onFocusBlock, cornerSlot,
}: Props) {
  const [blocks, setBlocks] = useState<string[]>(() => splitRaw(text))
  // Resync only when the text changed from outside (agent version, restore).
  useEffect(() => {
    if (text !== joinRaw(blocks)) setBlocks(splitRaw(text))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [text])

  const update = (next: string[]) => {
    setBlocks(next)
    onChange(joinRaw(next))
  }

  const flagsFor = (i: number) => {
    const ids = new Set<string>()
    for (const f of findings) if (findingBlock(blocks, f) === i) ids.add(f.id)
    return [...ids]
  }

  const surface: React.CSSProperties = {
    position: 'relative', background: 'var(--bg-card)', border: '1px solid var(--border-1)',
    borderRadius: 14, padding: '26px 34px 30px', maxWidth: 720, margin: '0 auto',
    boxShadow: '0 1px 2px rgba(80,60,30,0.04)',
  }

  if (mode === 'source') {
    return (
      <div style={surface}>
        <textarea
          value={streaming && streaming.block == null ? streaming.preview : text}
          readOnly={readOnly || !!streaming}
          onChange={(e) => { onChange(e.target.value) }}
          spellCheck
          style={{
            width: '100%', minHeight: 520, border: 'none', outline: 'none', background: 'transparent',
            color: 'var(--ink)', fontSize: 13, lineHeight: 1.6,
          }}
          className="mono"
        />
        <div style={{ fontSize: 11.5, color: 'var(--text-4)', marginTop: 8 }}>
          Plain text. This is exactly what the agent reads and what the PDF is rendered from.
        </div>
      </div>
    )
  }

  const wholeStreaming = streaming && streaming.block == null
  return (
    <div style={surface}>
      {cornerSlot && <div style={{ position: 'absolute', top: 12, right: 12 }}>{cornerSlot}</div>}
      <div style={{ borderBottom: '1px dashed var(--border-3)', paddingBottom: 12, marginBottom: 18 }}>
        <div className="serif" style={{ fontSize: 15, fontWeight: 600, letterSpacing: '0.06em', textTransform: 'uppercase' }}>
          {profileName || 'Your name'}
        </div>
        <div style={{ fontSize: 11.5, color: 'var(--text-4)', marginTop: 2 }}>
          Letterhead is added from your profile on export
        </div>
      </div>
      {wholeStreaming ? (
        <div style={{ whiteSpace: 'pre-wrap', fontSize: 14.5, lineHeight: 1.7, color: 'var(--ink)' }}>
          {streaming.preview || '…'}
        </div>
      ) : blocks.map((b, i) => {
        const label = blockLabel(blocks, i)
        const flags = flagsFor(i)
        const live = streaming && streaming.block === i
        return (
          <div key={i} style={{ display: 'flex', gap: 12, marginBottom: 10 }}>
            <div style={{ width: 64, flex: 'none', paddingTop: 7, textAlign: 'right' }}>
              <div style={{ fontSize: 11, color: 'var(--text-5)', fontWeight: 600 }}>{label}</div>
              {flags.map((id) => (
                <div key={id} className="tag" title={id} style={{
                  display: 'inline-block', marginTop: 4,
                  background: id.includes('-H') ? 'var(--accent-soft)' : 'var(--amber-soft)',
                  color: id.includes('-H') ? 'var(--clay-text)' : 'var(--amber-text)',
                }}>{id}</div>
              ))}
            </div>
            <AutoTextarea
              value={live ? streaming!.preview : b}
              readOnly={readOnly || !!streaming}
              placeholder={blocks.length === 1 ? 'To the Company Hiring Team,' : ''}
              highlight={!!live}
              onFocus={() => onFocusBlock?.(i)}
              onChange={(v) => { const next = [...blocks]; next[i] = v; update(next) }}
              onBlur={() => {
                // a blank line typed inside a block splits it into two blocks
                if (/\n[ \t]*\n/.test(blocks[i])) {
                  const next = [...blocks.slice(0, i), ...splitRaw(blocks[i]), ...blocks.slice(i + 1)]
                  update(next)
                }
              }}
            />
          </div>
        )
      })}
      {!readOnly && !streaming && (
        <button className="linkbtn" style={{ marginLeft: 76 }}
          onClick={() => update([...blocks, ''])}>+ Add paragraph</button>
      )}
    </div>
  )
}

export function AutoTextarea({ value, onChange, readOnly, placeholder, onFocus, onBlur, highlight, minRows = 2, fontSize = 14.5 }: {
  value: string
  onChange: (v: string) => void
  readOnly?: boolean
  placeholder?: string
  onFocus?: () => void
  onBlur?: () => void
  highlight?: boolean
  minRows?: number
  fontSize?: number
}) {
  const ref = useRef<HTMLTextAreaElement>(null)
  useEffect(() => {
    const el = ref.current
    if (!el) return
    el.style.height = 'auto'
    el.style.height = `${el.scrollHeight + 2}px`
  }, [value])
  return (
    <textarea
      ref={ref} value={value} readOnly={readOnly} placeholder={placeholder} rows={minRows}
      onChange={(e) => onChange(e.target.value)} onFocus={onFocus} onBlur={onBlur} spellCheck
      style={{
        flex: 1, width: '100%', border: '1px solid transparent', borderRadius: 8,
        padding: '6px 9px', outline: 'none', color: 'var(--ink)', fontSize, lineHeight: 1.7,
        background: highlight ? 'var(--add-bg)' : 'transparent', overflow: 'hidden',
        transition: 'border-color .15s',
      }}
      onMouseEnter={(e) => { if (!readOnly) e.currentTarget.style.borderColor = 'var(--border-2)' }}
      onMouseLeave={(e) => { e.currentTarget.style.borderColor = 'transparent' }}
    />
  )
}
