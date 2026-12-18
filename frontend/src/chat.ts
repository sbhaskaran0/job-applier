import { useCallback, useEffect, useRef, useState } from 'react'
import type { ChatMessage, RunCard } from './types'

/* One WebSocket = one Claude Code conversation. Tool calls stream in as
   run-card steps; assistant text arrives as agent bubbles; a create_draft /
   propose_revision tool result arrives as a draft card (ids only). */

const GREETING: ChatMessage = {
  role: 'agent',
  text: 'Ready when you are. Ask me to find roles, queue applications, or tailor a resume — I run the real /find-jobs, /apply-batch and /tailor-application skills in this repo.',
}

export interface AgentChat {
  messages: ChatMessage[]
  typing: boolean
  connected: boolean
  send: (text: string) => boolean
  interrupt: () => void
  /* Control messages ("[approved] draft …", "[changes requested] …") go out
     as soon as the agent is idle, in order. They never interleave with a
     running turn (the backend rejects a message while a turn runs). */
  sendWhenIdle: (text: string) => void
  /* Every draft id the agent produced in this session, oldest first. */
  draftIds: string[]
  /* Drafts produced since the last queued prompt went out: the queue moves
     on only once all of these are approved (see releaseQueue). */
  gateDraftIds: string[]
  /* Sequenced prompts (e.g. tailor several roles, then apply-batch). */
  queue: string[]
  enqueue: (prompts: string[]) => void
  /* Send the next queued prompt (the caller checks the approval gate). */
  releaseQueue: () => void
  clearQueue: () => void
}

