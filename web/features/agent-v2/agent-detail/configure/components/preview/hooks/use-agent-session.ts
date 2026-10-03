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

import type { MessageAttachment } from '../attachments/types'
import type {
  PendingInteraction,
  RuntimeStateView,
  SessionState,
  ToolInvocation,
} from '../session-command-state'
import type { SessionStreamEvent } from '../session-stream-adapter'
import type {
  ProjectedMessage,
  ResolveInteractionBody,
  SessionTransport,
} from '../session-transport'
import type { PreviewTask } from '../task-list-state'
import { useCallback, useEffect, useRef, useState } from 'react'
import {
  createInitialSessionState,
  reduceSessionState,
  toolEventsToInvocations,
} from '../session-command-state'
import { SendMessageError } from '../session-transport'

export type PreviewInstanceStatus = 'initializing' | 'ready' | 'unavailable' | 'maintenance'

export type PreviewMessageStatus = 'sending' | 'streaming' | 'done' | 'error'

export type PreviewChatMessage = {
  id: string
  role: 'user' | 'assistant'
  content: string
  clientMessageId?: string
  status?: PreviewMessageStatus
  toolInvocations?: ToolInvocation[]
  taskList?: PreviewTask[]
  attachments?: MessageAttachment[]
  // Official session messages for this row. Thinking is read from here once
  // the finished message exists. `thinking` is only the in-progress tail.
  info?: unknown
  thinking?: string
}

export type SendMessageInput = {
  text: string
  attachments: MessageAttachment[]
  uploadIds: string[]
}

// A non-conversational SDK notice surfaced to the UI (init / task_* / rate_limit
// / conversation_reset / hook.* / mirror_error). `type` routes rendering.
export type PreviewSystemNotice = {
  id: string
  type: string
  data: Record<string, unknown>
}

export type UseAgentSessionArgs = {
  sessionId: string | null
  // The session runtime transport (Preview or Published). It binds its own
  // runtime identity (agentId / share code) internally, so this hook is
  // transport-agnostic. It MUST be referentially stable across renders (memoize
  // the factory result): the events subscription re-subscribes whenever the
  // transport reference changes.
  transport: SessionTransport
  onSessionIdChange?: (sessionId: string) => void
}

