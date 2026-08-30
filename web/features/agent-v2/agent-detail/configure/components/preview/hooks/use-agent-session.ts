// Preview session hook (contract §3 / G-13..G-16): owns the client-side state
// for one App runtime session and its multi-turn message history.
//
// Two-tier state, because `reduceSessionState` only tracks the CURRENT run
// (`message_accepted` resets its `answer`):
//   - runState: the in-flight turn, folded by the Task 12 reducer.
//   - history:  finished turns + the optimistic user message. The active
//     assistant turn's text is derived from runState.answer until it finishes,
//     then固化 (frozen) into history so the next run cannot overwrite it.
//
// Every stream event and every test drives the same `onEvent` entry point.
// Failures (backend not wired / 409 / read error) collapse into `instanceStatus`
// plus a per-message error status — the initial return is a valid empty state,
// so the UI never white-screens.

import type { SessionState, ToolInvocation } from '../session-command-state'
import type { SessionStreamEvent } from '../session-stream-adapter'
import type { PreviewFileRef, ProjectedMessage, SessionTransport } from '../session-transport'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  createInitialSessionState,
  reduceSessionState,
  toolEventsToInvocations,
} from '../session-command-state'
import { previewSessionTransport } from '../session-transport'

export type PreviewInstanceStatus = 'initializing' | 'ready' | 'unavailable' | 'maintenance'

export type PreviewMessageStatus = 'sending' | 'streaming' | 'done' | 'error'

export type PreviewChatMessage = {
  id: string
  role: 'user' | 'assistant'
  content: string
  clientMessageId?: string
  status?: PreviewMessageStatus
  toolInvocations?: ToolInvocation[]
}

export type SendMessageInput = {
  text: string
  files: PreviewFileRef[]
}

export type UseAgentSessionArgs = {
  agentId: string
  sessionId: string | null
  transport?: SessionTransport
  onSessionIdChange?: (sessionId: string) => void
}

export type UseAgentSessionResult = {
  messages: PreviewChatMessage[]
  instanceStatus: PreviewInstanceStatus
  isRunning: boolean
  canSend: boolean
  error: string | null
  sendMessage: (input: SendMessageInput) => Promise<void>
  stop: () => void
  refresh: () => Promise<void>
  onEvent: (event: SessionStreamEvent) => void
}

const INSTANCE_FAULT_STATUS: Record<string, PreviewInstanceStatus> = {
  app_instance_unavailable: 'unavailable',
  app_instance_maintenance: 'maintenance',
  app_instance_initializing: 'initializing',
}

// The detail probe returns the raw instance *status value* (contract §3), not an
// error code — mapped here separately from the 409 fault codes above.
const INSTANCE_STATUS_VALUE: Record<string, PreviewInstanceStatus> = {
  initializing: 'initializing',
  ready: 'ready',
  running: 'ready',
  stopped: 'ready',
  unavailable: 'unavailable',
  maintenance: 'maintenance',
}

// Stop polling for readiness after this long so a permanently stuck instance
// does not poll forever; the user still has the manual restart control.
const INITIALIZING_POLL_INTERVAL_MS = 2000
const INITIALIZING_POLL_TIMEOUT_MS = 120000

function faultStatus(error: unknown): PreviewInstanceStatus | null {
  if (typeof error !== 'object' || error === null) return null
  const code = (error as { code?: unknown }).code
  const status = (error as { status?: unknown }).status
  if (typeof code === 'string') {
    const mapped = INSTANCE_FAULT_STATUS[code]
    if (mapped) return mapped
  }
  if (status === 409) return 'unavailable'
  return null
}

function newId(): string {
  return (
    globalThis.crypto?.randomUUID?.() ?? `id-${Date.now()}-${Math.random().toString(36).slice(2)}`
  )
}

// Map the node's stored session projection (contract §3) into the UI's message
// shape. Unknown roles fall back to assistant; the projection order is
// preserved so `<Chat>` renders each user turn directly above its answer. A
// turn's paired tool_events become toolInvocations so tool cards survive a
// refresh (same downstream converter as the live stream).
function projectHistory(messages: ProjectedMessage[]): PreviewChatMessage[] {
  return messages.map((m) => {
    const toolInvocations = toolEventsToInvocations(m.tool_events)
    return {
      id: typeof m.id === 'string' ? m.id : newId(),
      role: m.role === 'user' ? 'user' : 'assistant',
      content: typeof m.content === 'string' ? m.content : '',
      status: 'done',
      ...(toolInvocations.length > 0 ? { toolInvocations } : {}),
    }
  })
}

