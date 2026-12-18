import { useEffect, useRef } from 'react'
import { draftAssistUrl, wordCount } from '../api'
import type { Draft, Essay, EssaySource, LintResult, ShortField, ShortSource } from '../types'
import { AssistBanner, SparkleButton, useAgentAssist } from './AgentAssist'
import { AutoTextarea, FIXABLE, mechanicalFix } from './LetterEditor'

/* One page of application answers: every essay question (with past answers,
   sparkle live edit, word count, checks and provenance) and the short-field
   grid with source badges. Short fields reuse ONLY exact past matches; a
   conditional match must be confirmed. */

export type AnswerFocus = { mode: 'essay' | 'short'; key: string } | null

const ESSAY_PROVENANCE: Record<EssaySource, string> = {
  not_started: 'Not started',
  crafted: 'Drafted by the agent',
  history: 'Started from a past answer',
  agent_edit: 'Rewritten by the agent',
  user: 'Written by you',
}

const SHORT_BADGE: Record<ShortSource, { label: string; bg: string; fg: string }> = {
  exact: { label: 'Exact match', bg: 'var(--sage-soft)', fg: 'var(--sage-text)' },
  confirm: { label: 'Confirm', bg: 'var(--amber-soft)', fg: 'var(--amber-text)' },
  typed: { label: 'You', bg: 'var(--chip)', fg: 'var(--text-3)' },
  need: { label: 'Needs you', bg: 'var(--accent-soft)', fg: 'var(--clay-text)' },
}

interface Props {
  draft: Draft
  essays: Essay[]
  short: ShortField[]
  onChange: (essays: Essay[], short: ShortField[]) => void
  readOnly: boolean
  lints: Record<string, LintResult>
  focus: AnswerFocus
  setFocus: (f: AnswerFocus) => void
  showPast: (f: AnswerFocus) => void
  flush: () => Promise<unknown>
  onAgentDone: (d: Draft) => void
  onAgentUndo: (previousVersion: number) => void
  focusRequest?: { key: string; n: number } | null   // scroll a question into view
}

export default function AnswersEditor({
  draft, essays, short, onChange, readOnly, lints, focus, setFocus, showPast, flush,
  onAgentDone, onAgentUndo, focusRequest,
}: Props) {
  const setEssay = (i: number, patch: Partial<Essay>) => {
    const next = essays.map((e, j) => (j === i ? { ...e, ...patch } : e))
    onChange(next, short)
  }
  const setShort = (i: number, patch: Partial<ShortField>) => {
    const next = short.map((s, j) => (j === i ? { ...s, ...patch } : s))
    onChange(essays, next)
  }

  return (
    <div style={{ maxWidth: 760, margin: '0 auto', display: 'flex', flexDirection: 'column', gap: 18 }}>
      {essays.length === 0 && short.length === 0 && (
        <div className="card" style={{ padding: 22, fontSize: 13.5, color: 'var(--text-3)' }}>
          No questions on this page yet.
        </div>
      )}
      {essays.map((e, i) => (
        <EssayBlock
          key={e.key} n={i + 1} essay={e} draft={draft} readOnly={readOnly}
          lint={lints[e.key]} focused={focus?.mode === 'essay' && focus.key === e.key}
          scrollTo={focusRequest?.key === e.key ? focusRequest.n : 0}
          onFocus={() => setFocus({ mode: 'essay', key: e.key })}
          onPast={() => showPast({ mode: 'essay', key: e.key })}
          onText={(text) => setEssay(i, { text, source: 'user' })}
          flush={flush} onAgentDone={onAgentDone} onAgentUndo={onAgentUndo}
        />
      ))}

      {short.length > 0 && (
        <section className="card" style={{ padding: '16px 18px' }}>
          <div style={{ display: 'flex', alignItems: 'baseline', gap: 10, marginBottom: 12 }}>
            <h3 className="serif" style={{ margin: 0, fontSize: 16, fontWeight: 600 }}>Short fields</h3>
            <span style={{ fontSize: 12, color: 'var(--text-4)' }}>
              Filled only from exact past matches. Anything else needs you.
            </span>
          </div>
          <div style={{ display: 'grid', gridTemplateColumns: 'minmax(0,1fr) minmax(0,1fr)', gap: '12px 18px' }}>
            {short.map((s, i) => {
              const badge = SHORT_BADGE[s.source]
              const focused = focus?.mode === 'short' && focus.key === s.key
              return (
                <div key={s.key} id={`field-${s.key}`} style={{
                  padding: '9px 11px', borderRadius: 10,
                  border: `1px solid ${focused ? 'var(--border-4)' : 'var(--border-1)'}`,
                  background: 'var(--bg-app)',
                }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 6 }}>
                    <label style={{ flex: 1, minWidth: 0, fontSize: 12.5, fontWeight: 600, color: 'var(--text-2)' }}>
                      {s.label}
                    </label>
                    <span className="tag" style={{ background: badge.bg, color: badge.fg }}>{badge.label}</span>
                  </div>
                  {s.options && s.options.length > 0 ? (
                    <select value={s.value} disabled={readOnly}
                      onFocus={() => setFocus({ mode: 'short', key: s.key })}
                      onChange={(e) => setShort(i, { value: e.target.value, source: e.target.value ? 'typed' : 'need' })}
                      style={inputStyle}>
                      <option value="">Choose…</option>
                      {s.options.map((o) => <option key={o} value={o}>{o}</option>)}
                    </select>
                  ) : (
                    <input value={s.value} readOnly={readOnly}
                      onFocus={() => setFocus({ mode: 'short', key: s.key })}
                      onChange={(e) => setShort(i, { value: e.target.value, source: e.target.value.trim() ? 'typed' : 'need' })}
                      placeholder="Your answer" style={inputStyle} />
                  )}
                  <div style={{ display: 'flex', gap: 12, marginTop: 6 }}>
                    {s.source === 'confirm' && !readOnly && (
                      <button className="linkbtn" onClick={() => setShort(i, { source: 'exact' })}>
                        Confirm it still holds
                      </button>
                    )}
                    {!readOnly && (
                      <button className="linkbtn" style={{ color: 'var(--text-3)' }}
                        onClick={() => showPast({ mode: 'short', key: s.key })}>Past answers</button>
                    )}
                  </div>
                </div>
              )
            })}
          </div>
        </section>
      )}
    </div>
  )
}

