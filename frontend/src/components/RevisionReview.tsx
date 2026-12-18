import { useMemo, useState } from 'react'
import type { CSSProperties, ReactNode } from 'react'
import {
  applyProposed, conflictDraft, discardProposed, joinBlocks, splitBlocks, wordCount,
} from '../api'
import type { Draft, DraftContent, DraftKind, Essay, ShortField } from '../types'

/* ---------------------------------------------------------------------------
   Agent revision review: a GitHub-PR-style change set over draft.proposed.
   Text kinds pair blank-line blocks by position (¶n <-> ¶n), the same rule
   src/drafts.py merge_proposed applies; answers pair essays/short fields by key.
   --------------------------------------------------------------------------- */

type OpKind = 'ctx' | 'add' | 'del'
interface Op { k: OpKind; t: string; o?: number; n?: number }

interface Hunk {
  id: string                 // UI key: '¶3', 'essay:<key>', 'short:<key>'
  token: string              // what the server takes: '¶3' (include) or the key (include_keys)
  type: 'para' | 'essay' | 'short'
  label: string
  title?: string             // 'new paragraph' / 'removed' / 'new question'
  ops: Op[]                  // para + essay: sentence diff
  before?: string            // short field values
  after?: string
  adds: number
  dels: number
  reverts: number | null     // the user version this change would undo
}

type TextRow =
  | { type: 'same'; label: string; ops: Op[]; preview: string }
  | { type: 'hunk'; hunk: Hunk }

/* Sentences within one paragraph. Line breaks are boundaries too (sign-offs,
   markdown lists); a period only ends a sentence when whitespace follows, so
   "3.5x" and "stripe.com" stay whole. */
