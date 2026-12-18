import { useCallback, useEffect, useId, useRef, useState } from 'react'
import { streamAssist } from '../api'
import type { AssistDone } from '../api'
import type { AssistSource, AssistTarget } from '../types'

/* Live agent edit ("sparkle"), shared by every editing surface.
   The hook owns the stream; the parent owns the text. While streaming the
   parent renders `preview` in place of the target (read-only), and on done it
   decides what Undo / Keep mean for its storage (drafts are already saved
   server-side; documents are not). */

export type AssistState = 'idle' | 'streaming' | 'done' | 'error'

export interface AgentAssistHandle {
  state: AssistState
  preview: string
  result: AssistDone | null
  error: string
  /** The instruction of the current / last run (for banners). */
  instruction: string
  /** The read-only tool the agent is using right now, if any. */
  activity: string
  run: (instruction: string, sources: AssistSource[]) => void
  stop: () => void
  clear: () => void
}

export function useAgentAssist(opts: {
  url: string; target: AssistTarget; baseVersion?: number; getText?: () => string
}): AgentAssistHandle {
  const [state, setState] = useState<AssistState>('idle')
  const [preview, setPreview] = useState('')
  const [result, setResult] = useState<AssistDone | null>(null)
  const [error, setError] = useState('')
  const [instruction, setInstruction] = useState('')
  const [activity, setActivity] = useState('')
  const optsRef = useRef(opts)
  optsRef.current = opts
  const abortRef = useRef<AbortController | null>(null)
  const runId = useRef(0)

  const reset = useCallback(() => {
    setState('idle'); setPreview(''); setResult(null); setError(''); setActivity('')
  }, [])

  const stop = useCallback(() => {
    runId.current++               // late callbacks from the aborted run are ignored
    abortRef.current?.abort()
    abortRef.current = null
    reset()
  }, [reset])

  const run = useCallback((text: string, sources: AssistSource[]) => {
    const ask = text.trim()
    if (!ask || abortRef.current) return
    const id = ++runId.current
    const ctrl = new AbortController()
    abortRef.current = ctrl
    const o = optsRef.current
    setState('streaming'); setPreview(''); setResult(null); setError('')
    setActivity(''); setInstruction(ask)
    const live = () => id === runId.current
    streamAssist(o.url, {
      instruction: ask, target: o.target, base_version: o.baseVersion, sources,
      text: o.getText?.(),
    }, {
      onDelta: (d) => { if (live()) { setActivity(''); setPreview((p) => p + d) } },
      onReset: () => { if (live()) setPreview('') },
      onTool: (name) => { if (live()) setActivity(name) },
    }, ctrl.signal)
      .then((done) => {
        if (!live()) return
        setResult(done); setPreview(done.text); setActivity(''); setState('done')
      })
      .catch((e: unknown) => {
        if (!live()) return
        if (ctrl.signal.aborted || (e instanceof DOMException && e.name === 'AbortError')) {
          reset()
          return
        }
        setError(e instanceof Error ? e.message : String(e)); setActivity(''); setState('error')
      })
      .finally(() => { if (abortRef.current === ctrl) abortRef.current = null })
  }, [reset])

  const clear = useCallback(() => {
    if (abortRef.current) { stop(); return }
    reset()
  }, [reset, stop])

  // Leaving the surface mid-stream aborts it; nothing was saved.
  useEffect(() => () => { runId.current++; abortRef.current?.abort() }, [])

  return { state, preview, result, error, instruction, activity, run, stop, clear }
}

/* ------------------------------------------------------------------------ */

export const SOURCE_LABELS: Record<AssistSource, string> = {
  posting: 'Job posting',
  background: 'background.md',
  stories: 'stories.md',
  template: 'Cover letter template',
  voice: 'Voice samples',
  history: 'Answer history',
}
const ALL_SOURCES: AssistSource[] = ['posting', 'background', 'stories', 'template', 'voice', 'history']

export function SparkleIcon({ size = 15 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor"
      strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9z" />
      <path d="M19 16l.7 1.8 1.8.7-1.8.7-.7 1.8-.7-1.8-1.8-.7 1.8-.7z" />
    </svg>
  )
}

