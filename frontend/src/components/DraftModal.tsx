import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  approvalBlock, approveDraft, approvedMessage, changesRequestedMessage, conflictDraft,
  draftAssistUrl, draftPdfUrl, fetchDraft, lintText, parkMyEdits, restoreDraftVersion,
  saveDraft, splitBlocks, unapproveDraft, wordCount,
} from '../api'
import type { Draft, DraftContent, Essay, LintResult, ShortField } from '../types'
import { AssistBanner, SparkleButton, useAgentAssist } from './AgentAssist'
import AnswersEditor, { type AnswerFocus } from './AnswersEditor'
import { KIND_TAG, StatusPill, draftTitle, jobLine } from './DraftCard'
import LetterEditor, { AutoTextarea, FIXABLE, blockLabel, findingBlock, mechanicalFix } from './LetterEditor'
import PastAnswersSidebar from './PastAnswersSidebar'
import PastLettersSidebar from './PastLettersSidebar'
import RevisionReview, { ConflictBanner } from './RevisionReview'

/* The draft editor MODAL (never a docked panel): centred over the current
   page, 1080-1240px wide, full height minus a 28px margin, scrim behind.
   Edits autosave (coalesced into one version per editing session); every
   write carries the version it was based on, so an agent write in between
   surfaces as a conflict instead of being overwritten. Approve tells the
   agent to continue by sending "[approved] draft <id> v<n>" to the chat. */

const AUTOSAVE_MS = 1500
const LINT_MS = 400

export const currentContent = (d: Draft): DraftContent =>
  d.versions.find((v) => v.v === d.current_version)?.content ?? {}

const clone = <T,>(x: T): T => JSON.parse(JSON.stringify(x))

const fmtTime = (iso: string) => {
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return ''
  const sameDay = d.toDateString() === new Date().toDateString()
  return sameDay
    ? d.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })
    : d.toLocaleDateString([], { month: 'short', day: 'numeric' })
}

/* "edited ¶3" / "edited Q2, Q3": the note on a user version. */
function editNote(kind: Draft['kind'], before: DraftContent, after: DraftContent): string {
  if (kind === 'cover_letter' || kind === 'note') {
    const a = splitBlocks((kind === 'note' ? before.markdown : before.text) ?? '')
    const b = splitBlocks((kind === 'note' ? after.markdown : after.text) ?? '')
    const changed: string[] = []
    for (let i = 0; i < Math.max(a.length, b.length); i++) if (a[i] !== b[i]) changed.push(`¶${i + 1}`)
    return changed.length ? `edited ${changed.slice(0, 4).join(', ')}${changed.length > 4 ? '…' : ''}` : 'edited'
  }
  if (kind === 'answers') {
    const changed: string[] = []
    ;(after.essays ?? []).forEach((e, i) => {
      if (before.essays?.find((x) => x.key === e.key)?.text !== e.text) changed.push(`Q${i + 1}`)
    })
    const shortChanged = (after.short ?? []).some((s) =>
      before.short?.find((x) => x.key === s.key)?.value !== s.value
      || before.short?.find((x) => x.key === s.key)?.source !== s.source)
    if (shortChanged) changed.push('short fields')
    return changed.length ? `edited ${changed.join(', ')}` : 'edited'
  }
  return 'edited'
}

interface Props {
  draftId: string
  onClose: () => void
  profileName: string
  /* true when the draft came from this chat session: approval / change
     requests are then sent to the agent as chat messages. */
  agentAware: boolean
  chatConnected: boolean
  sendToAgent: (text: string) => void
  onChanged: () => void
  onOpenDraft?: (id: string) => void
}