export function sentences(text: string): string[] {
  const out: string[] = []
  for (const line of (text ?? '').split(/\n+/)) {
    const re = /[.!?]+["')\]]*\s+/g
    let start = 0
    let m: RegExpExecArray | null
    while ((m = re.exec(line))) {
      const end = m.index + m[0].length
      out.push(line.slice(start, end).trim())
      start = end
    }
    out.push(line.slice(start).trim())
  }
  return out.filter(Boolean)
}

/* Longest-common-subsequence diff over sentences (ported from the prototype). */
export function diffSentences(a: string[], b: string[]): Op[] {
  const m = a.length
  const n = b.length
  const L: number[][] = Array.from({ length: m + 1 }, () => new Array<number>(n + 1).fill(0))
  for (let i = m - 1; i >= 0; i--) {
    for (let j = n - 1; j >= 0; j--) {
      L[i][j] = a[i] === b[j] ? L[i + 1][j + 1] + 1 : Math.max(L[i + 1][j], L[i][j + 1])
    }
  }
  const out: Op[] = []
  let i = 0
  let j = 0
  while (i < m && j < n) {
    if (a[i] === b[j]) { out.push({ k: 'ctx', t: a[i] }); i++; j++ }
    else if (L[i + 1][j] >= L[i][j + 1]) out.push({ k: 'del', t: a[i++] })
    else out.push({ k: 'add', t: b[j++] })
  }
  while (i < m) out.push({ k: 'del', t: a[i++] })
  while (j < n) out.push({ k: 'add', t: b[j++] })
  return out
}

const textOf = (kind: DraftKind, c?: DraftContent | null) =>
  (kind === 'note' ? c?.markdown : c?.text) ?? ''

const contentAt = (d: Draft, v: number | null | undefined) =>
  d.versions.find((x) => x.v === v)?.content ?? null

/* User versions written after the agent's base, newest first. A proposal the
   user parked themselves (author 'user', from a save conflict) reverts nothing. */
const userEditsSince = (d: Draft, base: number) =>
  d.proposed?.author === 'user' ? []
    : d.versions.filter((x) => x.author === 'user' && x.v > base).sort((x, y) => y.v - x.v)

const countOps = (ops: Op[]) => ({
  adds: ops.filter((o) => o.k === 'add').length,
  dels: ops.filter((o) => o.k === 'del').length,
})

const fmtTime = (iso: string) => {
  const t = new Date(iso)
  return isNaN(t.getTime()) ? '' : t.toLocaleString([], {
    month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit',
  })
}

const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`

/* ---- text kinds (cover_letter, note) ---- */
function buildTextRows(d: Draft): TextRow[] {
  const p = d.proposed!
  const cur = splitBlocks(textOf(d.kind, contentAt(d, d.current_version)))
  const prop = splitBlocks(textOf(d.kind, p.content))
  const base = splitBlocks(textOf(d.kind, contentAt(d, p.based_on)))
  const edits = userEditsSince(d, p.based_on).map((v) => ({ v: v.v, blocks: splitBlocks(textOf(d.kind, v.content)) }))

  const rows: TextRow[] = []
  let o = 1
  let n = 1
  for (let i = 0; i < Math.max(cur.length, prop.length); i++) {
    const label = `¶${i + 1}`
    if (cur[i] === prop[i]) {
      const ops = sentences(cur[i]).map((t) => ({ k: 'ctx' as const, t, o: o++, n: n++ }))
      rows.push({ type: 'same', label, ops, preview: cur[i] })
      continue
    }
    const ops = diffSentences(sentences(cur[i] ?? ''), sentences(prop[i] ?? '')).map((op) => (
      op.k === 'ctx' ? { ...op, o: o++, n: n++ } : op.k === 'del' ? { ...op, o: o++ } : { ...op, n: n++ }))
    // The user's edit to this position is still in the current text, and the
    // agent worked from a version before it: applying would overwrite it.
    const userEdit = cur[i] !== base[i] ? edits.find((e) => e.blocks[i] !== base[i]) : undefined
    rows.push({
      type: 'hunk',
      hunk: {
        id: label, token: label, type: 'para', label, ops, ...countOps(ops),
        title: cur[i] === undefined ? 'new paragraph' : prop[i] === undefined ? 'removed' : undefined,
        reverts: userEdit?.v ?? null,
      },
    })
  }
  return rows
}

/* ---- answers ---- */
interface AnswerDiff {
  hunks: Hunk[]
  sameEssays: Essay[]
  sameShort: ShortField[]
}

function buildAnswerDiff(d: Draft): AnswerDiff {
  const p = d.proposed!
  const cur = contentAt(d, d.current_version) ?? {}
  const base = contentAt(d, p.based_on) ?? {}
  const edits = userEditsSince(d, p.based_on)
  const byKey = <T extends { key: string }>(xs?: T[]) => new Map((xs ?? []).map((x) => [x.key, x]))

  const essayText = (c: DraftContent | null, key: string) => byKey(c?.essays).get(key)?.text ?? ''
  const shortValue = (c: DraftContent | null, key: string) => byKey(c?.short).get(key)?.value ?? ''
  const revertOf = (read: (c: DraftContent | null) => string) => {
    if (read(cur) === read(base)) return null
    return edits.find((v) => read(v.content) !== read(base))?.v ?? null
  }

  const hunks: Hunk[] = []
  const sameEssays: Essay[] = []
  const sameShort: ShortField[] = []

  const propEssays = byKey(p.content.essays)
  const curEssays = byKey(cur.essays)
  const essayHunk = (e: Essay, before: Essay | undefined): Hunk => {
    const ops = diffSentences(sentences(before?.text ?? ''), sentences(e.text))
    return {
      id: `essay:${e.key}`, token: e.key, type: 'essay', label: e.label || before?.label || e.key,
      title: before ? undefined : 'new question', ops, ...countOps(ops),
      reverts: before ? revertOf((c) => essayText(c, e.key)) : null,
    }
  }
  for (const c of cur.essays ?? []) {
    const e = propEssays.get(c.key)
    if (e && e.text !== c.text) hunks.push(essayHunk(e, c))
    else sameEssays.push(c)
  }
  for (const e of p.content.essays ?? []) if (!curEssays.has(e.key)) hunks.push(essayHunk(e, undefined))

  const propShort = byKey(p.content.short)
  const curShort = byKey(cur.short)
  const shortHunk = (s: ShortField, before: ShortField | undefined): Hunk => ({
    id: `short:${s.key}`, token: s.key, type: 'short', label: s.label || before?.label || s.key,
    title: before ? undefined : 'new field', ops: [], before: before?.value ?? '', after: s.value,
    adds: 1, dels: before?.value ? 1 : 0,
    reverts: before ? revertOf((c) => shortValue(c, s.key)) : null,
  })
  for (const c of cur.short ?? []) {
    const s = propShort.get(c.key)
    if (s && s.value !== c.value) hunks.push(shortHunk(s, c))
    else sameShort.push(c)
  }
  for (const s of p.content.short ?? []) if (!curShort.has(s.key)) hunks.push(shortHunk(s, undefined))

  return { hunks, sameEssays, sameShort }
}

/* Client-side preview of merge_proposed for the word count in the apply box. */
function mergedWords(d: Draft, included: Set<string>): number {
  const cur = splitBlocks(textOf(d.kind, contentAt(d, d.current_version)))
  const prop = splitBlocks(textOf(d.kind, d.proposed?.content))
  const out: string[] = []
  for (let i = 0; i < Math.max(cur.length, prop.length); i++) {
    const pick = included.has(`¶${i + 1}`) ? prop : cur
    if (i < pick.length) out.push(pick[i])
  }
  return wordCount(joinBlocks(out))
}

/* ---- small presentational pieces ---- */
function Switch({ on, onChange, label }: { on: boolean; onChange: (v: boolean) => void; label: string }) {
  return (
    <button role="switch" aria-checked={on} aria-label={label} onClick={() => onChange(!on)} style={{
      position: 'relative', width: 38, height: 22, borderRadius: 12, border: 'none', padding: 0,
      cursor: 'pointer', flex: 'none', background: on ? 'var(--sage)' : 'var(--border-4)',
      transition: 'background .15s',
    }}>
      <span style={{
        position: 'absolute', top: 3, left: on ? 19 : 3, width: 16, height: 16,
        borderRadius: '50%', background: '#fffdf8', transition: 'left .15s',
      }} />
    </button>
  )
}

const WarnIcon = () => (
  <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="var(--amber)" strokeWidth="2"
    strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" style={{ flex: 'none' }}>
    <path d="M12 9v4M12 17h.01M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z" />
  </svg>
)

const SparkleIcon = () => (
  <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"
    strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9z" />
    <path d="M19 16l.7 1.8 1.8.7-1.8.7-.7 1.8-.7-1.8-1.8-.7 1.8-.7z" />
  </svg>
)

const MONO = 'ui-monospace, SFMono-Regular, Menlo, monospace'

const LINE_BG: Record<OpKind, string> = { ctx: 'transparent', add: 'var(--add-bg)', del: 'var(--del-bg)' }

function DiffLine({ op, muted }: { op: Op; muted?: boolean }) {
  const sign = op.k === 'add' ? '+' : op.k === 'del' ? '−' : ''
  const num: CSSProperties = {
    fontFamily: MONO, fontSize: 11, color: 'var(--text-5)', textAlign: 'right',
    padding: '4px 8px 0 0', userSelect: 'none',
  }
  return (
    <div className="serif" style={{
      display: 'grid', gridTemplateColumns: '36px 36px 22px minmax(0,1fr)',
      fontSize: 13.5, lineHeight: 1.55, background: LINE_BG[op.k],
    }}>
      <span style={num}>{op.o ?? ''}</span>
      <span style={num}>{op.n ?? ''}</span>
      <span style={{
        fontFamily: MONO, fontWeight: 700, paddingTop: 3, textAlign: 'center',
        color: op.k === 'add' ? 'var(--add-sign)' : 'var(--del-sign)',
      }}>{sign}</span>
      <span style={{
        padding: '3px 14px 3px 2px', whiteSpace: 'pre-wrap', overflowWrap: 'anywhere',
        color: muted ? 'var(--text-3)' : 'var(--ink)',
        textDecoration: op.k === 'del' ? 'line-through' : undefined,
        textDecorationColor: 'var(--del-sign)', textDecorationThickness: 1,
      }}>{op.t || ' '}</span>
    </div>
  )
}

const HUNK_BOX: CSSProperties = {
  border: '1px solid var(--border-3)', borderRadius: 10, overflow: 'hidden', background: 'var(--bg-card)',
}
const HUNK_HEAD: CSSProperties = {
  display: 'flex', alignItems: 'center', gap: 10, padding: '8px 12px', flexWrap: 'wrap',
  background: 'var(--bg-rail)', borderBottom: '1px solid var(--border-2)', fontSize: 12.5,
}

function HunkView({ hunk, on, setOn, offLabel }: {
  hunk: Hunk; on: boolean; setOn: (v: boolean) => void; offLabel: string
}) {
  return (
    <div style={HUNK_BOX}>
      <div style={HUNK_HEAD}>
        <span className="mono" style={{ fontSize: 11.5, color: 'var(--text-4)' }}>@@</span>
        <b style={{ minWidth: 0, overflowWrap: 'anywhere' }}>
          {hunk.label}{hunk.title && <span style={{ color: 'var(--text-4)', fontWeight: 500 }}> · {hunk.title}</span>}
        </b>
        <span style={{ fontSize: 12 }}>
          <b style={{ color: 'var(--add-sign)' }}>+{hunk.adds}</b>{' '}
          <b style={{ color: 'var(--del-sign)' }}>−{hunk.dels}</b>
        </span>
        {hunk.reverts != null && (
          <span style={{
            display: 'inline-flex', alignItems: 'center', gap: 5, fontSize: 12,
            color: 'var(--amber-text)', fontWeight: 600,
          }}><WarnIcon />Reverts your v{hunk.reverts} edit</span>
        )}
        <span style={{ marginLeft: 'auto', fontSize: 12, color: 'var(--text-3)', fontWeight: 600 }}>
          {on ? 'Included' : offLabel}
        </span>
        <Switch on={on} onChange={setOn} label={`Include change to ${hunk.label}`} />
      </div>
      <div style={{ opacity: on ? 1 : 0.45 }}>
        {hunk.type === 'short' ? (
          <>
            {hunk.before ? <DiffLine op={{ k: 'del', t: hunk.before }} /> : (
              <DiffLine op={{ k: 'ctx', t: '(empty)' }} muted />)}
            <DiffLine op={{ k: 'add', t: hunk.after || '(empty)' }} />
          </>
        ) : hunk.ops.map((op, i) => <DiffLine key={i} op={op} />)}
      </div>
    </div>
  )
}

function FoldButton({ children, onClick }: { children: ReactNode; onClick: () => void }) {
  return (
    <button onClick={onClick} style={{
      display: 'flex', alignItems: 'center', gap: 8, width: '100%',
      border: '1px dashed var(--border-3)', borderRadius: 10, background: 'transparent',
      padding: '8px 12px', fontSize: 12.5, color: 'var(--text-3)', cursor: 'pointer', textAlign: 'left',
    }}>
      <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"
        strokeLinecap="round" aria-hidden="true" style={{ flex: 'none' }}>
        <path d="M7 9l5-5 5 5M7 15l5 5 5-5" />
      </svg>
      <span style={{ minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
        {children}
      </span>
    </button>
  )
}

function ContextBlock({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div style={HUNK_BOX}>
      <div style={HUNK_HEAD}><b>{label}</b><span style={{ color: 'var(--text-4)' }}>unchanged</span></div>
      {children}
    </div>
  )
}

/* ---- main component ---- */
interface Props {
  draft: Draft                       // has draft.proposed != null
  onApplied: (d: Draft) => void      // after applyProposed succeeds
  onDiscarded: (d: Draft) => void    // after discardProposed succeeds
  onConflict?: (d: Draft) => void    // applyProposed returned 409 (conflictDraft(e))
}

export default function RevisionReview({ draft, onApplied, onDiscarded, onConflict }: Props) {
  const proposed = draft.proposed
  const isAnswers = draft.kind === 'answers'
  const [tab, setTab] = useState<'conversation' | 'changes'>('changes')
  const [unfold, setUnfold] = useState(false)
  const [busy, setBusy] = useState<'apply' | 'discard' | null>(null)
  const [error, setError] = useState<string | null>(null)

  const textRows = useMemo(() => (proposed && !isAnswers ? buildTextRows(draft) : []), [draft, proposed, isAnswers])
  const answerDiff = useMemo(() => (proposed && isAnswers ? buildAnswerDiff(draft) : null), [draft, proposed, isAnswers])
  const hunks = useMemo(() => (isAnswers
    ? answerDiff?.hunks ?? []
    : textRows.flatMap((r) => (r.type === 'hunk' ? [r.hunk] : []))), [isAnswers, answerDiff, textRows])

  // Include switches: on by default, except changes that would undo a user
  // edit. Reset whenever a different revision (or base) is under review.
  const defaults = useMemo(
    () => Object.fromEntries(hunks.map((h) => [h.id, h.reverts == null])) as Record<string, boolean>, [hunks])
  const sig = `${draft.id}|${draft.current_version}|${proposed?.created_at ?? ''}`
  const [sel, setSel] = useState<{ sig: string; on: Record<string, boolean> }>({ sig, on: defaults })
  const on = sel.sig === sig ? sel.on : defaults
  const setAll = (next: Record<string, boolean>) => setSel({ sig, on: next })
  const setOne = (id: string, v: boolean) => setAll({ ...on, [id]: v })

  if (!proposed) {
    return <div style={{ padding: 24, fontSize: 13, color: 'var(--text-4)' }}>There is no pending agent revision.</div>
  }

  const included = hunks.filter((h) => on[h.id])
  const adds = hunks.reduce((s, h) => s + h.adds, 0)
  const dels = hunks.reduce((s, h) => s + h.dels, 0)
  const reverting = hunks.filter((h) => h.reverts != null)
  const userEdits = userEditsSince(draft, proposed.based_on)
  const unit = isAnswers ? 'answers' : 'paragraphs'
  // 'user' = the user's own unsaved edits, parked by a save conflict, merged
  // onto a version someone else (usually the agent) saved meanwhile.
  const mine = proposed.author === 'user'
  const currentAuthor = draft.versions.find((v) => v.v === draft.current_version)?.author
  const currentName = mine && currentAuthor === 'agent'
    ? `the agent’s v${draft.current_version}` : `v${draft.current_version}`
  const offLabel = mine ? `Excluded · keeps ${currentName}` : 'Excluded · keeps yours'

  const apply = async () => {
    setBusy('apply'); setError(null)
    try {
      const tokens = [...new Set(included.map((h) => h.token))]
      const d = await applyProposed(draft.id, isAnswers ? { include_keys: tokens } : { include: tokens },
        draft.current_version)
      onApplied(d)
    } catch (e) {
      const theirs = conflictDraft(e)
      if (theirs && onConflict) onConflict(theirs)
      else setError(theirs ? 'The draft changed while you were reviewing. Reopen it to see the latest version.'
        : e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(null)
    }
  }

  const discard = async () => {
    setBusy('discard'); setError(null)
    try {
      onDiscarded(await discardProposed(draft.id))
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(null)
    }
  }

  const vTag = (text: string) => (
    <span className="mono" style={{ fontSize: 12, background: 'var(--chip)', padding: '1px 6px', borderRadius: 5 }}>
      {text}
    </span>
  )

  /* ---- Changes tab bodies ---- */
  const renderTextChanges = () => {
    const out: ReactNode[] = []
    let run: Extract<TextRow, { type: 'same' }>[] = []
    const flush = (key: string) => {
      if (!run.length) return
      if (unfold) {
        for (const r of run) {
          out.push(
            <ContextBlock key={r.label} label={r.label}>
              {r.ops.map((op, i) => <DiffLine key={i} op={op} muted />)}
            </ContextBlock>)
        }
      } else {
        const first = run[0]
        out.push(
          <FoldButton key={`fold-${key}`} onClick={() => setUnfold(true)}>
            {run.length === 1 ? `${first.label} unchanged · ${first.preview}`
              : `${run.length} unchanged paragraphs · ${run[0].label}–${run[run.length - 1].label}`}
          </FoldButton>)
      }
      run = []
    }
    textRows.forEach((r, i) => {
      if (r.type === 'same') { run.push(r); return }
      flush(String(i))
      out.push(<HunkView key={r.hunk.id} hunk={r.hunk} on={!!on[r.hunk.id]} setOn={(v) => setOne(r.hunk.id, v)}
        offLabel={offLabel} />)
    })
    flush('end')
    return out
  }

  const renderAnswerChanges = () => {
    if (!answerDiff) return null
    const same = answerDiff.sameEssays.length + answerDiff.sameShort.length
    return (
      <>
        {answerDiff.hunks.map((h) => (
          <HunkView key={h.id} hunk={h} on={!!on[h.id]} setOn={(v) => setOne(h.id, v)} offLabel={offLabel} />
        ))}
        {same > 0 && !unfold && (
          <FoldButton onClick={() => setUnfold(true)}>{plural(same, 'unchanged answer')}</FoldButton>
        )}
        {unfold && answerDiff.sameEssays.map((e) => (
          <ContextBlock key={`e-${e.key}`} label={e.label || e.key}>
            {e.text ? sentences(e.text).map((t, i) => <DiffLine key={i} op={{ k: 'ctx', t }} muted />)
              : <DiffLine op={{ k: 'ctx', t: '(not started)' }} muted />}
          </ContextBlock>
        ))}
        {unfold && answerDiff.sameShort.length > 0 && (
          <ContextBlock label="Short fields">
            {answerDiff.sameShort.map((s) => (
              <DiffLine key={s.key} op={{ k: 'ctx', t: `${s.label || s.key}: ${s.value || '(empty)'}` }} muted />
            ))}
          </ContextBlock>
        )}
      </>
    )
  }

  /* ---- Conversation tab ---- */
  const versionsNewestFirst = [...draft.versions].sort((a, b) => b.v - a.v)
  const conversation = (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      <div style={{ display: 'flex', gap: 12 }}>
        <div style={{
          width: 30, height: 30, borderRadius: '50%', flex: 'none', display: 'flex',
          alignItems: 'center', justifyContent: 'center', fontSize: 11, fontWeight: 700,
          ...(mine ? { background: 'var(--clay)', color: 'var(--on-clay)' }
            : { background: 'var(--chip)', border: '1px solid var(--border-3)', color: 'var(--clay-text)' }),
        }}>{mine ? 'You' : <SparkleIcon />}</div>
        <div style={{ flex: 1, minWidth: 0, border: '1px solid var(--border-2)', borderRadius: 10, overflow: 'hidden' }}>
          <div style={{
            padding: '7px 12px', background: 'var(--bg-rail)', fontSize: 12, color: 'var(--text-3)',
            borderBottom: '1px solid var(--border-2)',
          }}>
            {mine
              ? <><b style={{ color: 'var(--ink)' }}>You</b>: your unsaved edits from v{proposed.based_on}</>
              : <><b style={{ color: 'var(--ink)' }}>Agent</b> proposed a revision based on v{proposed.based_on}</>}
            {fmtTime(proposed.created_at) && ` · ${fmtTime(proposed.created_at)}`}
          </div>
          <div style={{
            padding: '10px 12px', fontSize: 13.5, lineHeight: 1.55, background: 'var(--bg-card)',
            whiteSpace: 'pre-wrap', color: proposed.note ? 'var(--ink)' : 'var(--text-4)',
          }}>
            {proposed.note || (mine
              ? `${currentName[0].toUpperCase()}${currentName.slice(1)} was saved while you were editing. `
                + 'Pick which of your paragraphs to carry over; the rest stay as saved.'
              : 'The agent left no note with this revision.')}
          </div>
        </div>
      </div>

      {userEdits.length > 0 && (
        <div style={{
          display: 'flex', gap: 10, alignItems: 'flex-start', padding: '10px 12px', borderRadius: 10,
          background: 'var(--amber-soft)', border: '1px solid var(--amber-border)', fontSize: 13,
          lineHeight: 1.5, color: 'var(--text-2)',
        }}>
          <WarnIcon />
          <div>
            The agent worked from v{proposed.based_on}, before your edit
            {userEdits.length > 1 ? 's' : ''} in {userEdits.map((v) => `v${v.v}`).reverse().join(', ')}.
            {reverting.length > 0
              ? ` ${reverting.map((h) => h.label).join(', ')} would undo your wording, so ${
                reverting.length === 1 ? 'that change starts' : 'those changes start'} switched off.`
              : ' None of its changes touch what you edited.'}
          </div>
        </div>
      )}

      <div style={{ border: '1px solid var(--border-2)', borderRadius: 10, overflow: 'hidden', background: 'var(--bg-card)' }}>
        <div style={{
          padding: '8px 12px', background: 'var(--bg-rail)', borderBottom: '1px solid var(--border-2)',
          fontSize: 12, fontWeight: 600, color: 'var(--text-3)',
        }}>Versions</div>
        <VersionRow v={mine ? 'unsaved' : 'proposed'} author={mine ? 'You' : 'Agent'} note={proposed.note}
          when={proposed.created_at} tags={[{ text: 'pending', tone: 'amber' }]} />
        {versionsNewestFirst.map((v) => {
          const tags: { text: string; tone: 'amber' | 'sage' | 'muted' }[] = []
          if (v.v === draft.current_version) tags.push({ text: 'current', tone: 'sage' })
          if (v.v === proposed.based_on) tags.push({ text: mine ? 'your base' : 'agent’s base', tone: 'muted' })
          return (
            <VersionRow key={v.v} v={`v${v.v}`} author={v.author === 'user' ? 'You' : 'Agent'}
              note={v.note} when={v.created_at} tags={tags} />
          )
        })}
      </div>
    </div>
  )

  return (
    <div style={{ display: 'flex', flexDirection: 'column', height: '100%', minHeight: 0, flex: 1, minWidth: 0, background: 'var(--bg-app)' }}>
      {/* header: summary + tabs */}
      <div style={{ padding: '14px 24px 12px', borderBottom: '1px solid var(--border-1)', background: 'var(--bg-card)' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap', fontSize: 13, color: 'var(--text-3)' }}>
          <span className="pill pill-ok">Open</span>
          <span>
            {mine ? (
              <><b style={{ color: 'var(--ink)' }}>Your edits</b> (from v{proposed.based_on}) onto{' '}
                {vTag(`v${draft.current_version}${currentAuthor === 'agent' ? ' · agent' : ''}`)}</>
            ) : (
              <><b style={{ color: 'var(--ink)' }}>Agent</b> wants to change {vTag(`v${draft.current_version}`)} →{' '}
                {vTag('proposed')} · based on v{proposed.based_on}</>
            )}
          </span>
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginTop: 12 }}>
          <div role="tablist" aria-label="Revision" style={{
            display: 'inline-flex', background: 'var(--chip)', border: '1px solid var(--border-2)',
            borderRadius: 9, padding: 2,
          }}>
            <button role="tab" aria-selected={tab === 'conversation'}
              className={tab === 'conversation' ? 'seg on' : 'seg'} onClick={() => setTab('conversation')}>
              Conversation
            </button>
            <button role="tab" aria-selected={tab === 'changes'}
              className={tab === 'changes' ? 'seg on' : 'seg'} onClick={() => setTab('changes')}>
              Changes <span style={{ fontSize: 11, opacity: 0.8 }}>{hunks.length}</span>
            </button>
          </div>
          <span style={{ marginLeft: 'auto', fontSize: 12, color: 'var(--text-4)' }}>
            <b style={{ color: 'var(--add-sign)' }}>+{adds}</b> <b style={{ color: 'var(--del-sign)' }}>−{dels}</b>{' '}
            {isAnswers ? 'lines' : 'sentences'}
          </span>
        </div>
      </div>

      {/* scrolling body */}
      <div style={{ flex: 1, minHeight: 0, overflowY: 'auto', padding: '16px 24px 20px' }}>
        <div style={{ maxWidth: 900, margin: '0 auto', display: 'flex', flexDirection: 'column', gap: 10 }}>
          {tab === 'conversation' ? conversation : (
            <>
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                <span style={{ fontSize: 13, color: 'var(--text-2)' }}>
                  <b style={{ color: 'var(--ink)' }}>{included.length} of {hunks.length}</b> changes included
                </span>
                <button className="btn-soft" style={{ marginLeft: 'auto', padding: '6px 11px', fontSize: 12 }}
                  onClick={() => setAll(Object.fromEntries(hunks.map((h) => [h.id, true])))}>Include all</button>
                <button className="btn-soft" style={{ padding: '6px 11px', fontSize: 12 }}
                  onClick={() => setAll(Object.fromEntries(hunks.map((h) => [h.id, false])))}>Exclude all</button>
                <button className="btn-soft" style={{ padding: '6px 11px', fontSize: 12 }}
                  onClick={() => setUnfold(!unfold)}>{unfold ? 'Collapse unchanged' : 'Expand unchanged'}</button>
              </div>
              {hunks.length === 0 && (
                <div style={{ fontSize: 13, color: 'var(--text-4)', padding: '8px 2px' }}>
                  {mine ? 'Your edits' : 'The proposed revision'} match the current version: there is nothing to apply.
                </div>
              )}
              {isAnswers ? renderAnswerChanges() : renderTextChanges()}
            </>
          )}
        </div>
      </div>

      {/* apply box, pinned under the scroll area */}
      <div style={{ borderTop: '1px solid var(--border-1)', background: 'var(--bg-card)', padding: '12px 24px' }}>
        <div style={{ maxWidth: 900, margin: '0 auto', display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
          <div style={{ flex: 1, minWidth: 220 }}>
            <div style={{ fontSize: 14, fontWeight: 600 }}>
              {included.length ? `Apply ${included.length} of ${hunks.length} changes` : 'No changes included'}
            </div>
            <div style={{ fontSize: 12.5, color: 'var(--text-3)', marginTop: 2 }}>
              {!isAnswers && included.length > 0 && `Result: ${mergedWords(draft, new Set(included.map((h) => h.token)))} words · `}
              Applying writes a new version; v{draft.current_version} stays in history.
              {hunks.length - included.length > 0
                && ` Excluded ${unit} keep ${mine ? `the wording in ${currentName}` : 'your current wording'}.`}
            </div>
            {error && <div role="alert" style={{ fontSize: 12.5, color: 'var(--clay-text)', marginTop: 4 }}>{error}</div>}
          </div>
          <button className="btn-soft" onClick={discard} disabled={busy !== null}>
            {busy === 'discard' ? 'Discarding…' : mine ? 'Discard my edits' : 'Discard revision'}
          </button>
          <button className="btn-primary" onClick={apply} disabled={busy !== null || included.length === 0}>
            {busy === 'apply' ? 'Applying…' : included.length === 1 ? 'Apply 1 change' : `Apply ${included.length} changes`}
          </button>
        </div>
      </div>
    </div>
  )
}

function VersionRow({ v, author, note, when, tags }: {
  v: string; author: string; note: string; when: string
  tags: { text: string; tone: 'amber' | 'sage' | 'muted' }[]
}) {
  const tone = {
    amber: { color: 'var(--amber-text)', background: 'var(--amber-soft)' },
    sage: { color: 'var(--sage-text)', background: 'var(--sage-soft)' },
    muted: { color: 'var(--text-4)', background: 'var(--chip)' },
  }
  return (
    <div style={{
      display: 'flex', alignItems: 'baseline', gap: 10, padding: '8px 12px',
      borderBottom: '1px solid var(--divider)', fontSize: 13,
    }}>
      <span className="mono" style={{ fontSize: 12, width: 64, flex: 'none', color: 'var(--text-2)' }}>{v}</span>
      <span style={{ width: 46, flex: 'none', fontWeight: 600 }}>{author}</span>
      <span style={{ flex: 1, minWidth: 0, color: note ? 'var(--text-2)' : 'var(--text-5)', overflowWrap: 'anywhere' }}>
        {note || 'no note'}
      </span>
      {tags.map((t) => (
        <span key={t.text} className="tag" style={{ ...tone[t.tone], textTransform: 'uppercase', flex: 'none' }}>{t.text}</span>
      ))}
      <span style={{ fontSize: 12, color: 'var(--text-4)', flex: 'none' }}>{fmtTime(when)}</span>
    </div>
  )
}

/* ---- save conflict ("changed underneath you") ---- */
function changedSince(theirs: Draft, base: number): string | null {
  const then = contentAt(theirs, base)
  const now = contentAt(theirs, theirs.current_version)
  if (!then || !now) return null
  if (theirs.kind === 'answers') {
    const was = new Map([...(then.essays ?? []).map((e) => [`e:${e.key}`, e.text] as const),
      ...(then.short ?? []).map((s) => [`s:${s.key}`, s.value] as const)])
    const items = [...(now.essays ?? []).map((e) => [`e:${e.key}`, e.text] as const),
      ...(now.short ?? []).map((s) => [`s:${s.key}`, s.value] as const)]
    const n = items.filter(([k, v]) => was.get(k) !== v).length
    return n ? `It changed ${plural(n, 'answer')}.` : null
  }
  const a = splitBlocks(textOf(theirs.kind, then))
  const b = splitBlocks(textOf(theirs.kind, now))
  const paras: string[] = []
  for (let i = 0; i < Math.max(a.length, b.length); i++) if (a[i] !== b[i]) paras.push(`¶${i + 1}`)
  if (!paras.length) return null
  const list = paras.length === 1 ? paras[0]
    : `${paras.slice(0, -1).join(', ')} and ${paras[paras.length - 1]}`
  return `It changed ${list}.`
}

export function ConflictBanner(props: {
  theirs: Draft; mineVersionBase: number
  onCompare: () => void; onKeepMine: () => void; onDiscardMine: () => void
}): JSX.Element {
  const { theirs, mineVersionBase, onCompare, onKeepMine, onDiscardMine } = props
  const latest = theirs.versions.find((v) => v.v === theirs.current_version)
  const who = latest?.author === 'user'
    ? `v${theirs.current_version} was saved elsewhere`
    : `The agent saved v${theirs.current_version}`
  const summary = changedSince(theirs, mineVersionBase)
  const small: CSSProperties = { padding: '7px 12px', fontSize: 12.5 }
  return (
    <div role="alert" style={{
      background: 'var(--accent-soft)', border: '1px solid var(--clay)', borderRadius: 11,
      padding: '12px 14px', display: 'flex', flexDirection: 'column', gap: 10,
    }}>
      <div style={{ display: 'flex', gap: 10, alignItems: 'flex-start' }}>
        <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="var(--clay-text)" strokeWidth="2"
          strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" style={{ flex: 'none', marginTop: 1 }}>
          <path d="M21 12a9 9 0 1 1-3-6.7L21 8" /><path d="M21 3v5h-5" />
        </svg>
        <div style={{ fontSize: 13, lineHeight: 1.5, color: 'var(--text-2)' }}>
          <b style={{ color: 'var(--ink)' }}>{who} while you were editing.</b>{' '}
          You started from v{mineVersionBase}.{summary && ` ${summary}`} Nothing is lost: pick how to combine them.
        </div>
      </div>
      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', paddingLeft: 27 }}>
        <button className="btn-primary" style={small} onClick={onCompare}>Compare and merge</button>
        <button className="btn-soft" style={small} onClick={onKeepMine}>
          Keep mine as v{theirs.current_version + 1}
        </button>
        <button className="btn-soft" style={small} onClick={onDiscardMine}>Discard mine</button>
      </div>
    </div>
  )
}