const quickChip: React.CSSProperties = {
  fontSize: 12, color: 'var(--text-2)', background: 'var(--chip)', border: '1px solid var(--border-2)',
  padding: '4px 10px', borderRadius: 20, cursor: 'pointer', fontWeight: 500, textAlign: 'left',
  fontFamily: 'inherit',
}

/** Round sparkle button for the top-right corner of an editing surface (the
 *  parent must be position:relative). Opens the instruction popover. */
export function SparkleButton(props: {
  assist: AgentAssistHandle
  quickPrompts?: string[]
  defaultSources?: AssistSource[]
  availableSources?: AssistSource[]
  disabled?: boolean
  title?: string
  /** Open the popover on mount (e.g. a brand-new blank document). */
  defaultOpen?: boolean
}) {
  const { assist, quickPrompts = [], disabled } = props
  const available = props.availableSources ?? ALL_SOURCES
  const [open, setOpen] = useState(!!props.defaultOpen)
  const [ask, setAsk] = useState('')
  const [sources, setSources] = useState<AssistSource[]>(
    () => (props.defaultSources ?? available).filter((s) => available.includes(s)))
  const wrapRef = useRef<HTMLDivElement>(null)
  const inputRef = useRef<HTMLTextAreaElement>(null)
  const askId = useId()
  const streaming = assist.state === 'streaming'
  const title = props.title ?? 'Edit with the agent'

  useEffect(() => { if (streaming || disabled) setOpen(false) }, [streaming, disabled])
  useEffect(() => { if (open) inputRef.current?.focus() }, [open])

  // Close on outside click / Escape.
  useEffect(() => {
    if (!open) return
    const onDown = (e: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) setOpen(false)
    }
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') { e.stopPropagation(); setOpen(false) } }
    document.addEventListener('mousedown', onDown)
    document.addEventListener('keydown', onKey, true)
    return () => {
      document.removeEventListener('mousedown', onDown)
      document.removeEventListener('keydown', onKey, true)
    }
  }, [open])

  const go = () => {
    if (!ask.trim()) return
    assist.run(ask, sources)
    setOpen(false)
    setAsk('')
  }
  const toggleSource = (s: AssistSource) =>
    setSources((cur) => cur.includes(s) ? cur.filter((x) => x !== s) : [...cur, s])

  return (
    <div ref={wrapRef} style={{ position: 'absolute', top: 12, right: 12, zIndex: 5 }}>
      <button type="button" className={`agent-fab${open || streaming ? ' on' : ''}`}
        onClick={() => setOpen((o) => !o)} disabled={disabled || streaming}
        aria-label={title} title={streaming ? 'The agent is writing' : title}
        aria-expanded={open} aria-haspopup="dialog"
        style={disabled && !streaming ? { opacity: 0.45, cursor: 'not-allowed' } : undefined}>
        <SparkleIcon />
      </button>
      {open && (
        <div role="dialog" aria-label={title} style={{
          position: 'absolute', top: 40, right: 0, width: 340, background: 'var(--bg-card)',
          border: '1px solid var(--border-3)', borderRadius: 12, boxShadow: '0 18px 44px rgba(0,0,0,.35)',
          padding: 12, zIndex: 6, display: 'flex', flexDirection: 'column', gap: 9, textAlign: 'left',
        }}>
          <label htmlFor={askId} style={{ fontSize: 12, fontWeight: 700, color: 'var(--text-3)',
            display: 'flex', alignItems: 'center', gap: 6 }}>
            <span style={{ color: 'var(--clay-text)', display: 'inline-flex' }}><SparkleIcon /></span>{title}
          </label>
          <textarea id={askId} ref={inputRef} rows={2} value={ask}
            onChange={(e) => setAsk(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) { e.preventDefault(); go() } }}
            placeholder="Describe what to write or change. The agent can read the sources ticked below."
            style={{ width: '100%', boxSizing: 'border-box', border: '1px solid var(--border-3)', borderRadius: 9,
              background: 'var(--bg-app)', color: 'var(--ink)', padding: '8px 10px', fontSize: 13,
              lineHeight: 1.45, resize: 'none', outline: 'none', fontFamily: 'inherit' }} />
          {quickPrompts.length > 0 && (
            <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
              {quickPrompts.map((q) => (
                <button key={q} type="button" style={quickChip} onClick={() => setAsk(q)}>{q}</button>
              ))}
            </div>
          )}
          {available.length > 0 && (
            <fieldset style={{ border: 'none', margin: 0, padding: 0 }}>
              <legend style={{ fontSize: 11, fontWeight: 700, letterSpacing: '.06em', textTransform: 'uppercase',
                color: 'var(--text-4)', padding: 0, marginBottom: 6 }}>Sources</legend>
              <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '4px 10px' }}>
                {available.map((s) => (
                  <label key={s} style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 12.5,
                    color: 'var(--text-2)', cursor: 'pointer' }}>
                    <input type="checkbox" checked={sources.includes(s)} onChange={() => toggleSource(s)}
                      style={{ accentColor: 'var(--clay)', margin: 0 }} />
                    {SOURCE_LABELS[s]}
                  </label>
                ))}
              </div>
            </fieldset>
          )}
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <span style={{ fontSize: 11.5, color: 'var(--text-4)' }}>Writes live into the page. You can undo.</span>
            <button type="button" className="btn-primary" onClick={go} disabled={!ask.trim()}
              style={{ marginLeft: 'auto', padding: '7px 12px', fontSize: 12.5 }}>Write live</button>
          </div>
        </div>
      )}
    </div>
  )
}

