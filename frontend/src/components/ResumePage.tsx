import { useCallback, useEffect, useRef, useState } from 'react'
import {
  RESUME_PDF_URL, documentConflict, fetchResumeStatus, fetchResumeText, saveResumeText,
} from '../api'
import type { ResumeStatus } from '../types'

/* ---------------------------------------------------------------------------
   Guarded save: debounced autosave against an mtime guard. A 409 parks the
   edit in a "changed on disk" state; nothing is overwritten or dropped until
   the user picks Reload theirs or Keep mine. Shared with DocumentsPage.
   --------------------------------------------------------------------------- */
export type SaveStatus = 'saved' | 'dirty' | 'saving' | 'conflict' | 'error'
export interface DiskConflict { mtime: number; content: string }

export function useGuardedSave(opts: {
  save: (content: string, baseMtime: number | null) => Promise<{ mtime: number }>
  autosave: boolean
  delay?: number
}) {
  const delay = opts.delay ?? 1200
  const [text, setText] = useState('')
  const [status, setStatus] = useState<SaveStatus>('saved')
  const [error, setError] = useState('')
  const [conflict, setConflict] = useState<DiskConflict | null>(null)
  const textRef = useRef('')
  const savedRef = useRef('')
  const mtimeRef = useRef<number | null>(null)
  const conflictRef = useRef<DiskConflict | null>(null)
  const inflight = useRef<Promise<boolean> | null>(null)
  const saveFn = useRef(opts.save)
  saveFn.current = opts.save

  /** Load text that is already on disk (initial fetch, Reload theirs). */
  const load = useCallback((content: string, mtime: number | null) => {
    textRef.current = savedRef.current = content
    mtimeRef.current = mtime
    conflictRef.current = null
    setText(content); setConflict(null); setError(''); setStatus('saved')
  }, [])

  /** A change to the working text (typing, an agent edit the user kept, Undo). */
  const edit = useCallback((t: string) => {
    textRef.current = t
    setText(t)
    setStatus((s) => (s === 'conflict' ? s : t === savedRef.current ? 'saved' : 'dirty'))
  }, [])

  const flush = useCallback(async (): Promise<boolean> => {
    while (inflight.current) await inflight.current
    if (conflictRef.current) return false
    const snapshot = textRef.current
    if (snapshot === savedRef.current) return true
    const p = (async () => {
      setStatus('saving')
      try {
        const r = await saveFn.current(snapshot, mtimeRef.current)
        mtimeRef.current = r.mtime
        savedRef.current = snapshot
        setError('')
        setStatus(textRef.current === snapshot ? 'saved' : 'dirty')
        return true
      } catch (e) {
        const c = documentConflict(e)
        if (c) {
          conflictRef.current = c
          setConflict(c); setStatus('conflict')
        } else {
          setError(e instanceof Error ? e.message : String(e)); setStatus('error')
        }
        return false
      }
    })()
    inflight.current = p
    try { return await p } finally { inflight.current = null }
  }, [])

  const reloadTheirs = useCallback(() => {
    const c = conflictRef.current
    if (c) load(c.content, c.mtime)
  }, [load])

  const keepMine = useCallback(() => {
    const c = conflictRef.current
    if (!c) return
    mtimeRef.current = c.mtime
    conflictRef.current = null
    savedRef.current = c.content     // what's on disk now; flush() writes ours over it
    setConflict(null)
    setStatus(textRef.current === savedRef.current ? 'saved' : 'dirty')
    void flush()
  }, [flush])

  useEffect(() => {
    if (!opts.autosave || status !== 'dirty') return
    const t = setTimeout(() => { void flush() }, delay)
    return () => clearTimeout(t)
  }, [text, status, opts.autosave, delay, flush])

  // Warn before closing the tab with unsaved edits.
  const unsaved = status === 'dirty' || status === 'saving' || status === 'conflict' || status === 'error'
  useEffect(() => {
    if (!unsaved) return
    const h = (e: BeforeUnloadEvent) => { e.preventDefault(); e.returnValue = '' }
    window.addEventListener('beforeunload', h)
    return () => window.removeEventListener('beforeunload', h)
  }, [unsaved])

  const getText = useCallback(() => textRef.current, [])
  const mtime = useCallback(() => mtimeRef.current, [])
  const hasConflict = useCallback(() => !!conflictRef.current, [])
  return {
    text, status, error, conflict, unsaved, load, edit, flush, reloadTheirs, keepMine,
    getText, mtime, hasConflict,
  }
}