export default function DraftModal({
  draftId, onClose, profileName, agentAware, chatConnected, sendToAgent, onChanged, onOpenDraft,
}: Props) {
  const [draft, setDraft] = useState<Draft | null>(null)
  const [loadError, setLoadError] = useState('')
  const [content, setContent] = useState<DraftContent>({})
  const [dirty, setDirty] = useState(false)
  const [saving, setSaving] = useState(false)
  const [saveError, setSaveError] = useState('')
  const [savedAt, setSavedAt] = useState<string>('')
  const [conflict, setConflict] = useState<Draft | null>(null)
  const [view, setView] = useState<'edit' | 'revision'>('edit')
  const [mode, setMode] = useState<'write' | 'source'>('write')
  const [viewing, setViewing] = useState<number | null>(null)
  const [versionsOpen, setVersionsOpen] = useState(false)
  const [lint, setLint] = useState<LintResult | null>(null)
  const [answerLints, setAnswerLints] = useState<Record<string, LintResult>>({})
  const [block, setBlock] = useState<{ message: string; missing: string[]; blocking: string[] } | null>(null)
  const [override, setOverride] = useState(false)
  const [busy, setBusy] = useState(false)
  const [actionError, setActionError] = useState('')
  const [requestOpen, setRequestOpen] = useState(false)
  const [requestText, setRequestText] = useState('')
  const [requestSent, setRequestSent] = useState(false)
  const [sidebar, setSidebar] = useState(false)
  const [focus, setFocus] = useState<AnswerFocus>(null)
  const [focusRequest, setFocusRequest] = useState<{ key: string; n: number } | null>(null)
  const [letterBlock, setLetterBlock] = useState<number | null>(null)
  const [undoUse, setUndoUse] = useState<DraftContent | null>(null)

  const draftRef = useRef<Draft | null>(null)
  const contentRef = useRef<DraftContent>({})
  const dirtyRef = useRef(false)
  const savingRef = useRef<Promise<Draft | null> | null>(null)
  const modalRef = useRef<HTMLDivElement>(null)
  draftRef.current = draft
  contentRef.current = content
  dirtyRef.current = dirty

  const adopt = useCallback((d: Draft) => {
    setDraft(d)
    draftRef.current = d
    const c = clone(currentContent(d))
    setContent(c)
    contentRef.current = c
    setDirty(false)
    dirtyRef.current = false
  }, [])

  /* ---- load + refetch on focus (the MCP server writes drafts in another
     process; there is no push channel for edits made outside the chat) ---- */
  useEffect(() => {
    let live = true
    fetchDraft(draftId)
      .then((d) => {
        if (!live) return
        adopt(d)
        const c = currentContent(d)
        if (d.kind === 'cover_letter' && !c.text?.trim() && d.status === 'blank') setSidebar(true)
      })
      .catch((e) => live && setLoadError(String((e as Error).message)))
    return () => { live = false }
  }, [draftId, adopt])

  useEffect(() => {
    const onFocus = () => {
      if (dirtyRef.current || savingRef.current) return
      fetchDraft(draftId).then((d) => {
        if (!dirtyRef.current && d.current_version !== draftRef.current?.current_version) adopt(d)
        else if (!dirtyRef.current) setDraft(d)
      }).catch(() => {})
    }
    window.addEventListener('focus', onFocus)
    return () => window.removeEventListener('focus', onFocus)
  }, [draftId, adopt])

  /* ---- saving ---- */
  const save = useCallback(async (): Promise<Draft | null> => {
    if (savingRef.current) await savingRef.current
    const d = draftRef.current
    if (!d || !dirtyRef.current) return d
    const sent = contentRef.current
    const p = (async () => {
      setSaving(true)
      try {
        const note = editNote(d.kind, currentContent(d), sent)
        const saved = await saveDraft(d.id, d.current_version, sent, note, true)
        setDraft(saved)
        draftRef.current = saved
        if (contentRef.current === sent) { setDirty(false); dirtyRef.current = false }
        setSavedAt(new Date().toISOString())
        setSaveError('')
        onChanged()
        return saved
      } catch (e) {
        const theirs = conflictDraft(e)
        if (theirs) setConflict(theirs)
        else setSaveError(String((e as Error).message))
        return null
      } finally {
        setSaving(false)
        savingRef.current = null
      }
    })()
    savingRef.current = p
    return p
  }, [onChanged])

  useEffect(() => {
    if (!dirty || conflict) return
    const t = window.setTimeout(() => { save() }, AUTOSAVE_MS)
    return () => window.clearTimeout(t)
  }, [content, dirty, conflict, save])

  const edit = (c: DraftContent) => {
    setContent(c)
    contentRef.current = c
    setDirty(true)
    dirtyRef.current = true
    setBlock(null)
  }

  const close = useCallback(async () => {
    if (dirtyRef.current && !conflict) await save()
    onClose()
  }, [conflict, save, onClose])

  /* ---- lint (server rules via /api/lint; never reimplemented here) ---- */
  const company = draft?.job?.company ?? ''
  useEffect(() => {
    if (draft?.kind !== 'cover_letter') return
    const text = content.text ?? ''
    if (!text.trim()) { setLint(null); return }
    const t = window.setTimeout(() => {
      lintText(text, 'cover_letter', company).then(setLint).catch(() => {})
    }, LINT_MS)
    return () => window.clearTimeout(t)
  }, [draft?.kind, content.text, company])

  const lintCache = useRef<Record<string, { text: string; res: LintResult }>>({})
  useEffect(() => {
    if (draft?.kind !== 'answers') return
    const t = window.setTimeout(() => {
      for (const e of content.essays ?? []) {
        const cached = lintCache.current[e.key]
        if (cached?.text === e.text) continue
        if (!e.text.trim()) {
          lintCache.current[e.key] = { text: e.text, res: { ok: true, hard: [], soft: [], findings: [] } }
          setAnswerLints((m) => ({ ...m, [e.key]: lintCache.current[e.key].res }))
          continue
        }
        const text = e.text
        lintText(text, 'answer').then((res) => {
          lintCache.current[e.key] = { text, res }
          setAnswerLints((m) => ({ ...m, [e.key]: res }))
        }).catch(() => {})
      }
    }, LINT_MS)
    return () => window.clearTimeout(t)
  }, [draft?.kind, content.essays])

  /* ---- letter sparkle (target = the focused paragraph, else the letter) ---- */
  const letterAssist = useAgentAssist({
    url: draftAssistUrl(draftId),
    target: letterBlock != null ? { paragraph: letterBlock + 1 } : { whole: true },
  })
  const letterAssistHandle = {
    ...letterAssist,
    run: (i: string, s: Parameters<typeof letterAssist.run>[1]) => { save().then(() => letterAssist.run(i, s)) },
  }
  const [assistBlock, setAssistBlock] = useState<number | null>(null)
  useEffect(() => {
    if (letterAssist.state === 'streaming') setAssistBlock(letterBlock)
    if (letterAssist.state === 'done' && letterAssist.result?.draft) {
      adopt(letterAssist.result.draft)
      onChanged()
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [letterAssist.state])

  /* ---- actions ---- */
  const run = async (fn: () => Promise<void>) => {
    setBusy(true)
    setActionError('')
    try { await fn() } catch (e) { setActionError(String((e as Error).message)) } finally { setBusy(false) }
  }

  const restore = (v: number) => run(async () => {
    const d = await save() ?? draftRef.current
    if (!d) return
    adopt(await restoreDraftVersion(d.id, v, d.current_version))
    setViewing(null)
    onChanged()
  })

  const approve = () => run(async () => {
    const d = await save()
    if (!d || dirtyRef.current) return
    try {
      const res = await approveDraft(d.id, override && block ? block.missing : [], d.current_version)
      adopt(res.draft)
      setBlock(null)
      setOverride(false)
      if (agentAware) sendToAgent(approvedMessage(d.id, res.draft.current_version))
      onChanged()
    } catch (e) {
      const b = approvalBlock(e)
      if (b) {
        setBlock({ message: b.message, missing: b.missing_overrides ?? [], blocking: b.lint.blocking ?? [] })
        if (d.kind === 'cover_letter') setLint(b.lint)
        return
      }
      const theirs = conflictDraft(e)
      if (theirs) { setConflict(theirs); return }
      throw e
    }
  })

  const unapprove = () => run(async () => {
    const d = draftRef.current
    if (!d) return
    adopt(await unapproveDraft(d.id))
    onChanged()
  })

  const sendRequest = () => run(async () => {
    const d = await save() ?? draftRef.current
    if (!d || !requestText.trim()) return
    sendToAgent(changesRequestedMessage(d.id, d.current_version, requestText))
    setRequestSent(true)
    setRequestOpen(false)
    setRequestText('')
  })

  /* save conflict: Compare and merge / Keep mine / Discard mine */
  const keepMine = () => run(async () => {
    if (!conflict) return
    const saved = await saveDraft(conflict.id, conflict.current_version, contentRef.current, 'kept my edits')
    setConflict(null)
    adopt(saved)
    onChanged()
  })
  const discardMine = () => { if (conflict) { adopt(conflict); setConflict(null) } }
  const compareMine = () => run(async () => {
    if (!conflict || !draftRef.current) return
    const parked = await parkMyEdits(conflict.id, draftRef.current.current_version, contentRef.current)
    setConflict(null)
    adopt(parked)
    setView('revision')
  })

  /* ---- keyboard: Esc closes, Tab stays inside the modal ---- */
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        if (versionsOpen) { setVersionsOpen(false); return }
        close()
      } else if (e.key === 'Tab' && modalRef.current) {
        const els = [...modalRef.current.querySelectorAll<HTMLElement>(
          'button:not([disabled]), textarea, input, select, a[href], [tabindex]:not([tabindex="-1"])')]
        if (!els.length) return
        const first = els[0], last = els[els.length - 1]
        if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus() }
        else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus() }
        else if (!modalRef.current.contains(document.activeElement)) { e.preventDefault(); first.focus() }
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [close, versionsOpen])

  /* ---- derived ---- */
  const shown: DraftContent = useMemo(() => {
    if (draft && viewing != null) return draft.versions.find((v) => v.v === viewing)?.content ?? {}
    return content
  }, [draft, viewing, content])

  if (!draft) {
    return (
      <Shell modalRef={modalRef} onScrim={onClose}>
        <div style={{ margin: 'auto', fontSize: 13.5, color: 'var(--text-3)', padding: 40 }}>
          {loadError || 'Loading draft…'}
          {loadError && <div style={{ marginTop: 12 }}><button className="btn-soft" onClick={onClose}>Close</button></div>}
        </div>
      </Shell>
    )
  }

  const approved = draft.status === 'approved'
  const superseded = draft.status === 'superseded'
  const autonomousRecord = approved && draft.approval?.actor === 'autonomous'
  const readOnly = approved || superseded || viewing != null || !!conflict
    || letterAssist.state === 'streaming'
  const editable = draft.kind !== 'resume_tailoring'
  const isText = draft.kind === 'cover_letter' || draft.kind === 'note'
  const essays = shown.essays ?? []
  const shortFields = shown.short ?? []

  const findings = draft.kind === 'cover_letter' ? (lint?.findings ?? []) : []
  const letterBlocks = splitBlocks(shown.text ?? '')
  const answerFindings = draft.kind === 'answers'
    ? essays.flatMap((e, i) => (answerLints[e.key]?.findings ?? []).map((f) => ({ ...f, q: i + 1, key: e.key })))
    : []
  const answerBlocking = draft.kind === 'answers' ? [
    ...essays.filter((e) => !e.text.trim()).map((e) => ({ key: e.key, text: `Q${essays.indexOf(e) + 1} has no answer yet` })),
    ...shortFields.filter((s) => s.source === 'need' || !s.value.trim()).map((s) => ({ key: s.key, text: `${s.label} needs you` })),
    ...shortFields.filter((s) => s.source === 'confirm' && s.value.trim()).map((s) => ({ key: s.key, text: `${s.label}: confirm it still holds` })),
  ] : []
  const hardCount = draft.kind === 'cover_letter'
    ? findings.filter((f) => f.severity === 'HARD').length
    : answerFindings.filter((f) => f.severity === 'HARD').length + answerBlocking.length

  const pastFocus = focus && draft.kind === 'answers'
    ? (focus.mode === 'essay'
        ? (() => { const i = essays.findIndex((e) => e.key === focus.key); return i >= 0 ? { label: essays[i].label, target: `Q${i + 1}` } : null })()
        : (() => { const s = shortFields.find((x) => x.key === focus.key); return s ? { label: s.label, target: s.label.replace(/\*$/, '') } : null })())
    : null

  const useAnswer = (text: string) => {
    if (!focus) return
    setUndoUse(clone(contentRef.current))
    const c = clone(contentRef.current)
    if (focus.mode === 'essay') {
      c.essays = (c.essays ?? []).map((e: Essay) => (e.key === focus.key ? { ...e, text, source: 'history' } : e))
    } else {
      c.short = (c.short ?? []).map((s: ShortField) => (s.key === focus.key ? { ...s, value: text, source: 'exact' } : s))
    }
    edit(c)
  }
  const undoUseAnswer = () => { if (undoUse) { edit(undoUse); setUndoUse(null) } }

  const versions = [...draft.versions].sort((a, b) => b.v - a.v)
  const lastAuthor = draft.versions.find((v) => v.v === draft.current_version)?.author

  return (
    <Shell modalRef={modalRef} onScrim={close}>
      {/* header */}
      <div style={{
        display: 'flex', alignItems: 'center', gap: 12, padding: '14px 18px',
        borderBottom: '1px solid var(--border-1)', background: 'var(--bg-rail)', flex: 'none',
      }}>
        <span className="tag" style={{ background: 'var(--chip)', color: 'var(--text-3)' }}>{KIND_TAG[draft.kind]}</span>
        <div style={{ minWidth: 0, flex: 1 }}>
          <div className="serif" style={{ fontSize: 18, fontWeight: 600, lineHeight: 1.2 }}>{draftTitle(draft)}</div>
          <div style={{ fontSize: 12, color: 'var(--text-4)', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
            {jobLine(draft)}
          </div>
        </div>
        <StatusPill status={draft.status} autonomous={autonomousRecord} hasProposed={!!draft.proposed} />
        <div style={{ position: 'relative' }}>
          <button className="btn-soft" style={{ padding: '6px 11px', fontSize: 12.5 }}
            onClick={() => setVersionsOpen((o) => !o)} aria-expanded={versionsOpen}>
            {viewing != null ? `Viewing v${viewing}` : `v${draft.current_version} · ${lastAuthor === 'agent' ? 'Agent' : 'You'}`} ▾
          </button>
          {versionsOpen && (
            <div style={{
              position: 'absolute', right: 0, top: 'calc(100% + 6px)', width: 340, zIndex: 5,
              background: 'var(--bg-card)', border: '1px solid var(--border-3)', borderRadius: 12,
              boxShadow: '0 12px 30px rgba(0,0,0,0.18)', padding: 6, maxHeight: 360, overflowY: 'auto',
            }}>
              <div style={{ fontSize: 11, fontWeight: 700, color: 'var(--text-4)', padding: '6px 8px', letterSpacing: '0.05em' }}>VERSIONS</div>
              {versions.map((v) => (
                <div key={v.v} style={{
                  display: 'flex', alignItems: 'center', gap: 8, padding: '8px', borderRadius: 8,
                  background: v.v === (viewing ?? draft.current_version) ? 'var(--chip)' : undefined,
                }}>
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div style={{ fontSize: 12.5, fontWeight: 600 }}>
                      v{v.v} · {v.author === 'agent' ? 'Agent' : 'You'}
                      {v.v === draft.current_version && <span style={{ color: 'var(--text-4)', fontWeight: 400 }}> · current</span>}
                    </div>
                    <div style={{ fontSize: 11.5, color: 'var(--text-4)', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                      {v.note || '—'} · {fmtTime(v.created_at)}
                    </div>
                  </div>
                  {v.v !== draft.current_version && (
                    <>
                      <button className="linkbtn" onClick={() => { setViewing(v.v); setVersionsOpen(false) }}>View</button>
                      {!approved && !superseded && (
                        <button className="linkbtn" disabled={busy} onClick={() => { setVersionsOpen(false); restore(v.v) }}>Restore</button>
                      )}
                    </>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>
        {isText && (
          <div style={{ display: 'flex', background: 'var(--chip)', borderRadius: 9, padding: 3 }}>
            <button className={`seg${mode === 'write' ? ' on' : ''}`} onClick={() => setMode('write')}>Write</button>
            <button className={`seg${mode === 'source' ? ' on' : ''}`} onClick={() => setMode('source')}>Source</button>
          </div>
        )}
        {draft.kind === 'cover_letter' && !readOnly && (
          <button className={`chip${sidebar ? ' on' : ''}`} onClick={() => setSidebar((s) => !s)}>Past letters</button>
        )}
        <button className="iconbtn" aria-label="Close" onClick={close}>×</button>
      </div>

      {/* state banners */}
      <Banners>
        {superseded && (
          <Banner tone="muted">
            A newer draft replaced this one. It is kept read-only for reference.
            {draft.superseded_by && onOpenDraft && (
              <button className="linkbtn" onClick={() => onOpenDraft(draft.superseded_by!)}>Open the newer draft</button>
            )}
          </Banner>
        )}
        {autonomousRecord && (
          <Banner tone="ok">
            Approved by the autonomous run{draft.approval?.at ? ` at ${fmtTime(draft.approval.at)}` : ''}. This is the record of what was used; read only.
          </Banner>
        )}
        {approved && !autonomousRecord && (
          <Banner tone="ok">
            Approved v{draft.approval?.version}{agentAware ? '. The agent has been told to continue.' : '.'}
            {draft.approval?.override_rules?.length ? ` Overrode ${draft.approval.override_rules.join(', ')}.` : ''}
            {!draft.approval?.consumed_at
              ? <button className="linkbtn" disabled={busy} onClick={unapprove}>Undo</button>
              : <span style={{ color: 'var(--text-4)' }}>The agent already acted on it.</span>}
            <button className="linkbtn" onClick={close}>Back to chat</button>
          </Banner>
        )}
        {viewing != null && (
          <Banner tone="muted">
            Viewing v{viewing} (read only).
            {!approved && !superseded && <button className="linkbtn" disabled={busy} onClick={() => restore(viewing)}>Restore this version</button>}
            <button className="linkbtn" onClick={() => setViewing(null)}>Back to current</button>
          </Banner>
        )}
        {conflict && (
          <ConflictBanner theirs={conflict} mineVersionBase={draft.current_version}
            onCompare={compareMine} onKeepMine={keepMine} onDiscardMine={discardMine} />
        )}
        {draft.proposed && view === 'edit' && !conflict && (
          <Banner tone="draft">
            {draft.proposed.author === 'user'
              ? 'Your unsaved edits are parked for merging.'
              : `The agent proposed a revision${draft.proposed.note ? `: ${draft.proposed.note}` : ''}.`}
            <button className="linkbtn" onClick={() => setView('revision')}>Review changes</button>
          </Banner>
        )}
        {requestSent && !draft.proposed && !approved && (
          <Banner tone="muted">Sent. The agent will open a revision with its proposed changes.</Banner>
        )}
        {(saveError || actionError) && <Banner tone="err">{saveError || actionError}</Banner>}
      </Banners>

      {/* body */}
      <div style={{ flex: 1, minHeight: 0, display: 'flex' }}>
        {view === 'revision' && draft.proposed ? (
          <div style={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column' }}>
            <div style={{ padding: '8px 18px', borderBottom: '1px solid var(--border-1)', flex: 'none' }}>
              <button className="linkbtn" onClick={() => setView('edit')}>← Back to the draft</button>
            </div>
            <div style={{ flex: 1, minHeight: 0, display: 'flex' }}>
              <RevisionReview draft={draft}
                onApplied={(d) => { adopt(d); setView('edit'); setRequestSent(false); onChanged() }}
                onDiscarded={(d) => { adopt(d); setView('edit'); onChanged() }}
                onConflict={(d) => { adopt(d) }} />
            </div>
          </div>
        ) : (
          <>
            {sidebar && draft.kind === 'cover_letter' && !readOnly && (
              <PastLettersSidebar company={draft.job?.company ?? ''}
                onUse={(text) => { setUndoUse(clone(contentRef.current)); edit({ ...contentRef.current, text }) }}
                onUndo={undoUseAnswer} onClose={() => setSidebar(false)} />
            )}
            {sidebar && draft.kind === 'answers' && focus && pastFocus && !readOnly && (
              <PastAnswersSidebar mode={focus.mode} question={pastFocus.label}
                company={draft.job?.company ?? ''} targetLabel={pastFocus.target}
                onUse={useAnswer} onUndo={undoUseAnswer} onClose={() => setSidebar(false)} />
            )}
            <div style={{ flex: 1, minWidth: 0, overflowY: 'auto', padding: '22px 26px 40px', background: 'var(--bg-app)' }}>
              {draft.kind === 'cover_letter' && (
                <>
                  {letterAssist.state !== 'idle' && (
                    <div style={{ maxWidth: 720, margin: '0 auto 12px' }}>
                      <AssistBanner assist={letterAssist}
                        onUndo={() => {
                          const v = letterAssist.result?.previous_version
                          letterAssist.clear()
                          if (v) restore(v)
                        }}
                        onKeep={() => letterAssist.clear()} />
                    </div>
                  )}
                  <LetterEditor
                    text={shown.text ?? ''} mode={mode} readOnly={readOnly} profileName={profileName}
                    findings={viewing == null ? findings : []}
                    onChange={(text) => edit({ ...contentRef.current, text })}
                    onFocusBlock={setLetterBlock}
                    streaming={letterAssist.state === 'streaming'
                      ? { block: assistBlock, preview: letterAssist.preview } : null}
                    cornerSlot={!approved && !superseded && viewing == null && !conflict ? (
                      <SparkleButton assist={letterAssistHandle}
                        disabled={letterAssist.state === 'streaming'}
                        title={letterBlock != null ? `Edit ${blockLabel(letterBlocks, letterBlock)} with the agent` : 'Edit the letter with the agent'}
                        defaultSources={['posting', 'template', 'voice', 'background']}
                        quickPrompts={['Tighten this', 'Make the opener more specific to the company',
                          'Add a concrete metric from my background', 'Match my voice more closely']} />
                    ) : undefined}
                  />
                </>
              )}
              {draft.kind === 'answers' && (
                <AnswersEditor draft={draft} essays={essays} short={shortFields}
                  readOnly={readOnly}
                  onChange={(es, sh) => edit({ ...contentRef.current, essays: es, short: sh })}
                  lints={answerLints} focus={focus}
                  setFocus={setFocus}
                  showPast={(f) => { setFocus(f); setSidebar(true) }}
                  flush={save}
                  onAgentDone={(d) => { adopt(d); onChanged() }}
                  onAgentUndo={(v) => restore(v)}
                  focusRequest={focusRequest} />
              )}
              {draft.kind === 'note' && (
                <NoteEditor draft={draft} text={shown.markdown ?? ''} readOnly={readOnly} mode={mode}
                  onChange={(markdown) => edit({ ...contentRef.current, markdown })}
                  flush={save} onAgentDone={(d) => { adopt(d); onChanged() }} onAgentUndo={restore} />
              )}
              {draft.kind === 'resume_tailoring' && <ResumeChanges draft={draft} content={shown} />}
            </div>
            {/* checks rail */}
            <aside style={{
              width: 280, flex: 'none', borderLeft: '1px solid var(--border-1)', background: 'var(--bg-rail)',
              overflowY: 'auto', padding: '16px 16px 24px', display: 'flex', flexDirection: 'column', gap: 14,
            }}>
              {draft.kind === 'cover_letter' && (
                <LetterChecks lint={lint} blocks={letterBlocks} readOnly={readOnly}
                  onFix={(id, i) => {
                    const raw = (contentRef.current.text ?? '').split(/\n[ \t]*\n/)
                    const bi = raw.findIndex((b) => b.trim() === letterBlocks[i])
                    if (bi < 0) return
                    raw[bi] = mechanicalFix(id, raw[bi])
                    edit({ ...contentRef.current, text: raw.join('\n\n') })
                  }} />
              )}
              {draft.kind === 'answers' && (
                <AnswerChecks findings={answerFindings} blocking={answerBlocking}
                  onGo={(key) => {
                    const isEssay = essays.some((e) => e.key === key)
                    setFocus({ mode: isEssay ? 'essay' : 'short', key })
                    setFocusRequest({ key, n: Date.now() })
                    if (!isEssay) document.getElementById(`field-${key}`)?.scrollIntoView({ behavior: 'smooth', block: 'center' })
                  }} />
              )}
              <div style={{ fontSize: 12, color: 'var(--text-3)', display: 'flex', flexDirection: 'column', gap: 5, marginTop: 'auto' }}>
                {draft.kind === 'cover_letter' && (
                  <>
                    <Stat k="Words" v={lint?.word_count ?? wordCount(shown.text ?? '')} />
                    <Stat k="Body paragraphs" v={lint?.paragraphs ?? '—'} />
                  </>
                )}
                {draft.kind === 'note' && <Stat k="Words" v={wordCount(shown.markdown ?? '')} />}
                {draft.kind === 'answers' && (
                  <Stat k="Essays written" v={`${essays.filter((e) => e.text.trim()).length} of ${essays.length}`} />
                )}
                {editable && (
                  <Stat k="Saved" v={saving ? 'Saving…' : dirty ? 'Unsaved' : savedAt ? fmtTime(savedAt) : fmtTime(draft.updated_at)} />
                )}
              </div>
            </aside>
          </>
        )}
      </div>

      {/* footer */}
      {!approved && !superseded && view === 'edit' && (
        <div style={{
          flex: 'none', borderTop: '1px solid var(--border-1)', padding: '12px 18px',
          background: 'var(--bg-rail)', display: 'flex', flexDirection: 'column', gap: 10,
        }}>
          {requestOpen && (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
              <div style={{ fontSize: 12.5, color: 'var(--text-2)' }}>
                What should the agent change? It will propose a revision you can review.
              </div>
              <textarea value={requestText} onChange={(e) => setRequestText(e.target.value)} rows={2} autoFocus
                placeholder="e.g. Make ¶2 about the Stripe integration work, and cut the last sentence."
                style={{
                  border: '1px solid var(--border-3)', borderRadius: 10, padding: '8px 10px', fontSize: 13.5,
                  background: 'var(--bg-card)', color: 'var(--ink)', outline: 'none',
                }} />
              <div style={{ display: 'flex', gap: 8 }}>
                <button className="btn-primary" disabled={!requestText.trim() || busy || !chatConnected} onClick={sendRequest}>
                  Send to agent
                </button>
                <button className="btn-soft" onClick={() => setRequestOpen(false)}>Cancel</button>
                {!chatConnected && <span style={{ fontSize: 12, color: 'var(--text-4)', alignSelf: 'center' }}>The agent is not connected.</span>}
              </div>
            </div>
          )}
          {block && (
            <div style={{
              fontSize: 12.5, color: 'var(--clay-text)', background: 'var(--accent-soft)',
              borderRadius: 10, padding: '9px 12px', display: 'flex', flexDirection: 'column', gap: 6,
            }}>
              <div>{block.blocking.length ? block.blocking.join(' · ') : block.message}</div>
              {block.missing.length > 0 && block.blocking.length === 0 && (
                <label style={{ display: 'flex', gap: 8, alignItems: 'center', color: 'var(--text-2)', cursor: 'pointer' }}>
                  <input type="checkbox" checked={override} onChange={(e) => setOverride(e.target.checked)}
                    style={{ accentColor: 'var(--clay)' }} />
                  Approve anyway, overriding {block.missing.join(', ')} (recorded on the draft)
                </label>
              )}
            </div>
          )}
          <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
            <span style={{ fontSize: 12, color: 'var(--text-4)', flex: 1 }}>
              {draft.kind === 'resume_tailoring'
                ? 'Approving accepts these resume changes.'
                : agentAware ? 'Approving tells the agent to continue.'
                  : draft.kind === 'cover_letter' ? 'Approving saves the letter for this job.'
                    : draft.kind === 'answers' ? 'Approving saves these answers for this job.' : ''}
              {hardCount > 0 && !block && ` ${hardCount} blocking check${hardCount > 1 ? 's' : ''}.`}
            </span>
            {!requestOpen && (
              <button className="btn-soft" disabled={busy || !!conflict || viewing != null}
                onClick={() => { setRequestOpen(true); setRequestSent(false) }}>Request changes</button>
            )}
            <button className="btn-primary"
              disabled={busy || saving || !!conflict || viewing != null || letterAssist.state === 'streaming'
                || (!!block && (block.blocking.length > 0 || (block.missing.length > 0 && !override)))}
              onClick={approve}>
              {busy ? 'Working…' : block && override ? 'Approve anyway' : agentAware ? 'Approve and continue' : 'Approve'}
            </button>
          </div>
        </div>
      )}
    </Shell>
  )
}

/* ---------------------------------------------------------------------- */

function Shell({ children, modalRef, onScrim }: {
  children: React.ReactNode; modalRef: React.RefObject<HTMLDivElement>; onScrim: () => void
}) {
  return (
    <div onMouseDown={(e) => { if (e.target === e.currentTarget) onScrim() }} style={{
      position: 'fixed', inset: 0, background: 'var(--scrim)', zIndex: 70,
      display: 'flex', alignItems: 'center', justifyContent: 'center', animation: 'fadeUp .18s ease',
    }}>
      <div ref={modalRef} role="dialog" aria-modal="true" style={{
        width: 'min(1240px, calc(100vw - 56px))', minWidth: 'min(1080px, calc(100vw - 56px))',
        height: 'calc(100vh - 56px)', background: 'var(--bg-app)', borderRadius: 18,
        overflow: 'hidden', display: 'flex', flexDirection: 'column',
        boxShadow: '0 24px 70px rgba(0,0,0,0.35)', border: '1px solid var(--border-2)',
      }}>{children}</div>
    </div>
  )
}

function Banners({ children }: { children: React.ReactNode }) {
  const items = (Array.isArray(children) ? children : [children]).filter(Boolean)
  if (!items.length) return null
  return <div style={{ flex: 'none', display: 'flex', flexDirection: 'column' }}>{children}</div>
}

function Banner({ tone, children }: { tone: 'ok' | 'draft' | 'muted' | 'err'; children: React.ReactNode }) {
  const c = {
    ok: ['var(--sage-soft)', 'var(--sage-text)'],
    draft: ['var(--amber-soft)', 'var(--amber-text)'],
    muted: ['var(--chip)', 'var(--text-2)'],
    err: ['var(--accent-soft)', 'var(--clay-text)'],
  }[tone]
  return (
    <div style={{
      background: c[0], color: c[1], fontSize: 12.5, padding: '8px 18px', display: 'flex',
      alignItems: 'center', gap: 12, flexWrap: 'wrap', borderBottom: '1px solid var(--border-1)',
    }}>{children}</div>
  )
}

function Stat({ k, v }: { k: string; v: React.ReactNode }) {
  return (
    <div style={{ display: 'flex', justifyContent: 'space-between' }}>
      <span>{k}</span><span style={{ color: 'var(--ink)', fontWeight: 600 }}>{v}</span>
    </div>
  )
}

function CheckRow({ id, severity, message, where, onWhere, onFix }: {
  id: string; severity: 'HARD' | 'SOFT'; message: string; where?: string
  onWhere?: () => void; onFix?: () => void
}) {
  return (
    <div style={{ display: 'flex', gap: 8, fontSize: 12.5, lineHeight: 1.45 }}>
      <span className="tag" style={{
        flex: 'none', height: 'fit-content', marginTop: 1,
        background: severity === 'HARD' ? 'var(--accent-soft)' : 'var(--amber-soft)',
        color: severity === 'HARD' ? 'var(--clay-text)' : 'var(--amber-text)',
      }}>{id}</span>
      <div style={{ minWidth: 0 }}>
        <div style={{ color: 'var(--text-2)' }}>{message}</div>
        <div style={{ display: 'flex', gap: 10 }}>
          {where && (onWhere
            ? <button className="linkbtn" onClick={onWhere}>{where}</button>
            : <span style={{ fontSize: 11.5, color: 'var(--text-4)' }}>{where}</span>)}
          {onFix && <button className="linkbtn" onClick={onFix}>Fix{where ? ` in ${where}` : ''}</button>}
        </div>
      </div>
    </div>
  )
}

function RailHeading({ children }: { children: React.ReactNode }) {
  return <div style={{ fontSize: 11, fontWeight: 700, letterSpacing: '0.05em', color: 'var(--text-4)' }}>{children}</div>
}

function LetterChecks({ lint, blocks, readOnly, onFix }: {
  lint: LintResult | null; blocks: string[]; readOnly: boolean; onFix: (id: string, block: number) => void
}) {
  if (!lint) {
    return <div><RailHeading>WRITING CHECKS</RailHeading>
      <div style={{ fontSize: 12.5, color: 'var(--text-4)', marginTop: 8 }}>Checks run as you write.</div></div>
  }
  const hard = lint.findings.filter((f) => f.severity === 'HARD')
  const soft = lint.findings.filter((f) => f.severity === 'SOFT')
  const row = (f: LintResult['findings'][number], i: number) => {
    const b = findingBlock(blocks, f)
    const where = b != null ? blockLabel(blocks, b) : undefined
    return <CheckRow key={`${f.id}-${i}`} id={f.id} severity={f.severity} message={f.message} where={where}
      onFix={!readOnly && b != null && FIXABLE.has(f.id) ? () => onFix(f.id, b) : undefined} />
  }
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      <RailHeading>WRITING CHECKS</RailHeading>
      {!hard.length && !soft.length && <div style={{ fontSize: 12.5, color: 'var(--sage-text)' }}>All checks pass.</div>}
      {hard.length > 0 && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 9 }}>
          <div style={{ fontSize: 12, fontWeight: 600, color: 'var(--clay-text)' }}>{hard.length} blocking</div>
          {hard.map(row)}
        </div>
      )}
      {soft.length > 0 && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 9 }}>
          <div style={{ fontSize: 12, fontWeight: 600, color: 'var(--amber-text)' }}>{soft.length} advisory</div>
          {soft.map(row)}
        </div>
      )}
      <div style={{ fontSize: 11.5, color: 'var(--text-4)', lineHeight: 1.45 }}>
        Blocking checks stop approval unless you override. Advisory checks are reminders from your template.
      </div>
    </div>
  )
}

function AnswerChecks({ findings, blocking, onGo }: {
  findings: (LintResult['findings'][number] & { q: number; key: string })[]
  blocking: { key: string; text: string }[]
  onGo: (key: string) => void
}) {
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      <RailHeading>CHECKS</RailHeading>
      {!findings.length && !blocking.length && <div style={{ fontSize: 12.5, color: 'var(--sage-text)' }}>Everything is answered and passes.</div>}
      {blocking.length > 0 && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 7 }}>
          <div style={{ fontSize: 12, fontWeight: 600, color: 'var(--clay-text)' }}>{blocking.length} to finish before approving</div>
          {blocking.map((b) => (
            <button key={b.key + b.text} className="linkbtn" onClick={() => onGo(b.key)}
              style={{ textAlign: 'left', color: 'var(--text-2)', fontWeight: 500 }}>• {b.text}</button>
          ))}
        </div>
      )}
      {findings.map((f, i) => (
        <CheckRow key={i} id={f.id} severity={f.severity} message={f.message} where={`Q${f.q}`} onWhere={() => onGo(f.key)} />
      ))}
    </div>
  )
}