const inputStyle: React.CSSProperties = {
  width: '100%', border: '1px solid var(--border-3)', borderRadius: 8, padding: '7px 9px',
  fontSize: 13.5, background: 'var(--bg-card)', color: 'var(--ink)', outline: 'none',
}

function EssayBlock({
  n, essay, draft, readOnly, lint, focused, scrollTo, onFocus, onPast, onText, flush, onAgentDone, onAgentUndo,
}: {
  n: number
  essay: Essay
  draft: Draft
  readOnly: boolean
  lint?: LintResult
  focused: boolean
  scrollTo: number
  onFocus: () => void
  onPast: () => void
  onText: (t: string) => void
  flush: () => Promise<unknown>
  onAgentDone: (d: Draft) => void
  onAgentUndo: (v: number) => void
}) {
  const ref = useRef<HTMLElement>(null)
  useEffect(() => {
    if (scrollTo) ref.current?.scrollIntoView({ behavior: 'smooth', block: 'center' })
  }, [scrollTo])
  const assist = useAgentAssist({ url: draftAssistUrl(draft.id), target: { essay_key: essay.key } })
  // Save local edits before the agent reads the draft (the server uses its
  // current version as the base when none is given).
  const handle = { ...assist, run: (i: string, s: Parameters<typeof assist.run>[1]) => {
    flush().then(() => assist.run(i, s))
  } }
  useEffect(() => {
    if (assist.state === 'done' && assist.result?.draft) onAgentDone(assist.result.draft)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [assist.state])

  const words = wordCount(essay.text)
  const over = essay.limit_words != null && words > essay.limit_words
  const findings = (lint?.findings ?? [])
  const streaming = assist.state === 'streaming'
  return (
    <section ref={ref} id={`field-${essay.key}`} className="card" style={{
      padding: '16px 18px', position: 'relative',
      borderColor: focused ? 'var(--border-4)' : undefined,
    }}>
      {!readOnly && (
        <div style={{ position: 'absolute', top: 12, right: 12 }}>
          <SparkleButton assist={handle} disabled={streaming}
            title={`Edit Q${n} with the agent`}
            defaultSources={['posting', 'background', 'stories', 'history']}
            quickPrompts={['Tighten to the word limit', 'Make it more specific to this company',
              'Use a concrete metric from my background', 'Make it sound more like me']} />
        </div>
      )}
      <div style={{ display: 'flex', gap: 10, alignItems: 'baseline', paddingRight: 44 }}>
        <span style={{ fontSize: 12, fontWeight: 700, color: 'var(--text-4)' }}>Q{n}</span>
        <h3 style={{ margin: 0, fontSize: 14.5, fontWeight: 600, lineHeight: 1.4 }}>{essay.label}</h3>
      </div>
      <div style={{ fontSize: 12, color: 'var(--text-4)', margin: '3px 0 8px 26px' }}>
        {essay.limit_words ? `Limit ${essay.limit_words} words` : 'No word limit stated'}
      </div>
      <AssistBanner assist={assist}
        onUndo={() => {
          const v = assist.result?.previous_version
          assist.clear()
          if (v) onAgentUndo(v)
        }}
        onKeep={() => assist.clear()} />
      <div style={{ border: '1px solid var(--border-2)', borderRadius: 10, background: 'var(--bg-app)' }}>
        <AutoTextarea
          value={streaming ? assist.preview : essay.text}
          readOnly={readOnly || streaming}
          highlight={streaming}
          minRows={4}
          placeholder="Write your answer, or start from a past answer."
          onFocus={onFocus}
          onChange={onText}
        />
      </div>
      <div style={{ display: 'flex', alignItems: 'center', gap: 14, marginTop: 8, fontSize: 12, flexWrap: 'wrap' }}>
        <span style={{ color: over ? 'var(--clay-text)' : 'var(--text-4)', fontWeight: over ? 600 : 400 }}>
          {words}{essay.limit_words ? ` / ${essay.limit_words}` : ''} words
        </span>
        <span style={{ color: 'var(--text-4)' }}>{ESSAY_PROVENANCE[essay.source]}</span>
        {!readOnly && <button className="linkbtn" onClick={onPast}>Past answers</button>}
      </div>
      {findings.length > 0 && (
        <div style={{ marginTop: 8, display: 'flex', flexDirection: 'column', gap: 4 }}>
          {findings.map((f, i) => (
            <div key={i} style={{ fontSize: 12, display: 'flex', gap: 8, alignItems: 'baseline' }}>
              <span className="tag" style={{
                background: f.severity === 'HARD' ? 'var(--accent-soft)' : 'var(--amber-soft)',
                color: f.severity === 'HARD' ? 'var(--clay-text)' : 'var(--amber-text)',
              }}>{f.id}</span>
              <span style={{ color: 'var(--text-2)' }}>{f.message}</span>
              {!readOnly && FIXABLE.has(f.id) && (
                <button className="linkbtn" onClick={() => onText(mechanicalFix(f.id, essay.text))}>Fix</button>
              )}
            </div>
          ))}
        </div>
      )}
    </section>
  )
}