export function SaveIndicator({ status, error, onSave }: {
  status: SaveStatus; error?: string; onSave: () => void
}) {
  const meta: Record<SaveStatus, { dot: string; label: string }> = {
    saved: { dot: 'var(--sage)', label: 'Saved' },
    dirty: { dot: 'var(--amber)', label: 'Unsaved changes' },
    saving: { dot: 'var(--amber)', label: 'Saving…' },
    conflict: { dot: 'var(--clay)', label: 'Changed on disk' },
    error: { dot: 'var(--clay)', label: 'Not saved' },
  }
  const m = meta[status]
  return (
    <span style={{ fontSize: 12, color: 'var(--text-4)', display: 'inline-flex', alignItems: 'center', gap: 8 }}
      title={status === 'error' ? error : undefined}>
      <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
        <span style={{ width: 6, height: 6, borderRadius: '50%', background: m.dot }} />{m.label}
      </span>
      {(status === 'dirty' || status === 'error') && (
        <button type="button" className="linkbtn" onClick={onSave}>{status === 'error' ? 'Retry' : 'Save'}</button>
      )}
    </span>
  )
}

export function ConflictNotice({ name, conflict, onReloadTheirs, onKeepMine }: {
  name: string; conflict: DiskConflict; onReloadTheirs: () => void; onKeepMine: () => void
}) {
  const [show, setShow] = useState(false)
  return (
    <div role="alert" style={{ background: 'var(--amber-soft)', border: '1px solid var(--amber-border)',
      borderRadius: 10, padding: '10px 12px', margin: '0 0 14px', display: 'flex', flexDirection: 'column', gap: 8 }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
        <div style={{ flex: 1, minWidth: 220, fontSize: 12.5, color: 'var(--text-2)', lineHeight: 1.45 }}>
          <b style={{ color: 'var(--ink)' }}>{name} changed on disk while you were editing.</b>{' '}
          Your edits are still here and not saved yet.
        </div>
        <button type="button" className="linkbtn" onClick={() => setShow((s) => !s)}>
          {show ? 'Hide theirs' : 'View theirs'}
        </button>
        <button type="button" className="btn-soft" onClick={onReloadTheirs} style={{ padding: '6px 11px', fontSize: 12 }}>
          Reload theirs
        </button>
        <button type="button" className="btn-primary" onClick={onKeepMine} style={{ padding: '6px 11px', fontSize: 12 }}>
          Keep mine
        </button>
      </div>
      {show && (
        <pre className="mono" style={{ margin: 0, maxHeight: 220, overflow: 'auto', whiteSpace: 'pre-wrap',
          background: 'var(--bg-card)', border: '1px solid var(--border-2)', borderRadius: 8, padding: '8px 10px',
          fontSize: 12, color: 'var(--text-2)' }}>{conflict.content || '(empty file)'}</pre>
      )}
    </div>
  )
}

/* ---------------------------------------------------------------------------
   Resume: resume.txt is the master copy; the PDF is rebuilt from it by the
   /regenerate-resume skill (App sends it to the chat via onRegenerate).
   --------------------------------------------------------------------------- */
function when(ts: number | null): string {
  if (!ts) return 'never'
  const d = new Date(ts * 1000)
  const today = new Date()
  const time = d.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })
  if (d.toDateString() === today.toDateString()) return `today, ${time}`
  return `${d.toLocaleDateString([], { month: 'short', day: 'numeric' })}, ${time}`
}