function NoteEditor({ draft, text, readOnly, mode, onChange, flush, onAgentDone, onAgentUndo }: {
  draft: Draft; text: string; readOnly: boolean; mode: 'write' | 'source'
  onChange: (t: string) => void; flush: () => Promise<unknown>
  onAgentDone: (d: Draft) => void; onAgentUndo: (v: number) => void
}) {
  const assist = useAgentAssist({ url: draftAssistUrl(draft.id), target: { whole: true } })
  const handle = { ...assist, run: (i: string, s: Parameters<typeof assist.run>[1]) => { flush().then(() => assist.run(i, s)) } }
  useEffect(() => {
    if (assist.state === 'done' && assist.result?.draft) onAgentDone(assist.result.draft)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [assist.state])
  const streaming = assist.state === 'streaming'
  return (
    <div style={{ maxWidth: 720, margin: '0 auto' }}>
      {assist.state !== 'idle' && (
        <div style={{ marginBottom: 12 }}>
          <AssistBanner assist={assist} onKeep={() => assist.clear()}
            onUndo={() => { const v = assist.result?.previous_version; assist.clear(); if (v) onAgentUndo(v) }} />
        </div>
      )}
      <div className="card" style={{ position: 'relative', padding: '20px 24px' }}>
        {!readOnly && (
          <div style={{ position: 'absolute', top: 12, right: 12 }}>
            <SparkleButton assist={handle} disabled={streaming} title="Edit the note with the agent"
              defaultSources={['background', 'stories']} />
          </div>
        )}
        <AutoTextarea value={streaming ? assist.preview : text} readOnly={readOnly || streaming}
          highlight={streaming} minRows={14} fontSize={mode === 'source' ? 13 : 14.5}
          placeholder="Write a note…" onChange={onChange} />
      </div>
    </div>
  )
}

function ResumeChanges({ draft, content }: { draft: Draft; content: DraftContent }) {
  const changes = content.changes ?? []
  return (
    <div style={{ display: 'flex', gap: 22, alignItems: 'flex-start', flexWrap: 'wrap' }}>
      <div style={{ flex: '1 1 380px', minWidth: 0, display: 'flex', flexDirection: 'column', gap: 10 }}>
        <div className="serif" style={{ fontSize: 16, fontWeight: 600 }}>{changes.length} changes to your resume</div>
        {changes.map((c, i) => (
          <div key={i} className="card" style={{ padding: '11px 14px', fontSize: 13 }}>
            <div style={{ fontSize: 11.5, color: 'var(--text-4)', marginBottom: 5 }}>
              {c.label || (c.op === 'delete' ? 'Removed line' : 'Edited line')}{c.index != null ? ` · paragraph ${c.index}` : ''}
            </div>
            {c.before && (
              <div style={{ background: 'var(--del-bg)', borderRadius: 6, padding: '5px 8px', marginBottom: 4,
                textDecoration: c.op === 'delete' ? 'line-through' : undefined, color: 'var(--text-2)' }}>
                <span style={{ color: 'var(--del-sign)', fontWeight: 700, marginRight: 6 }}>−</span>{c.before}
              </div>
            )}
            {c.after && c.op !== 'delete' && (
              <div style={{ background: 'var(--add-bg)', borderRadius: 6, padding: '5px 8px', color: 'var(--ink)' }}>
                <span style={{ color: 'var(--add-sign)', fontWeight: 700, marginRight: 6 }}>+</span>{c.after}
              </div>
            )}
          </div>
        ))}
      </div>
      {content.pdf_path && (
        <div style={{ flex: '1 1 420px', minWidth: 0, background: 'var(--paper-stage)', borderRadius: 12, padding: 12 }}>
          <iframe title="Tailored resume PDF" src={draftPdfUrl(draft.id)}
            style={{ width: '100%', height: 640, border: 'none', borderRadius: 6, background: '#fff' }} />
        </div>
      )}
    </div>
  )
}