export type UseAgentSessionResult = {
  messages: PreviewChatMessage[]
  instanceStatus: PreviewInstanceStatus
  isRunning: boolean
  canSend: boolean
  error: string | null
  systemNotices: PreviewSystemNotice[]
  // Pending HITL interactions (tool approvals / questions / plan confirmations).
  // The UI renders an operable card only for the current takeover holder.
  pendingInteractions: PendingInteraction[]
  // Current session model + permission mode (+ role-resolved menus), or null
  // until the first runtime_state arrives.
  runtimeState: RuntimeStateView | null
  sendMessage: (input: SendMessageInput) => Promise<boolean>
  stop: () => void
  // Answer a pending interaction (allow/deny + optional answers/plan decision).
  respondInteraction: (requestId: string, body: ResolveInteractionBody) => Promise<void>
  setPermissionMode: (mode: string) => Promise<void>
  setModel: (model: string | null) => Promise<void>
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
function applyToolResult(
  invocations: ToolInvocation[],
  tool: Extract<SessionStreamEvent['tool'], { kind: 'tool_result' }>,
): { invocations: ToolInvocation[]; changed: boolean } {
  let changed = false
  const next = invocations.map((invocation) => {
    if (invocation.toolUseId === tool.toolUseId) {
      changed = true
      return {
        ...invocation,
        result: tool.resultContent,
        structuredResult: tool.structuredResult,
        isError: tool.isError,
        status: tool.isError ? ('error' as const) : ('done' as const),
      }
    }
    if (!invocation.children?.length) return invocation
    const children = applyToolResult(invocation.children, tool)
    if (!children.changed) return invocation
    changed = true
    return { ...invocation, children: children.invocations }
  })
  return { invocations: changed ? next : invocations, changed }
}

function mergeStreamedContent(historyText: string, liveText: string): string {
  if (liveText.length === 0) return historyText
  if (historyText.length === 0 || liveText.startsWith(historyText)) return liveText
  // The fragment is already in the hydrated text, or it is a replay of the tail.
  if (historyText.includes(liveText)) return historyText
  // Live text is everything received after refresh. When it grows, its previous
  // value is a suffix of history and a prefix of the new live text.
  const max = Math.min(historyText.length, liveText.length)
  for (let size = max; size > 0; size--) {
    if (historyText.endsWith(liveText.slice(0, size)))
      return historyText.slice(0, historyText.length - size) + liveText
  }
  return historyText + liveText
}

function mergeToolInvocations(
  historyTools: ToolInvocation[] | undefined,
  liveTools: ToolInvocation[],
): ToolInvocation[] {
  const history = historyTools ?? []
  if (liveTools.length === 0) return history
  const liveById = new Map(liveTools.map((tool) => [tool.toolUseId, tool]))
  const seen = new Set<string>()
  const merged = history.map((tool) => {
    const live = liveById.get(tool.toolUseId)
    if (!live) return tool
    seen.add(tool.toolUseId)
    const children = mergeToolInvocations(tool.children, live.children ?? [])
    return {
      ...tool,
      name: live.name || tool.name,
      args: live.args ?? tool.args,
      result: live.result !== undefined ? live.result : tool.result,
      structuredResult:
        live.structuredResult !== undefined ? live.structuredResult : tool.structuredResult,
      isError: live.isError ?? tool.isError,
      status: live.status === 'running' && tool.status !== 'running' ? tool.status : live.status,
      parentToolUseId: live.parentToolUseId ?? tool.parentToolUseId,
      childText: live.childText ?? tool.childText,
      childThinking: live.childThinking !== undefined ? live.childThinking : tool.childThinking,
      ...(children.length > 0 ? { children } : {}),
    }
  })
  for (const live of liveTools) {
    if (!seen.has(live.toolUseId)) merged.push(live)
  }
  return merged
}

function patchParentInvocation(
  invocations: ToolInvocation[],
  parentToolUseId: string,
  patch: (parent: ToolInvocation) => ToolInvocation,
): { invocations: ToolInvocation[]; changed: boolean } {
  let changed = false
  const next = invocations.map((invocation) => {
    if (invocation.toolUseId === parentToolUseId) {
      changed = true
      return patch(invocation)
    }
    if (!invocation.children?.length) return invocation
    const children = patchParentInvocation(invocation.children, parentToolUseId, patch)
    if (!children.changed) return invocation
    changed = true
    return { ...invocation, children: children.invocations }
  })
  return { invocations: changed ? next : invocations, changed }
}

function applyChildTool(
  children: ToolInvocation[],
  tool: Extract<SessionStreamEvent['tool'], { kind: 'tool_use' }>,
): ToolInvocation[] {
  const existing = children.findIndex((child) => child.toolUseId === tool.toolUseId)
  const next: ToolInvocation = {
    toolUseId: tool.toolUseId,
    name: tool.name,
    args: tool.input,
    status: 'running',
  }
  if (existing < 0) return [...children, next]
  return children.map((child, index) =>
    index === existing
      ? {
          ...child,
          name: tool.name,
          args: tool.input,
          status: child.status === 'running' ? 'running' : child.status,
        }
      : child,
  )
}

function stripTopLevelTool(items: PreviewChatMessage[], toolUseId: string) {
  for (let index = items.length - 1; index >= 0; index--) {
    const item = items[index]
    if (
      !item ||
      item.role !== 'assistant' ||
      !item.toolInvocations?.some((tool) => tool.toolUseId === toolUseId)
    )
      continue
    const toolInvocations = item.toolInvocations.filter((tool) => tool.toolUseId !== toolUseId)
    if (toolInvocations.length === 0 && item.content === '' && !item.attachments?.length) {
      items.splice(index, 1)
      continue
    }
    items[index] = {
      ...item,
      ...(toolInvocations.length > 0 ? { toolInvocations } : { toolInvocations: undefined }),
    }
  }
}

function projectHistory(messages: ProjectedMessage[]): PreviewChatMessage[] {
  return messages.map((m) => {
    const toolInvocations = toolEventsToInvocations(m.tool_events)
    const attachments: MessageAttachment[] = (m.attachments ?? []).map((attachment) => ({
      blockIndex: attachment.block_index,
      kind: attachment.kind,
      name: attachment.name,
      originalName: attachment.original_name,
      mediaType: attachment.media_type,
      size: attachment.size,
      width: attachment.width ?? null,
      height: attachment.height ?? null,
      previewable: attachment.previewable,
      downloadable: attachment.downloadable,
    }))
    return {
      id: typeof m.id === 'string' ? m.id : newId(),
      role: m.role === 'user' ? 'user' : 'assistant',
      content: typeof m.content === 'string' ? m.content : '',
      status: 'done',
      ...(toolInvocations.length > 0 ? { toolInvocations } : {}),
      ...(attachments.length > 0 ? { attachments } : {}),
      ...(m.info !== undefined ? { info: m.info } : {}),
    }
  })
}

// System-event subtypes that are runtime plumbing, not user-facing notices:
// task/background progress and the per-request `status` heartbeat (the SDK emits
// a `status: "requesting"` frame on every model call). They carry no summary to
// show, so they are dropped at the source rather than piling up in the banner.
// (init is kept — it feeds the permission label — and hook.* is filtered later
// at the banner layer.)
const NON_NOTICE_SYSTEM_TYPES = new Set([
  'task_started',
  'task_progress',
  'task_updated',
  'task_notification',
  'background_tasks_changed',
  'status',
])

export function useAgentSession({
  sessionId,
  transport,
  onSessionIdChange,
}: UseAgentSessionArgs): UseAgentSessionResult {
  const [runState, setRunState] = useState<SessionState>(createInitialSessionState)
  const [history, setHistory] = useState<PreviewChatMessage[]>([])
  const [instanceStatus, setInstanceStatus] = useState<PreviewInstanceStatus>('initializing')
  // Bumped to re-arm the detail probe after a mid-session container loss: the
  // probe stops once it sees `ready`, so an in-session heal (send/events 409
  // `app_instance_initializing`) has to explicitly restart polling. Kept separate
  // from `instanceStatus` in the effect deps so ONLY an explicit re-probe request
  // re-runs it — not every status write (which would clobber optimistic state and
  // risk a ready→re-run→ready loop).
  const [reprobeNonce, setReprobeNonce] = useState(0)
  const [error, setError] = useState<string | null>(null)
  // System notices (rate-limit / conversation-reset / mirror-error / init, etc.)
  // are not part of the conversation turns; they are surfaced separately so the
  // UI can show them as transient banners. Full passthrough: never dropped.
  const [systemNotices, setSystemNotices] = useState<PreviewSystemNotice[]>([])

  // Refs let onEvent read the latest run state without re-subscribing the
  // transport callback on every token.
  const runStateRef = useRef<SessionState>(runState)
  runStateRef.current = runState
  const sessionIdRef = useRef<string | null>(sessionId)
  sessionIdRef.current = sessionId
  // True once the user has driven local activity (sent a message) for the
  // current session, so a late history fetch never clobbers optimistic state.
  const hasLocalActivityRef = useRef(false)
  // The sessionId the probe effect last ran a fresh-session reset for, so a bare
  // re-probe (reprobeNonce bump, same session) is distinguished from a real
  // session switch and does not wipe optimistic state.
  const lastProbedSessionIdRef = useRef<string | null>(null)
  // Parent passes a fresh inline callback each render; hold it in a ref so the
  // probe effect can call it without listing it as a dependency (which would
  // otherwise re-run the effect on every parent render).
  const onSessionIdChangeRef = useRef(onSessionIdChange)
  onSessionIdChangeRef.current = onSessionIdChange
  // message_accepted is the ordering anchor between the optimistic user message
  // and Assistant fragments that may arrive only after another user turn is queued.
  const runClientMessageIdsRef = useRef(new Map<string, string>())

  const onEvent = useCallback((event: SessionStreamEvent) => {
    // System notices are not part of the run state machine — collect them
    // separately (full passthrough) and do not run them through the reducer.
    if (event.event === 'system') {
      const type = event.systemType ?? 'system'
      if (NON_NOTICE_SYSTEM_TYPES.has(type)) return
      setSystemNotices((items) => [...items, { id: newId(), type, data: event.systemData ?? {} }])
      return
    }
    const prev = runStateRef.current
    const next = reduceSessionState(prev, event)
    // Same reference ⇒ stale/duplicate sequence; skip.
    if (next === prev) return
    runStateRef.current = next
    setRunState(next)
    // Keep one ordered transcript. The first visible fragment inserts its
    // Assistant message at that point; later fragments update it in place, so
    // a user message queued mid-run remains after the Assistant output already
    // visible when it was sent. If Claude absorbs that prompt, message_end
    // drops the optimistic bubble so the live list matches the transcript.
    setHistory((items) => {
      let changed = false
      const merged = [...items]
      for (const [messageIndex, message] of next.assistantMessages.entries()) {
        if (
          message.content === '' &&
          message.toolInvocations.length === 0 &&
          message.thinking === ''
        )
          continue
        const projected: PreviewChatMessage = {
          id: message.id,
          role: 'assistant',
          content: message.content,
          status: message.status,
          thinking: message.thinking,
          ...(message.toolInvocations.length > 0
            ? { toolInvocations: message.toolInvocations }
            : {}),
        }
        const index = merged.findIndex(
          (item) => item.role === 'assistant' && item.id === message.id,
        )
        if (index < 0) {
          const previousRenderedMessage = [...next.assistantMessages.slice(0, messageIndex)]
            .reverse()
            .find(
              (candidate) =>
                candidate.runId === message.runId &&
                merged.some((item) => item.role === 'assistant' && item.id === candidate.id),
            )
          const previousMessageIndex = previousRenderedMessage
            ? merged.findIndex(
                (item) => item.role === 'assistant' && item.id === previousRenderedMessage.id,
              )
            : -1
          const clientMessageId = message.runId
            ? runClientMessageIdsRef.current.get(message.runId)
            : undefined
          const userIndex = clientMessageId
            ? merged.findIndex((item) => item.clientMessageId === clientMessageId)
            : -1
          const insertionIndex =
            previousMessageIndex >= 0
              ? previousMessageIndex + 1
              : userIndex >= 0
                ? userIndex + 1
                : merged.length
          merged.splice(insertionIndex, 0, projected)
        } else {
          const existing = merged[index]!
          const toolInvocations = mergeToolInvocations(
            existing.toolInvocations,
            message.toolInvocations,
          )
          merged[index] = {
            ...existing,
            content: mergeStreamedContent(existing.content, message.content),
            status: message.status,
            thinking: message.thinking,
            ...(toolInvocations.length > 0 ? { toolInvocations } : {}),
          }
        }
        changed = true
      }
      // A tool result has no assistant message id. After a refresh the Edit
      // card already lives on the hydrated history row, and the live reducer
      // has no matching tool_use to pair against, so write the result back by
      // tool id or that card stays running.
      if (event.event === 'agent_thought' && event.tool?.kind === 'tool_result') {
        for (const [index, item] of merged.entries()) {
          if (item.role !== 'assistant' || !item.toolInvocations?.length) continue
          const patched = applyToolResult(item.toolInvocations, event.tool)
          if (!patched.changed) continue
          merged[index] = { ...item, toolInvocations: patched.invocations }
          changed = true
        }
      }
      // Subagent output addresses the parent tool. After a refresh that parent
      // is only on the hydrated row, so write the child back there. A child
      // tool the live reducer could not nest is dropped once the parent has it.
      if (event.parentToolUseId) {
        const parentToolUseId = event.parentToolUseId
        let attached = false
        if (event.event === 'message' && event.answer) {
          const answer = event.answer
          for (const [index, item] of merged.entries()) {
            if (item.role !== 'assistant' || !item.toolInvocations?.length) continue
            const patched = patchParentInvocation(
              item.toolInvocations,
              parentToolUseId,
              (parent) => ({
                ...parent,
                childText: (parent.childText ?? '') + answer,
              }),
            )
            if (!patched.changed) continue
            merged[index] = { ...item, toolInvocations: patched.invocations }
            attached = true
          }
        } else if (event.event === 'agent_thought' && event.tool?.kind === 'tool_use') {
          const tool = event.tool
          for (const [index, item] of merged.entries()) {
            if (item.role !== 'assistant' || !item.toolInvocations?.length) continue
            const patched = patchParentInvocation(
              item.toolInvocations,
              parentToolUseId,
              (parent) => ({
                ...parent,
                children: applyChildTool(parent.children ?? [], tool),
              }),
            )
            if (!patched.changed) continue
            merged[index] = { ...item, toolInvocations: patched.invocations }
            attached = true
          }
          if (attached) stripTopLevelTool(merged, tool.toolUseId)
        }
        if (attached) changed = true
      }
      return changed ? merged : items
    })

    switch (event.event) {
      case 'message_accepted':
        if (event.runId && event.clientMessageId)
          runClientMessageIdsRef.current.set(event.runId, event.clientMessageId)
        setError(null)
        setInstanceStatus((s) => (s === 'initializing' ? 'ready' : s))
        break
      case 'message_committed':
        if (event.clientMessageId && event.userMessageUuid) {
          setHistory((items) =>
            items.map((item) =>
              item.clientMessageId === event.clientMessageId
                ? { ...item, id: event.userMessageUuid!, status: 'done' }
                : item,
            ),
          )
        }
        break
      case 'message_end': {
        // Claude removes an absorbed mid-turn prompt from the queue instead of
        // writing it as its own user message. Drop the optimistic bubble so a
        // refresh of get_session_messages shows the same turns.
        const endedRunId = event.runId
        const wasQueued = endedRunId !== null && prev.queuedRunIds.includes(endedRunId)
        const absorbed = wasQueued || event.raw?.absorbed_mid_turn === true
        if (endedRunId) {
          const clientMessageId = runClientMessageIdsRef.current.get(endedRunId)
          if (clientMessageId) {
            setHistory((items) =>
              absorbed
                ? items.filter((item) => item.clientMessageId !== clientMessageId)
                : items.map((item) =>
                    item.clientMessageId === clientMessageId && item.status !== 'done'
                      ? { ...item, status: 'done' as const }
                      : item,
                  ),
            )
          }
        }
        break
      }
      case 'error':
        if (next.error !== null) {
          setError(next.error)
          const mapped = INSTANCE_FAULT_STATUS[event.code ?? '']
          if (mapped) setInstanceStatus(mapped)
        }
        break
      default:
        break
    }
  }, [])

  const handleStreamError = useCallback((code: string, httpStatus?: number) => {
    // A mid-session container loss heals into a credentialed rebuild and answers
    // 409 `app_instance_initializing`. Treat it as "starting", NOT "unavailable":
    // this re-arms the detail probe (its effect depends on instanceStatus) so the
    // session polls back to ready once the rebuild lands — no manual Retry. Must
    // be tested BEFORE the broad `409 && !maintenance` arm below, which would
    // otherwise collapse it to `unavailable` and strand the panel.
    if (code === 'app_instance_initializing') {
      setInstanceStatus('initializing')
      // Re-arm the detail probe: it stopped polling once the session was ready,
      // so a mid-session loss needs an explicit restart to poll back to ready.
      setReprobeNonce((n) => n + 1)
    } else if (
      code === 'app_instance_unavailable' ||
      (httpStatus === 409 && code !== 'app_instance_maintenance')
    )
      setInstanceStatus('unavailable')
    else if (code === 'app_instance_maintenance') setInstanceStatus('maintenance')
    else if (code === 'unavailable') setInstanceStatus('unavailable')
    else {
      // A stream read error is not a global failure: freeze the partial turn
      // as errored and keep the session usable. But commit ONLY when a run is
      // actually in flight — after message_end the finished answer still lives
      // in runState.answer (message_end clears isRunning/currentRunId, not the
      // text), so committing unconditionally would re-emit the last, already
      // frozen turn once more. That is exactly what made every config save
      // (which rebuilds the container and drops this stream) duplicate the
      // previous reply. With no run in flight, just reset the baseline.
      const current = runStateRef.current
      const next = {
        ...current,
        currentRunId: null,
        queuedRunIds: [],
        isRunning: false,
        assistantMessages: current.assistantMessages.map((message) =>
          message.status === 'streaming' ? { ...message, status: 'error' as const } : message,
        ),
      }
      runStateRef.current = next
      setRunState(next)
      setHistory((items) =>
        items.map((item) => {
          if (item.role !== 'assistant') return item
          const message = next.assistantMessages.find((candidate) => candidate.id === item.id)
          return message ? { ...item, status: message.status } : item
        }),
      )
    }
  }, [])

  const ensureSession = useCallback(async (): Promise<string> => {
    if (sessionIdRef.current) return sessionIdRef.current
    const { sessionId: created } = await transport.createSession()
    sessionIdRef.current = created
    onSessionIdChange?.(created)
    return created
  }, [transport, onSessionIdChange])

  const sendMessage = useCallback(
    async ({ text, attachments, uploadIds }: SendMessageInput) => {
      if (!text.trim() && uploadIds.length === 0) return false
      const clientMessageId = newId()
      // Local activity: a late history fetch must not clobber this optimistic turn.
      hasLocalActivityRef.current = true
      setHistory((items) => [
        ...items,
        {
          id: clientMessageId,
          role: 'user',
          content: text,
          clientMessageId,
          status: 'sending',
          attachments,
        },
      ])
      let activeSessionId: string
      try {
        activeSessionId = await ensureSession()
      } catch {
        setInstanceStatus('unavailable')
        return false
      }
      // Inject the message (POST → ack). This works mid-turn: the backend
      // interleaves it as a new turn without interrupting a running one. The
      // run's events arrive on the session-level events channel (subscribed in
      // the effect below), not on this call.
      try {
        await transport.sendMessage({
          sessionId: activeSessionId,
          body: { client_message_id: clientMessageId, text, upload_ids: uploadIds },
        })
      } catch (error) {
        const code = error instanceof SendMessageError ? error.code : undefined
        const httpStatus = error instanceof SendMessageError ? error.httpStatus : undefined
        if (code) handleStreamError(code, httpStatus)
        else setInstanceStatus('unavailable')
        setHistory((items) =>
          items.map((item) =>
            item.clientMessageId === clientMessageId ? { ...item, status: 'error' } : item,
          ),
        )
        return false
      }
      return true
    },
    [transport, ensureSession, handleStreamError],
  )

  const stop = useCallback(() => {
    // Do NOT abort the SSE stream. The backend's interrupt emits an
    // `agent_stopped` terminal frame back over that same live stream, and
    // `onEvent` resets the run state when it arrives. Aborting here would drop
    // that frame, leaving isRunning=true forever so the composer never
    // re-enables — the stream ends on its own once the run is interrupted.
    const activeSessionId = sessionIdRef.current
    if (activeSessionId) void transport.stop(activeSessionId, '').catch(() => {})
  }, [transport])

  // Answer a pending interaction. The result comes back over the events stream
  // as interaction_resolved (which the reducer folds out of pendingInteractions),
  // so this only issues the command; it never mutates local state directly.
  const respondInteraction = useCallback(
    async (requestId: string, body: ResolveInteractionBody) => {
      const activeSessionId = sessionIdRef.current
      if (!activeSessionId) return
      await transport.respondInteraction(activeSessionId, requestId, body)
    },
    [transport],
  )

  const setPermissionMode = useCallback(
    async (mode: string) => {
      const activeSessionId = sessionIdRef.current
      if (!activeSessionId) return
      await transport.setPermissionMode(activeSessionId, mode, newId())
    },
    [transport],
  )

  const setModel = useCallback(
    async (model: string | null) => {
      const activeSessionId = sessionIdRef.current
      if (!activeSessionId) return
      await transport.setModel(activeSessionId, model, newId())
    },
    [transport],
  )

  const refresh = useCallback(async () => {
    try {
      const { sessionId: created } = await transport.createSession()
      sessionIdRef.current = created
      onSessionIdChange?.(created)
    } catch {
      setInstanceStatus('unavailable')
    }
    setHistory([])
    setError(null)
    setSystemNotices([])
    hasLocalActivityRef.current = false
    const fresh = createInitialSessionState()
    runStateRef.current = fresh
    setRunState(fresh)
  }, [transport, onSessionIdChange])

  // Probe the instance once per session + list sessions, and load the selected
  // session's stored history. Re-runs when sessionId changes (session switch).
  // Polls ONLY while the backend reports "initializing" (instance still being
  // provisioned), with a hard timeout so a stuck instance never polls forever.
  useEffect(() => {
    let cancelled = false
    let pollTimer: ReturnType<typeof setInterval> | null = null
    const startedAt = Date.now()
    // A NEW session selection starts clean; allow history hydration for it. A bare
    // re-probe (same session, container-loss heal) must NOT reset this flag, or it
    // would clobber an in-flight optimistic turn — only a real session switch does.
    if (lastProbedSessionIdRef.current !== sessionId) {
      lastProbedSessionIdRef.current = sessionId
      hasLocalActivityRef.current = false
      const fresh = createInitialSessionState()
      runStateRef.current = fresh
      setRunState(fresh)
    }

    // No session selected yet (first entry into Preview): pick one before probing.
    // The instance-status probe rides on a sessionId, so without this the panel
    // would never leave its initial "initializing" state. Reuse the most recent
    // stored session (history preserved) or create a fresh one; the resulting id
    // is lifted to the page-level state, which re-runs this effect with it set.
    if (!sessionId) {
      transport
        .listSessions()
        .then((items) => {
          if (cancelled) return
          const mostRecent = items[0]?.session_id
          if (typeof mostRecent === 'string' && mostRecent) {
            onSessionIdChangeRef.current?.(mostRecent)
            return
          }
          return transport.createSession().then(({ sessionId: created }) => {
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
    void transport.listSessions().catch(() => [])

    const stopPolling = () => {
      if (pollTimer !== null) {
        clearInterval(pollTimer)
        pollTimer = null
      }
    }

    const probe = () => {
      transport
        .getSession(sessionId)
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
  }, [sessionId, transport, reprobeNonce])

  // Subscribe to the session-level events channel once a session is selected.
  // One long-lived SSE carries ALL runs' events + system notices (broadcast on
  // the backend), replacing the old one-stream-per-message model — so mid-turn
  // sends and onlookers all render from this single stream. onEvent/onError are
  // read through refs so the subscription is not town down on every render;
  // it re-subscribes only on session switch. A dropped connection auto-reconnects
  // (unless the effect was cancelled), after which a history refetch is not
  // needed because the backend re-broadcasts live events to the new subscriber.
  const onEventRef = useRef(onEvent)
  onEventRef.current = onEvent
  const handleStreamErrorRef = useRef(handleStreamError)
  handleStreamErrorRef.current = handleStreamError
  useEffect(() => {
    if (!sessionId) return
    const activeSessionId = sessionId
    let cancelled = false
    let handle: { abort: () => void } | null = null
    let reconnectTimer: ReturnType<typeof setTimeout> | null = null
    // Exponential backoff so a persistently-down container (or a deleted one)
    // does not spin the events endpoint every 2s. Resets to fast once events
    // actually flow again.
    let attempts = 0

    const scheduleReconnect = () => {
      if (cancelled || reconnectTimer !== null) return
      const delay = Math.min(1000 * 2 ** attempts, 30000)
      attempts += 1
      reconnectTimer = setTimeout(() => {
        reconnectTimer = null
        subscribe()
      }, delay)
    }

    function subscribe() {
      if (cancelled) return
      handle = transport.subscribeEvents({
        sessionId: activeSessionId,
        onEvent: (event) => {
          attempts = 0 // events are flowing; next reconnect starts fast again
          onEventRef.current(event)
        },
        onError: (code, httpStatus) => {
          // Surface the instance status (initializing / unavailable / …), then
          // reconnect with backoff. A 409 during cold start means the container
          // is still coming up; without reconnect the events channel would die
          // on that first 409 and never recover once the container is ready.
          handleStreamErrorRef.current(code, httpStatus)
          scheduleReconnect()
        },
        onDone: () => {
          // Connection ended (not aborted): reconnect (backoff) to keep the
          // session receiving live events.
          scheduleReconnect()
        },
      })
    }
    subscribe()

    return () => {
      cancelled = true
      if (reconnectTimer !== null) clearTimeout(reconnectTimer)
      handle?.abort()
    }
  }, [sessionId, transport])

  const messages = history

  // Only a ready instance accepts a message. While initializing/unavailable/
  // maintenance the composer is closed; message_accepted flips status to ready.
  const canSend = instanceStatus === 'ready' && !!sessionIdRef.current

  return {
    messages,
    instanceStatus,
    isRunning: runState.isRunning,
    canSend,
    error,
    systemNotices,
    pendingInteractions: runState.pendingInteractions,
    runtimeState: runState.runtimeState,
    sendMessage,
    stop,
    respondInteraction,
    setPermissionMode,
    setModel,
    refresh,
    onEvent,
  }
}