export default function ResumePage({ onBack, onRegenerate, chatBusy }: {
  onBack: () => void; onRegenerate: () => void; chatBusy: boolean
}) {
  const [status, setStatus] = useState<ResumeStatus | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState('')
  const [exists, setExists] = useState(true)
  const [requested, setRequested] = useState(false)   // we asked the agent to regenerate
  const [finished, setFinished] = useState<'fresh' | 'still-stale' | null>(null)
  const [bust, setBust] = useState(0)

  const doc = useGuardedSave({
    autosave: true,
    save: async (content, base) => {
      const r = await saveResumeText(content, base)
      setStatus(r); setExists(true); setFinished(null)
      return r
    },
  })
  const { load } = doc

  useEffect(() => {
    let cancelled = false
    fetchResumeText()
      .then((r) => {
        if (cancelled) return
        load(r.content, r.mtime); setExists(r.exists); setStatus(r)
      })
      .catch((e) => { if (!cancelled) setLoadError((e as Error).message) })
      .finally(() => { if (!cancelled) setLoading(false) })
    return () => { cancelled = true }
  }, [load])

  // When the agent's turn ends, re-read the status; if the regenerate was ours,
  // report whether the PDF caught up. Refresh the text too if it changed on disk
  // and the user has nothing unsaved.
  const wasBusy = useRef(chatBusy)
  useEffect(() => {
    const was = wasBusy.current
    wasBusy.current = chatBusy
    if (!was || chatBusy) return
    fetchResumeStatus().then((s) => {
      setStatus(s)
      setBust((b) => b + 1)
      if (requested) {
        setFinished(s.pdf_stale ? 'still-stale' : 'fresh')
        setRequested(false)
      }
      if (s.txt_mtime && doc.mtime() && Math.abs(s.txt_mtime - (doc.mtime() as number)) > 1e-3
          && doc.status === 'saved') {
        fetchResumeText().then((r) => load(r.content, r.mtime)).catch(() => {})
      }
    }).catch(() => {})
  }, [chatBusy])

  async function regenerate() {
    // The skill reads resume.txt from disk, so unsaved edits go first.
    if (!(await doc.flush())) return
    setFinished(null)
    setRequested(true)
    onRegenerate()
  }

  // If the chat never picks the request up (not connected), stop showing a run.
  useEffect(() => {
    if (!requested || chatBusy) return
    const t = setTimeout(() => setRequested(false), 15000)
    return () => clearTimeout(t)
  }, [requested, chatBusy])

  // Shown from the click until the agent's turn ends (chatBusy may lag a beat).
  const building = requested
  const stale = !!status?.pdf_stale && !building
  const hasPdf = !!status?.pdf_mtime
  const lines = doc.text ? doc.text.split('\n').length : 0
  const pdfSrc = `${RESUME_PDF_URL}?v=${status?.pdf_mtime ?? 0}-${bust}`

  return (
    <div style={{ flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column', height: '100%' }}>
      <header className="page-header" style={{ display: 'flex', alignItems: 'center', gap: 16, flexWrap: 'wrap' }}>
        <div style={{ flex: 1, minWidth: 280 }}>
          <div style={{ fontSize: 12, color: 'var(--text-4)', marginBottom: 2 }}>
            <button type="button" className="linkbtn" onClick={onBack} style={{ color: 'var(--text-3)', fontWeight: 500 }}>
              Documents
            </button>{' / Resume'}
          </div>
          <h1>Resume</h1>
          <p>The text is the master copy. The agent rebuilds resume.docx and the PDF from it, and tailors per job from the same text.</p>
        </div>
      </header>

      <div style={{ flex: 1, minHeight: 0, display: 'flex', flexWrap: 'wrap', overflow: 'auto' }}>
        {/* master text */}
        <section style={{ flex: '1 1 520px', minWidth: 0, display: 'flex', flexDirection: 'column', minHeight: 0, height: '100%' }}>
          <div style={{ padding: '12px 28px', borderBottom: '1px solid var(--border-1)', display: 'flex', alignItems: 'center', gap: 10 }}>
            <span className="tag" style={{ background: 'var(--sage-soft)', color: 'var(--sage-text)' }}>MASTER COPY</span>
            <span style={{ fontSize: 13, fontWeight: 600 }}>resume.txt</span>
            <span style={{ fontSize: 12, color: 'var(--text-4)' }}>Plain text · {lines} lines</span>
            <span style={{ marginLeft: 'auto' }}>
              <SaveIndicator status={doc.status} error={doc.error} onSave={() => { void doc.flush() }} />
            </span>
          </div>
          <div style={{ flex: 1, minHeight: 0, overflowY: 'auto', padding: '22px 28px' }}>
            {doc.conflict && (
              <ConflictNotice name="resume.txt" conflict={doc.conflict}
                onReloadTheirs={doc.reloadTheirs} onKeepMine={doc.keepMine} />
            )}
            {doc.status === 'error' && (
              <div role="alert" style={{ fontSize: 12.5, color: 'var(--clay-text)', marginBottom: 10 }}>
                Could not save: {doc.error}
              </div>
            )}
            {loadError ? (
              <div role="alert" style={{ fontSize: 13, color: 'var(--clay-text)' }}>Could not load resume.txt: {loadError}</div>
            ) : loading ? (
              <div style={{ fontSize: 13, color: 'var(--text-4)' }}>Loading…</div>
            ) : (
              <>
                {!exists && (
                  <div style={{ fontSize: 12.5, color: 'var(--text-3)', marginBottom: 10 }}>
                    There is no resume.txt yet. Paste your resume text here; it saves as you type.
                  </div>
                )}
                <textarea aria-label="Resume text" value={doc.text} onChange={(e) => doc.edit(e.target.value)}
                  onKeyDown={(e) => { if (e.key === 's' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); void doc.flush() } }}
                  spellCheck
                  style={{ display: 'block', width: '100%', boxSizing: 'border-box', minHeight: 640,
                    border: '1px solid var(--border-1)', borderRadius: 12, background: 'var(--bg-card)',
                    color: 'var(--ink)', fontSize: 13.5, lineHeight: 1.6, padding: '20px 22px', outline: 'none',
                    resize: 'vertical', whiteSpace: 'pre-wrap', fontFamily: 'inherit' }} />
              </>
            )}
          </div>
        </section>

        {/* PDF preview */}
        <aside aria-label="PDF preview" style={{ width: 560, flex: '0 1 560px', minWidth: 0, borderLeft: '1px solid var(--border-1)',
          display: 'flex', flexDirection: 'column', background: 'var(--bg-rail)', minHeight: 0, height: '100%' }}>
          <div style={{ padding: '12px 20px', borderBottom: '1px solid var(--border-1)', display: 'flex', alignItems: 'center', gap: 10 }}>
            <span style={{ fontSize: 13, fontWeight: 600 }}>resume.pdf</span>
            <span style={{ fontSize: 12, color: 'var(--text-4)' }}>
              {hasPdf ? `Preview · built ${when(status?.pdf_mtime ?? null)}` : 'Not built yet'}
            </span>
            <span style={{ marginLeft: 'auto', display: 'flex', gap: 8 }}>
              {hasPdf && (
                <a className="btn-soft" href={pdfSrc} target="_blank" rel="noreferrer"
                  style={{ padding: '6px 10px', fontSize: 12, textDecoration: 'none' }}>Open PDF</a>
              )}
              {!stale && !building && (
                <button type="button" className="btn-soft" onClick={regenerate} disabled={chatBusy || !exists}
                  title={chatBusy ? 'The agent is busy; try again when the chat is idle' : undefined}
                  style={{ padding: '6px 10px', fontSize: 12 }}>Regenerate</button>
              )}
            </span>
          </div>

          {stale && (
            <div style={{ margin: '14px 20px 0', display: 'flex', alignItems: 'center', gap: 10, background: 'var(--amber-soft)',
              border: '1px solid var(--amber-border)', borderRadius: 10, padding: '10px 12px' }}>
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="var(--amber)" strokeWidth="2"
                strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" style={{ flex: 'none' }}>
                <path d="M12 9v4M12 17h.01M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z" />
              </svg>
              <div style={{ flex: 1, fontSize: 12.5, color: 'var(--text-2)', lineHeight: 1.45 }}>
                <b style={{ color: 'var(--ink)' }}>Your PDF is older than resume.txt.</b>{' '}
                Regenerate before the agent uses it for an application.
                {chatBusy && <> The agent is busy right now; this unlocks when the chat is idle.</>}
              </div>
              <button type="button" className="btn-primary" onClick={regenerate} disabled={chatBusy}
                style={{ padding: '7px 12px', fontSize: 12.5, flex: 'none' }}>Regenerate resume</button>
            </div>
          )}
          {status && !status.has_docx && (
            <div style={{ margin: '10px 20px 0', fontSize: 12, color: 'var(--text-3)', lineHeight: 1.45 }}>
              There is no resume.docx in this profile, which the agent rebuilds the PDF from. Upload one in Profile first.
            </div>
          )}
          {building && (
            <div role="status" style={{ margin: '14px 20px 0', background: 'var(--bg-card)', border: '1px solid var(--border-1)',
              borderRadius: 10, padding: '11px 13px', display: 'flex', alignItems: 'center', gap: 9 }}>
              <span style={{ width: 8, height: 8, borderRadius: '50%', background: 'var(--clay)', animation: 'pulseDot 1.2s infinite' }} />
              <span className="serif" style={{ fontSize: 14.5, fontWeight: 600 }}>Regenerating resume</span>
              <span style={{ fontSize: 12.5, color: 'var(--text-3)' }}>The agent is rebuilding resume.docx and the PDF. Follow along in Jobs.</span>
            </div>
          )}
          {finished === 'fresh' && (
            <div role="status" style={{ margin: '14px 20px 0', display: 'flex', alignItems: 'center', gap: 10, background: 'var(--sage-soft)',
              borderRadius: 10, padding: '10px 12px', fontSize: 12.5, color: 'var(--sage-text)', fontWeight: 600 }}>
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.6"
                strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M20 6 9 17l-5-5" /></svg>
              The PDF and .docx match the text.
            </div>
          )}
          {finished === 'still-stale' && (
            <div role="alert" style={{ margin: '14px 20px 0', background: 'var(--accent-soft)', borderRadius: 10, padding: '10px 12px',
              fontSize: 12.5, color: 'var(--clay-text)' }}>
              The agent finished, but the PDF is still older than resume.txt. Check the chat for what happened.
            </div>
          )}

          <div style={{ flex: 1, minHeight: 0, padding: '18px 20px 24px', display: 'flex', background: 'var(--paper-stage)',
            marginTop: 14, opacity: building ? 0.45 : 1 }}>
            {hasPdf ? (
              <iframe key={pdfSrc} src={pdfSrc} title="resume.pdf preview"
                style={{ flex: 1, width: '100%', minHeight: 600, border: 'none', borderRadius: 4, background: '#fffdf8' }} />
            ) : (
              <div style={{ margin: 'auto', fontSize: 13, color: 'var(--text-3)', textAlign: 'center', maxWidth: 320 }}>
                No resume.pdf yet. Regenerate to build it from resume.txt.
              </div>
            )}
          </div>
        </aside>
      </div>
    </div>
  )
}
