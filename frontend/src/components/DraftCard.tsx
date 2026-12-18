import type { DraftKind, DraftStatus, DraftSummary } from '../types'

/* A draft as a card in the chat (and anywhere a draft is listed). Carries
   ids and progress only; the text lives in the modal. */

export const KIND_TAG: Record<DraftKind, string> = {
  cover_letter: 'COVER LETTER',
  answers: 'ANSWERS',
  note: 'NOTE',
  resume_tailoring: 'RESUME',
}

export function draftTitle(d: Pick<DraftSummary, 'kind' | 'job'>): string {
  const co = d.job?.company
  switch (d.kind) {
    case 'cover_letter': return co ? `Cover letter for ${co}` : 'Cover letter'
    case 'answers': return co ? `Application answers for ${co}` : 'Application answers'
    case 'resume_tailoring': return co ? `Tailored resume for ${co}` : 'Tailored resume'
    default: return co ? `Note for ${co}` : 'Note'
  }
}

export function jobLine(d: Pick<DraftSummary, 'job'>): string {
  if (!d.job) return 'Not linked to a job'
  return [d.job.company, d.job.job_title].filter(Boolean).join(' · ')
}

export function StatusPill({ status, autonomous, hasProposed }: {
  status: DraftStatus; autonomous?: boolean; hasProposed?: boolean
}) {
  if (status === 'approved') {
    return <span className="pill pill-ok">{autonomous ? 'Approved by run' : 'Approved'}</span>
  }
  if (status === 'superseded') return <span className="pill pill-old">Superseded</span>
  if (status === 'blank') return <span className="pill pill-old">Blank</span>
  return <span className="pill pill-draft">{hasProposed ? 'Revision ready' : 'Draft'}</span>
}

export function statsLine(d: DraftSummary): string {
  const s = d.stats ?? {}
  const v = `v${d.current_version}`
  switch (d.kind) {
    case 'cover_letter':
    case 'note':
      return d.status === 'blank' ? 'Nothing written yet' : `${s.word_count ?? 0} words · ${v}`
    case 'answers': {
      const parts = [`${s.essays_done ?? 0} of ${s.essays_total ?? 0} essays written`]
      if (s.short_total) {
        const need = (s.short_need ?? 0) + (s.short_confirm ?? 0)
        parts.push(`${s.short_total} short fields${need ? `, ${need} need you` : ''}`)
      }
      return parts.join(' · ')
    }
    case 'resume_tailoring':
      return `${s.changes ?? 0} changes · ${v}`
  }
}

interface Props {
  summary?: DraftSummary
  event?: 'created' | 'revised'
  onOpen: () => void
}

export default function DraftCard({ summary, event, onOpen }: Props) {
  if (!summary) {
    return (
      <div className="draft-card" style={{ cursor: 'default', color: 'var(--text-4)', fontSize: 13 }}>
        Loading draft…
      </div>
    )
  }
  const muted = summary.status === 'blank' || summary.status === 'superseded'
  return (
    <button className="draft-card" onClick={onOpen} style={{
      opacity: muted ? 0.72 : 1, animation: 'fadeUp .3s ease',
    }}>
      <div style={{ flex: 1, minWidth: 0 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 4 }}>
          <span className="tag" style={{ background: 'var(--chip)', color: 'var(--text-3)' }}>
            {KIND_TAG[summary.kind]}
          </span>
          <span style={{
            fontSize: 12, color: 'var(--text-4)', whiteSpace: 'nowrap',
            overflow: 'hidden', textOverflow: 'ellipsis',
          }}>{jobLine(summary)}</span>
          {event === 'revised' && (
            <span style={{ fontSize: 11.5, color: 'var(--clay-text)', fontWeight: 600 }}>revised</span>
          )}
        </div>
        <div className="serif" style={{
          fontSize: 16, fontWeight: 600, lineHeight: 1.25,
          textDecoration: summary.status === 'superseded' ? 'line-through' : undefined,
        }}>{draftTitle(summary)}</div>
        <div style={{ fontSize: 12.5, color: 'var(--text-3)', marginTop: 3 }}>{statsLine(summary)}</div>
      </div>
      <StatusPill status={summary.status} autonomous={summary.approval?.actor === 'autonomous'}
        hasProposed={summary.has_proposed} />
    </button>
  )
}