export function useAgentSession({
  agentId,
  sessionId,
  transport = previewSessionTransport,
  onSessionIdChange,
}: UseAgentSessionArgs): UseAgentSessionResult {
  const [runState, setRunState] = useState<SessionState>(createInitialSessionState)
  const [history, setHistory] = useState<PreviewChatMessage[]>([])
  const [instanceStatus, setInstanceStatus] = useState<PreviewInstanceStatus>('initializing')
  const [error, setError] = useState<string | null>(null)

  // Refs let onEvent read the latest run state without re-subscribing the
  // transport callback on every token.
  const runStateRef = useRef<SessionState>(runState)
  runStateRef.current = runState
  const sessionIdRef = useRef<string | null>(sessionId)
  sessionIdRef.current = sessionId
  // True once the user has driven local activity (sent a message) for the
  // current session, so a late history fetch never clobbers optimistic state.
  const hasLocalActivityRef = useRef(false)
  // Parent passes a fresh inline callback each render; hold it in a ref so the
  // probe effect can call it without listing it as a dependency (which would
  // otherwise re-run the effect on every parent render).
  const onSessionIdChangeRef = useRef(onSessionIdChange)
  onSessionIdChangeRef.current = onSessionIdChange

  // Freeze the finished assistant turn into history. Called once per run at its
  // terminal event; the in-flight turn itself lives only in runState (see the
  // `messages` memo), so it is never double-counted. Any tool invocations from
  // the run are frozen alongside the text so they persist after it ends.
  const commitAssistantTurn = useCallback(
    (content: string, status: PreviewMessageStatus, toolInvocations: ToolInvocation[]) => {
      setHistory((items) => [
        ...items,
        {
          id: newId(),
          role: 'assistant',
          content,
          status,
          ...(toolInvocations.length > 0 ? { toolInvocations } : {}),
        },
      ])
    },
    [],
  )

  const onEvent = useCallback(
    (event: SessionStreamEvent) => {
      const prev = runStateRef.current
      const next = reduceSessionState(prev, event)
      // Same reference ⇒ stale/duplicate sequence; skip.
      if (next === prev) return
      runStateRef.current = next
      setRunState(next)

      switch (event.event) {
        case 'message_accepted':
          setError(null)
          setInstanceStatus((s) => (s === 'initializing' ? 'ready' : s))
          break
        case 'message_end':
          // Freeze the completed answer; runState will reset on the next run.
          commitAssistantTurn(next.answer, 'done', next.toolInvocations)
          break
        case 'error':
          if (next.error === null) {
            // Neutral stop (agent_stopped): keep the partial answer, finish clean.
            commitAssistantTurn(prev.answer, 'done', prev.toolInvocations)
          } else {
            commitAssistantTurn(prev.answer, 'error', prev.toolInvocations)
            setError(next.error)
            const mapped = INSTANCE_FAULT_STATUS[event.code ?? '']
            if (mapped) setInstanceStatus(mapped)
          }
          break
        default:
          break
      }
    },
    [commitAssistantTurn],
  )

  const handleStreamError = useCallback(
    (code: string, httpStatus?: number) => {
      if (
        code === 'app_instance_unavailable' ||
        (httpStatus === 409 && code !== 'app_instance_maintenance')
      )
        setInstanceStatus('unavailable')
      else if (code === 'app_instance_maintenance') setInstanceStatus('maintenance')
      else if (code === 'unavailable') setInstanceStatus('unavailable')
      else {
        // A stream read error is not a global failure: freeze the partial turn
        // as errored and keep the session usable.
        commitAssistantTurn(
          runStateRef.current.answer,
          'error',
          runStateRef.current.toolInvocations,
        )
        const fresh = createInitialSessionState()
        runStateRef.current = fresh
        setRunState(fresh)
      }
    },
    [commitAssistantTurn],
  )

  const ensureSession = useCallback(async (): Promise<string> => {
    if (sessionIdRef.current) return sessionIdRef.current
    const { sessionId: created } = await transport.createSession(agentId)
    sessionIdRef.current = created
    onSessionIdChange?.(created)
    return created
  }, [agentId, transport, onSessionIdChange])

  const sendMessage = useCallback(
    async ({ text, files }: SendMessageInput) => {
      const clientMessageId = newId()
      // Local activity: a late history fetch must not clobber this optimistic turn.
      hasLocalActivityRef.current = true
      setHistory((items) => [
        ...items,
        { id: clientMessageId, role: 'user', content: text, clientMessageId, status: 'sending' },
      ])
      let activeSessionId: string
      try {
        activeSessionId = await ensureSession()
      } catch {
        setInstanceStatus('unavailable')
        return
      }
      transport.streamMessage({
        agentId,
        sessionId: activeSessionId,
        body: { client_message_id: clientMessageId, text, files },
        onEvent,
        onError: handleStreamError,
        onDone: () => {},
      })
    },
    [agentId, transport, ensureSession, onEvent, handleStreamError],
  )

  const stop = useCallback(() => {
    // Do NOT abort the SSE stream. The backend's interrupt emits an
    // `agent_stopped` terminal frame back over that same live stream, and
    // `onEvent` resets the run state when it arrives. Aborting here would drop
    // that frame, leaving isRunning=true forever so the composer never
    // re-enables — the stream ends on its own once the run is interrupted.
    const activeSessionId = sessionIdRef.current
    if (activeSessionId) void transport.stop(agentId, activeSessionId, '').catch(() => {})
  }, [agentId, transport])

  const refresh = useCallback(async () => {
    try {
      const { sessionId: created } = await transport.createSession(agentId)
      sessionIdRef.current = created
      onSessionIdChange?.(created)
    } catch {
      setInstanceStatus('unavailable')
    }
    setHistory([])
    setError(null)
    hasLocalActivityRef.current = false
    const fresh = createInitialSessionState()
    runStateRef.current = fresh
    setRunState(fresh)
  }, [agentId, transport, onSessionIdChange])

  // Probe the instance once per session + list sessions, and load the selected
  // session's stored history. Re-runs when sessionId changes (session switch).
  // Polls ONLY while the backend reports "initializing" (instance still being
  // provisioned), with a hard timeout so a stuck instance never polls forever.
  useEffect(() => {
    let cancelled = false
    let pollTimer: ReturnType<typeof setInterval> | null = null
    const startedAt = Date.now()
    // A new session selection starts clean; allow history hydration for it.
    hasLocalActivityRef.current = false

    // No session selected yet (first entry into Preview): pick one before probing.
    // The instance-status probe rides on a sessionId, so without this the panel
    // would never leave its initial "initializing" state. Reuse the most recent
    // stored session (history preserved) or create a fresh one; the resulting id
    // is lifted to the page-level state, which re-runs this effect with it set.
    if (!sessionId) {
      transport
        .listSessions(agentId)
        .then((items) => {
          if (cancelled) return
          const mostRecent = items[0]?.session_id
          if (typeof mostRecent === 'string' && mostRecent) {
            onSessionIdChangeRef.current?.(mostRecent)
            return
          }
          return transport.createSession(agentId).then(({ sessionId: created }) => {
            if (!cancelled) onSessionIdChangeRef.current?.(created)
          })
        })
        .catch(() => {
          if (!cancelled) setInstanceStatus('unavailable')
        })
      return () => {
        cancelled = true
      }
    }
    void transport.listSessions(agentId).catch(() => [])

    const stopPolling = () => {
      if (pollTimer !== null) {
        clearInterval(pollTimer)
        pollTimer = null
      }
    }

    const probe = () => {
      transport
        .getSession(agentId, sessionId)
        .then((res) => {
          if (cancelled) return
          const mapped = INSTANCE_STATUS_VALUE[res.instanceStatus] ?? 'unavailable'
          setInstanceStatus(mapped)
          if (mapped === 'initializing') {
            // Keep polling until ready (or timeout); do not hydrate an empty
            // history over the top of nothing repeatedly.
            if (pollTimer === null && Date.now() - startedAt < INITIALIZING_POLL_TIMEOUT_MS)
              pollTimer = setInterval(probe, INITIALIZING_POLL_INTERVAL_MS)
            else if (Date.now() - startedAt >= INITIALIZING_POLL_TIMEOUT_MS) stopPolling()
            return
          }
          stopPolling()
          // Hydrate the selected session's stored history — but never clobber
          // local optimistic state if the user has already started sending.
          if (hasLocalActivityRef.current) return
          setHistory(projectHistory(res.messages))
          const fresh = createInitialSessionState()
          runStateRef.current = fresh
          setRunState(fresh)
        })
        .catch((probeError) => {
          if (cancelled) return
          stopPolling()
          setInstanceStatus(faultStatus(probeError) ?? 'unavailable')
        })
    }

    probe()
    return () => {
      cancelled = true
      stopPolling()
    }
  }, [agentId, sessionId, transport])

  const messages = useMemo<PreviewChatMessage[]>(() => {
    // Finished turns live in history; the in-flight assistant turn is derived
    // live from runState. It appears once the run has produced anything visible
    // — answer text OR a tool call — so `message_accepted` alone still leaves
    // the user message last, but a tool that runs before any answer is shown.
    const hasVisibleOutput = runState.answer !== '' || runState.toolInvocations.length > 0
    if (!runState.isRunning || !runState.currentRunId || !hasVisibleOutput) return history
    return [
      ...history,
      {
        id: `run-${runState.currentRunId}`,
        role: 'assistant',
        content: runState.answer,
        status: 'streaming',
        ...(runState.toolInvocations.length > 0
          ? { toolInvocations: runState.toolInvocations }
          : {}),
      },
    ]
  }, [
    history,
    runState.answer,
    runState.isRunning,
    runState.currentRunId,
    runState.toolInvocations,
  ])

  // Only a ready instance accepts a message. While initializing/unavailable/
  // maintenance the composer is closed; message_accepted flips status to ready.
  const canSend = instanceStatus === 'ready' && !!sessionIdRef.current

  return {
    messages,
    instanceStatus,
    isRunning: runState.isRunning,
    canSend,
    error,
    sendMessage,
    stop,
    refresh,
    onEvent,
  }
}
