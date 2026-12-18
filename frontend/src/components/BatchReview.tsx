import { useEffect, useMemo, useState } from 'react'
import { approvalBlock, approveDraft, approvedMessage, fetchDraft, monogram, wordCount } from '../api'
import type { Draft, DraftSummary } from '../types'
import { KIND_TAG, StatusPill, statsLine } from './DraftCard'

/* One review across a whole /apply-batch run, stepping through one job at a
   time with every answer for that job on one page. Nothing is submitted
   without a per-job consent tick; the consent goes to the agent as
   "[batch consent] submit: <slug>, ...; fill only: <slug>, ..." (the format
   the apply-batch skill waits for). Jobs whose drafts are not all approved
   are left out of both lists, so the skill parks them. */

interface Job {
  slug: string
  company: string
  job_title: string
  url: string
  drafts: DraftSummary[]
}

interface Props {
  drafts: DraftSummary[]           // this session's drafts (superseded ones are ignored)
  agentAware: (id: string) => boolean
  openDraft: (id: string) => void
  sendToAgent: (text: string) => void
  onChanged: () => void
  onClose: () => void
}

const ready = (j: Job) => j.drafts.length > 0 && j.drafts.every((d) => d.status === 'approved')

export default function BatchReview({ drafts, agentAware, openDraft, sendToAgent, onChanged, onClose }: Props) {
  const jobs: Job[] = useMemo(() => {
    const m = new Map<string, Job>()
    for (const d of drafts) {
      if (!d.job || d.status === 'superseded') continue
      const j = m.get(d.job.slug) ?? { slug: d.job.slug, company: d.job.company, job_title: d.job.job_title, url: d.job.url, drafts: [] }
      j.drafts.push(d)
      m.set(d.job.slug, j)
    }
    return [...m.values()]
  }, [drafts])
  const [sel, setSel] = useState(0)
  const [consent, setConsent] = useState<Record<string, boolean>>({})
  const [sent, setSent] = useState(false)
  const cur = jobs[Math.min(sel, jobs.length - 1)]

  useEffect(() => {
    // A draft opened from the batch sits on top: Escape closes only that one.
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && document.querySelectorAll('[role="dialog"]').length <= 1) onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  const consented = jobs.filter((j) => ready(j) && consent[j.slug])
  const fillOnly = jobs.filter((j) => ready(j) && !consent[j.slug])
  const notReady = jobs.filter((j) => !ready(j))
  const sendConsent = () => {
    const list = (js: Job[]) => (js.length ? js.map((j) => j.slug).join(', ') : 'none')
    sendToAgent(`[batch consent] submit: ${list(consented)}; fill only: ${list(fillOnly)}`)
    setSent(true)
  }

  return (
    <div onMouseDown={(e) => { if (e.target === e.currentTarget) onClose() }} style={{
      position: 'fixed', inset: 0, background: 'var(--scrim)', zIndex: 65,
      display: 'flex', alignItems: 'center', justifyContent: 'center', animation: 'fadeUp .18s ease',
    }}>
      <div role="dialog" aria-modal="true" style={{
        width: 'min(1240px, calc(100vw - 56px))', height: 'calc(100vh - 56px)', background: 'var(--bg-app)',
        borderRadius: 18, overflow: 'hidden', display: 'flex', flexDirection: 'column',
        boxShadow: '0 24px 70px rgba(0,0,0,0.35)', border: '1px solid var(--border-2)',
      }}>
        <div style={{
          display: 'flex', alignItems: 'center', gap: 12, padding: '14px 18px',
          borderBottom: '1px solid var(--border-1)', background: 'var(--bg-rail)',
        }}>
          <div style={{ flex: 1 }}>
            <div className="serif" style={{ fontSize: 19, fontWeight: 600 }}>Review batch</div>
            <div style={{ fontSize: 12.5, color: 'var(--text-3)' }}>
              {jobs.length} job{jobs.length === 1 ? '' : 's'} prepared. Nothing is submitted until you consent for each job.
            </div>
          </div>
          <button className="iconbtn" aria-label="Close" onClick={onClose}>×</button>
        </div>

        <div style={{ flex: 1, minHeight: 0, display: 'flex' }}>
          <aside style={{ width: 290, flex: 'none', borderRight: '1px solid var(--border-1)', background: 'var(--bg-rail)', overflowY: 'auto', padding: 10 }}>
            <div style={{ fontSize: 11, fontWeight: 700, letterSpacing: '0.05em', color: 'var(--text-4)', padding: '6px 8px' }}>
              JOBS · STEP THROUGH ONE AT A TIME
            </div>
            {jobs.map((j, i) => {
              const approved = j.drafts.filter((d) => d.status === 'approved').length
              const state = ready(j) ? (consent[j.slug] ? 'Will submit' : 'Fill only') : 'Review'
              return (
                <button key={j.slug} onClick={() => setSel(i)} style={{
                  display: 'flex', gap: 10, alignItems: 'center', width: '100%', textAlign: 'left',
                  padding: '10px 9px', borderRadius: 10, border: 'none', cursor: 'pointer', marginBottom: 2,
                  background: i === sel ? 'var(--bg-card)' : 'transparent', color: 'var(--ink)',
                }}>
                  <div className="mono-tile" style={{ width: 30, height: 30, fontSize: 13 }}>{monogram(j.company)}</div>
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div style={{ fontSize: 13, fontWeight: 600 }}>{j.company}</div>
                    <div style={{ fontSize: 11.5, color: 'var(--text-4)', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{j.job_title}</div>
                    <div style={{ fontSize: 11, color: 'var(--text-4)' }}>{approved} of {j.drafts.length} approved</div>
                  </div>
                  <span className={`pill ${state === 'Will submit' ? 'pill-ok' : state === 'Review' ? 'pill-draft' : 'pill-old'}`}>{state}</span>
                </button>
              )
            })}
          </aside>

          <div style={{ flex: 1, minWidth: 0, overflowY: 'auto', padding: '20px 26px 30px' }}>
            {!cur ? (
              <div style={{ fontSize: 13.5, color: 'var(--text-3)' }}>No job drafts in this batch yet.</div>
            ) : (
              <JobPage key={cur.slug} job={cur} n={sel + 1} total={jobs.length}
                agentAware={agentAware} openDraft={openDraft} sendToAgent={sendToAgent} onChanged={onChanged}
                consent={!!consent[cur.slug]} setConsent={(v) => setConsent((c) => ({ ...c, [cur.slug]: v }))} />
            )}
          </div>
        </div>

        <div style={{
          display: 'flex', alignItems: 'center', gap: 12, padding: '12px 18px',
          borderTop: '1px solid var(--border-1)', background: 'var(--bg-rail)',
        }}>
          <span style={{ flex: 1, fontSize: 12.5, color: 'var(--text-3)' }}>
            {sent ? 'Sent. The agent fills every approved job and submits only the ones you consented to.'
              : `${consented.length} of ${jobs.length} jobs consented · ${fillOnly.length} fill only · ${notReady.length} not approved (the agent parks them)`}
          </span>
          {sel < jobs.length - 1 && <button className="btn-soft" onClick={() => setSel(sel + 1)}>Next job</button>}
          <button className="btn-primary" disabled={sent || !jobs.some(ready)} onClick={sendConsent}>
            {consented.length ? `Submit ${consented.length}, fill ${fillOnly.length}` : 'Fill approved jobs, submit none'}
          </button>
        </div>
      </div>
    </div>
  )
}

function JobPage({ job, n, total, agentAware, openDraft, sendToAgent, onChanged, consent, setConsent }: {
  job: Job; n: number; total: number
  agentAware: (id: string) => boolean; openDraft: (id: string) => void
  sendToAgent: (text: string) => void; onChanged: () => void
  consent: boolean; setConsent: (v: boolean) => void
}) {
  const answers = job.drafts.find((d) => d.kind === 'answers')
  const others = job.drafts.filter((d) => d.kind !== 'answers')
  const [full, setFull] = useState<Draft | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  useEffect(() => {
    if (!answers) return
    fetchDraft(answers.id).then(setFull).catch((e) => setError(String((e as Error).message)))
  }, [answers?.id, answers?.current_version, answers?.status])  // eslint-disable-line react-hooks/exhaustive-deps

  const approveAll = async () => {
    setBusy(true)
    setError('')
    for (const d of job.drafts) {
      if (d.status === 'approved') continue
      try {
        const res = await approveDraft(d.id, [], d.current_version)
        if (agentAware(d.id)) sendToAgent(approvedMessage(d.id, res.draft.current_version))
      } catch (e) {
        const b = approvalBlock(e)
        setError(b ? `${KIND_TAG[d.kind].toLowerCase()}: ${b.message}. Open it to fix.` : String((e as Error).message))
        break
      }
    }
    setBusy(false)
    onChanged()
  }

  const content = full?.versions.find((v) => v.v === full.current_version)?.content
  return (
    <div style={{ maxWidth: 820, margin: '0 auto', display: 'flex', flexDirection: 'column', gap: 14 }}>
      <div style={{ display: 'flex', alignItems: 'flex-end', gap: 12 }}>
        <div style={{ flex: 1 }}>
          <div style={{ fontSize: 12, color: 'var(--text-4)' }}>Job {n} of {total}</div>
          <div className="serif" style={{ fontSize: 21, fontWeight: 600 }}>{job.company}</div>
          <div style={{ fontSize: 13, color: 'var(--text-3)' }}>{job.job_title}</div>
        </div>
        {job.url && <a href={job.url} target="_blank" rel="noreferrer" style={{ fontSize: 12.5, fontWeight: 600 }}>Open posting ↗</a>}
      </div>
      <div style={{ fontSize: 12.5, color: 'var(--text-3)' }}>
        Short fields like name, links and work authorization were filled from your profile. Only what needs you is here.
      </div>

      {others.map((d) => (
        <div key={d.id} className="card" style={{ padding: '12px 16px', display: 'flex', alignItems: 'center', gap: 12 }}>
          <span className="tag" style={{ background: 'var(--chip)', color: 'var(--text-3)' }}>{KIND_TAG[d.kind]}</span>
          <span style={{ flex: 1, fontSize: 13, color: 'var(--text-2)' }}>{statsLine(d)}</span>
          <StatusPill status={d.status} autonomous={d.approval?.actor === 'autonomous'} hasProposed={d.has_proposed} />
          <button className="linkbtn" onClick={() => openDraft(d.id)}>Open</button>
        </div>
      ))}

      {answers && (
        <div className="card" style={{ padding: '14px 16px' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 10 }}>
            <div className="serif" style={{ fontSize: 16, fontWeight: 600, flex: 1 }}>
              Answers · {content?.essays?.length ?? 0} long-form, {content?.short?.length ?? 0} short
            </div>
            <StatusPill status={answers.status} hasProposed={answers.has_proposed} />
            <button className="btn-soft" style={{ padding: '6px 11px', fontSize: 12.5 }} onClick={() => openDraft(answers.id)}>
              {answers.status === 'approved' ? 'View' : 'Edit'}
            </button>
          </div>
          {(content?.essays ?? []).map((e, i) => (
            <div key={e.key} style={{ padding: '10px 0', borderTop: i ? '1px solid var(--divider)' : undefined }}>
              <div style={{ fontSize: 13, fontWeight: 600 }}>Q{i + 1}. {e.label}</div>
              <div style={{ fontSize: 13, color: e.text ? 'var(--text-2)' : 'var(--text-5)', lineHeight: 1.55, marginTop: 4, whiteSpace: 'pre-wrap' }}>
                {e.text || 'Not written yet'}
              </div>
              <div style={{ fontSize: 11.5, color: 'var(--text-4)', marginTop: 3 }}>
                {wordCount(e.text)}{e.limit_words ? ` / ${e.limit_words}` : ''} words
              </div>
            </div>
          ))}
          {(content?.short ?? []).filter((s) => s.source === 'need' || s.source === 'confirm').map((s) => (
            <div key={s.key} style={{ fontSize: 12.5, color: 'var(--clay-text)', marginTop: 6 }}>
              • {s.label}: {s.source === 'need' ? 'needs your answer' : `confirm "${s.value}"`}
            </div>
          ))}
        </div>
      )}

      {error && <div style={{ fontSize: 12.5, color: 'var(--clay-text)' }}>{error}</div>}
      <div style={{ display: 'flex', alignItems: 'center', gap: 14, flexWrap: 'wrap' }}>
        {!ready(job) && (
          <button className="btn-primary" disabled={busy} onClick={approveAll}>
            {busy ? 'Approving…' : 'Approve all for this job'}
          </button>
        )}
        <label style={{
          display: 'flex', alignItems: 'center', gap: 8, fontSize: 13.5, cursor: ready(job) ? 'pointer' : 'not-allowed',
          opacity: ready(job) ? 1 : 0.5,
        }}>
          <input type="checkbox" checked={consent} disabled={!ready(job)} onChange={(e) => setConsent(e.target.checked)}
            style={{ accentColor: 'var(--clay)', width: 16, height: 16 }} />
          Submit my application to {job.company}
          <span style={{ fontSize: 12, color: 'var(--text-4)' }}>
            {ready(job) ? '(unticked = filled and left open for you)' : '(approve its drafts first)'}
          </span>
        </label>
      </div>
    </div>
  )
}