/* ------------------------------------------------------------------------ */

const bannerBase: React.CSSProperties = {
  display: 'flex', alignItems: 'center', gap: 10, padding: '8px 12px', borderRadius: 9,
  fontSize: 12.5, marginBottom: 14,
}

/** Status line for a live edit: streaming (Stop), done (Undo / Keep), error. */
export function AssistBanner(props: { assist: AgentAssistHandle; onUndo: () => void; onKeep: () => void }) {
  const { assist } = props
  if (assist.state === 'streaming') {
    return (
      <div role="status" style={{ ...bannerBase, background: 'var(--accent-soft)', color: 'var(--clay-text)', fontWeight: 600 }}>
        <span style={{ width: 8, height: 8, borderRadius: '50%', background: 'var(--clay)', flex: 'none',
          animation: 'pulseDot 1s infinite' }} />
        <span style={{ flex: 1, minWidth: 0 }}>
          Agent is writing{assist.activity ? ` · ${activityLabel(assist.activity)}` : '…'}
        </span>
        <button type="button" className="linkbtn" onClick={assist.stop}>Stop</button>
      </div>
    )
  }
  if (assist.state === 'done') {
    const hard = assist.result?.lint?.findings?.filter((f) => f.severity === 'HARD') ?? []
    return (
      <div role="status" style={{ ...bannerBase, background: 'var(--chip)', color: 'var(--text-2)' }}>
        <span style={{ color: 'var(--clay-text)', display: 'inline-flex', flex: 'none' }}><SparkleIcon /></span>
        <span style={{ flex: 1, minWidth: 0 }}>
          Agent wrote: <i>{assist.instruction}</i>
          {hard.length > 0 && (
            <span style={{ color: 'var(--amber-text)', fontWeight: 600 }}
              title={hard.map((f) => `${f.id}: ${f.message}`).join('\n')}>
              {' '}· {hard.length} writing {hard.length === 1 ? 'check' : 'checks'} to fix
            </span>
          )}
        </span>
        <button type="button" className="linkbtn" onClick={props.onUndo}>Undo</button>
        <button type="button" className="linkbtn" onClick={props.onKeep} style={{ color: 'var(--text-3)' }}>Keep</button>
      </div>
    )
  }
  if (assist.state === 'error') {
    return (
      <div role="alert" style={{ ...bannerBase, background: 'var(--accent-soft)', color: 'var(--clay-text)' }}>
        <span style={{ flex: 1, minWidth: 0 }}><b>The agent edit did not finish.</b> {assist.error}</span>
        <button type="button" className="linkbtn" onClick={assist.clear} style={{ color: 'var(--text-3)' }}>Dismiss</button>
      </div>
    )
  }
  return null
}

function activityLabel(tool: string): string {
  const t = tool.replace(/^mcp__job-applier__/, '')
  const known: Record<string, string> = {
    search_context: 'searching your documents',
    search_history: 'reading past answers',
    get_cover_letter_examples: 'reading your letters',
    get_profile_field: 'checking your profile',
    lint_text: 'checking the writing',
    get_posting: 'reading the posting',
  }
  return known[t] ?? `using ${t}`
}