export function useAgentChat(): AgentChat {
  const [messages, setMessages] = useState<ChatMessage[]>([GREETING])
  const [typing, setTyping] = useState(false)
  const [connected, setConnected] = useState(false)
  const wsRef = useRef<WebSocket | null>(null)
  const liveRunIdx = useRef<number | null>(null)
  const currentChip = useRef('agent')
  const closedByUs = useRef(false)
  const [queue, setQueue] = useState<string[]>([])
  const typingRef = useRef(false)
  const queueRef = useRef<string[]>([])
  const [draftIds, setDraftIds] = useState<string[]>([])
  const [gateDraftIds, setGateDraftIds] = useState<string[]>([])
  const outbox = useRef<string[]>([])

  useEffect(() => {
    let retry = 0
    let timer: number | undefined
    /* Close out the live run card (if any) so no spinner outlives its turn —
       runs also end via error or a dropped session, not just "done". */
    const finalizeRun = (ok: boolean, title?: string) => {
      setMessages((m) => {
        const idx = liveRunIdx.current
        if (idx == null || !m[idx]?.run) return m
        const next = [...m]
        const run = next[idx].run as RunCard
        next[idx] = {
          ...next[idx],
          run: {
            ...run,
            title: title ?? (ok ? 'Run complete' : 'Run ended with an error'),
            steps: run.steps.map((s) => ({
              ...s,
              status: s.status === 'active' ? (ok ? 'done' : 'warn') : s.status,
            })),
          },
        }
        return next
      })
      liveRunIdx.current = null
    }
    const connect = () => {
      const proto = location.protocol === 'https:' ? 'wss' : 'ws'
      const ws = new WebSocket(`${proto}://${location.host}/ws/chat`)
      wsRef.current = ws
      ws.onopen = () => { retry = 0 }
      ws.onmessage = (ev) => {
        const msg = JSON.parse(ev.data)
        if (msg.type === 'ready') setConnected(true)
        else if (msg.type === 'agent_text') {
          setMessages((m) => [...m, { role: 'agent', text: msg.text }])
        } else if (msg.type === 'draft') {
          const id = String(msg.draft_id)
          // A card per create; a revision of a draft already on screen gets a
          // small "revised" card too, so the user sees the agent answered.
          setMessages((m) => [...m, { role: 'agent', draft: { id, event: msg.event } }])
          setDraftIds((d) => (d.includes(id) ? d : [...d, id]))
          setGateDraftIds((d) => (d.includes(id) ? d : [...d, id]))
          // A new card breaks the run card: later tool steps start a new one.
          liveRunIdx.current = null
        } else if (msg.type === 'tool') {
          const label = msg.detail ? `${msg.name} — ${msg.detail}` : msg.name
          setMessages((m) => {
            const next = [...m]
            const idx = liveRunIdx.current
            if (idx != null && next[idx]?.run) {
              const run = next[idx].run as RunCard
              next[idx] = {
                ...next[idx],
                run: {
                  ...run,
                  steps: [
                    ...run.steps.map((s) => ({ ...s, status: 'done' as const })),
                    { label, status: 'active' as const },
                  ],
                },
              }
            } else {
              liveRunIdx.current = next.length
              next.push({
                role: 'agent',
                run: {
                  chip: currentChip.current,
                  title: 'Working…',
                  steps: [{ label, status: 'active' }],
                },
              })
            }
            return next
          })
        } else if (msg.type === 'done') {
          setTyping(false)
          finalizeRun(msg.ok)
        } else if (msg.type === 'error') {
          setTyping(false)
          finalizeRun(false)
          setMessages((m) => [...m, { role: 'agent', text: `⚠ ${msg.message}` }])
        } else if (msg.type === 'restarting') {
          /* The backend declared the session dead and is closing the socket;
             onclose reconnects into a fresh one. */
          setMessages((m) => [...m, { role: 'agent', text: 'Restarting the agent session…' }])
        }
      }
      ws.onclose = () => {
        setConnected(false)
        setTyping(false)
        finalizeRun(false, 'Session ended')
        wsRef.current = null
        if (!closedByUs.current) {
          timer = window.setTimeout(connect, Math.min(30000, 1000 * 2 ** retry++))
        }
      }
    }
    connect()
    return () => {
      closedByUs.current = true
      if (timer) window.clearTimeout(timer)
      wsRef.current?.close()
    }
  }, [])

  useEffect(() => { typingRef.current = typing }, [typing])

  const send = useCallback((text: string): boolean => {
    const t = text.trim()
    if (!t || !wsRef.current || wsRef.current.readyState !== WebSocket.OPEN) return false
    typingRef.current = true
    currentChip.current = /\bautonomous\b/i.test(t)
      ? 'autonomous'
      : t.startsWith('/') ? t.split(/\s+/)[0] : t.startsWith('[') ? 'review' : 'agent'
    liveRunIdx.current = null
    setMessages((m) => [...m, { role: 'user', text: t }])
    setTyping(true)
    wsRef.current.send(JSON.stringify({ type: 'user', text: t }))
    return true
  }, [])

  const interrupt = useCallback(() => {
    wsRef.current?.send(JSON.stringify({ type: 'interrupt' }))
  }, [])

  /* Approval / change-request messages: send now if idle, else after the
     current turn ends (the effect below drains one per idle moment). */
  const sendWhenIdle = useCallback((text: string) => {
    if (!typingRef.current && send(text)) return
    outbox.current = [...outbox.current, text]
  }, [send])

  useEffect(() => {
    if (typing || !connected || !outbox.current.length) return
    const [next, ...rest] = outbox.current
    if (send(next)) outbox.current = rest
  }, [typing, connected, send])

  /* Sequenced prompts. The first goes out immediately (if idle); the rest
     wait. /tailor-application pauses on its drafts, and the turn ending is
     NOT proof the user approved them, so the queue only moves on when the
     caller sees every gate draft approved (ChatPage) and calls
     releaseQueue(). */
  const setQ = useCallback((next: string[]) => {
    queueRef.current = next
    setQueue(next)
  }, [])

  const enqueue = useCallback((prompts: string[]) => {
    const list = prompts.map((p) => p.trim()).filter(Boolean)
    if (!list.length) return
    if (!typingRef.current && wsRef.current?.readyState === WebSocket.OPEN) {
      setGateDraftIds([])
      const sent = send(list[0])
      setQ([...queueRef.current, ...(sent ? list.slice(1) : list)])
    } else {
      setQ([...queueRef.current, ...list])
    }
  }, [send, setQ])

  const releaseQueue = useCallback(() => {
    const q = queueRef.current
    if (typingRef.current || outbox.current.length || !q.length) return
    setGateDraftIds([])
    if (send(q[0])) setQ(q.slice(1))   // dequeue only if the send went out
  }, [send, setQ])

  const clearQueue = useCallback(() => setQ([]), [setQ])

  return {
    messages, typing, connected, send, interrupt, sendWhenIdle,
    draftIds, gateDraftIds, queue, enqueue, releaseQueue, clearQueue,
  }
}
