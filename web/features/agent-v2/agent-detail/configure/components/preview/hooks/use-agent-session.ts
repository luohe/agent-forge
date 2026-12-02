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
import type { SessionStreamEvent, SessionUserMessage } from '../session-stream-adapter'
import type {
  ProjectedMessage,
  ResolveInteractionBody,
  SessionDetail,
  SessionTransport,
} from '../session-transport'
import type { PreviewTask } from '../task-list-state'
import { useCallback, useEffect, useRef, useState } from 'react'
import { v4 as uuidV4 } from 'uuid'
import {
  createInitialSessionState,
  reduceSessionState,
  toolEventsToInvocations,
} from '../session-command-state'
import { SendMessageError } from '../session-transport'

type PreviewInstanceStatus = 'initializing' | 'ready' | 'unavailable' | 'maintenance'

type RunSnapshot = Pick<SessionState, 'currentRunId' | 'queuedRunIds'>

function snapshotRuns(state: SessionState): RunSnapshot {
  return { currentRunId: state.currentRunId, queuedRunIds: [...state.queuedRunIds] }
}

function isSameRunSnapshot(snapshot: RunSnapshot, state: SessionState): boolean {
  return (
    snapshot.currentRunId === state.currentRunId &&
    snapshot.queuedRunIds.length === state.queuedRunIds.length &&
    snapshot.queuedRunIds.every((runId, index) => runId === state.queuedRunIds[index])
  )
}

function hasNewAcceptedRun(snapshot: RunSnapshot, state: SessionState): boolean {
  const knownRunIds = new Set(snapshot.queuedRunIds)
  if (snapshot.currentRunId !== null) knownRunIds.add(snapshot.currentRunId)
  return (
    (state.currentRunId !== null && !knownRunIds.has(state.currentRunId)) ||
    state.queuedRunIds.some((runId) => !knownRunIds.has(runId))
  )
}

type PreviewMessageStatus = 'sending' | 'streaming' | 'done' | 'error'

export type PreviewChatMessage = {
  id: string
  role: 'user' | 'assistant' | 'system'
  content: string
  clientMessageId?: string
  status?: PreviewMessageStatus
  toolInvocations?: ToolInvocation[]
  taskList?: PreviewTask[]
  attachments?: MessageAttachment[]
  info?: unknown
  thinking?: string
  // A mid-turn prompt the CLI absorbed into the running turn (backend
  // `absorbed_mid_turn`). Its bubble is relocated back to its send-time
  // position, and later fragments of the owning turn must render BELOW it —
  // matching the transcript projection — instead of leapfrogging it again.
  absorbedMidTurn?: boolean
}

type SendMessageInput = {
  text: string
  attachments: MessageAttachment[]
  uploadIds: string[]
  // First-message group ownership for a group draft. Only carried on the first
  // message (the client remembers the draft's group); the backend ignores it for
  // an already-materialized session.
  group_id?: string | null
}

// A non-conversational SDK notice surfaced to the UI (init / task_* / rate_limit
// / conversation_reset / hook.* / mirror_error). `type` routes rendering.
export type PreviewSystemNotice = {
  id: string
  type: string
  data: Record<string, unknown>
}

type UseAgentSessionArgs = {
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
  stop: () => Promise<void>
  // Answer a pending interaction (allow/deny + optional answers/plan decision).
  respondInteraction: (requestId: string, body: ResolveInteractionBody) => Promise<void>
  setPermissionMode: (mode: string) => Promise<void>
  setModel: (model: string | null) => Promise<void>
  refresh: () => Promise<void>
  // Re-read the session detail and adopt a run the client did not start itself
  // (webhook / schedule). History shows that turn immediately; without this the
  // composer stays idle because SSE does not replay `message_accepted`.
  reloadDetail: () => Promise<void>
  onEvent: (event: SessionStreamEvent) => void
}

const INSTANCE_FAULT_STATUS: Record<string, PreviewInstanceStatus> = {
  app_instance_unavailable: 'unavailable',
  app_instance_config_fault: 'unavailable',
  app_instance_maintenance: 'maintenance',
  app_instance_initializing: 'initializing',
}

function faultStatus(error: unknown): PreviewInstanceStatus | null {
  if (typeof error !== 'object' || error === null) return null
  const code = (error as { code?: unknown }).code
  if (typeof code === 'string') return INSTANCE_FAULT_STATUS[code] ?? null
  return null
}

function newId(): string {
  return globalThis.crypto?.randomUUID?.() ?? uuidV4()
}

function revokeObjectUrl(url: string, ownedUrls: Set<string>): void {
  if (!ownedUrls.delete(url)) return
  URL.revokeObjectURL(url)
}

function releaseMessageObjectUrls(message: PreviewChatMessage, ownedUrls: Set<string>): void {
  for (const attachment of message.attachments ?? []) {
    if (attachment.localUrl) revokeObjectUrl(attachment.localUrl, ownedUrls)
  }
}

// Map the node's stored session projection (contract §3) into the UI's message
// shape. Unknown roles fall back to assistant; the projection order is
// preserved so `<Chat>` renders each user turn directly above its answer. A
// turn's paired tool_events become toolInvocations so tool cards survive a
// refresh (same downstream converter as the live stream).
function projectMessage(
  m: ProjectedMessage | SessionUserMessage,
  status: PreviewMessageStatus = 'done',
): PreviewChatMessage {
  const toolInvocations = toolEventsToInvocations('tool_events' in m ? m.tool_events : undefined)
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
  const isUser = m.role === 'user'
  // CLI-written rows (Stop interrupt marker) carry `synthetic`; render them as a
  // system note so a real user bubble is never faked from runtime plumbing.
  const synthetic = (m as ProjectedMessage).synthetic === true
  return {
    id: typeof m.id === 'string' ? m.id : newId(),
    role: synthetic ? 'system' : isUser ? 'user' : 'assistant',
    content: typeof m.content === 'string' ? m.content : '',
    status,
    ...(toolInvocations.length > 0 ? { toolInvocations } : {}),
    ...(attachments.length > 0 ? { attachments } : {}),
    ...('info' in m && m.info !== undefined ? { info: m.info } : {}),
  }
}

function projectHistory(messages: ProjectedMessage[]): PreviewChatMessage[] {
  return messages.map((message) => projectMessage(message))
}

// Stand-in assistant row for a run the server already started (webhook, schedule,
// or a refresh that missed `message_accepted`). An empty streaming assistant is
// what the thread renders as the germinating indicator. Live fragments replace it.
const SERVER_INFLIGHT_ASSISTANT_ID = 'server-inflight-assistant'

function withServerInFlightPlaceholder(
  messages: PreviewChatMessage[],
  serverRunning: boolean,
): PreviewChatMessage[] {
  const without = messages.filter((message) => message.id !== SERVER_INFLIGHT_ASSISTANT_ID)
  if (!serverRunning) return without
  const last = without[without.length - 1]
  if (last?.role === 'assistant') return without
  return [
    ...without,
    {
      id: SERVER_INFLIGHT_ASSISTANT_ID,
      role: 'assistant',
      content: '',
      status: 'streaming',
    },
  ]
}

// Rebuild the run→user anchor from committed history. Live insertion places an
// assistant fragment directly after the user bubble that owns its run; that map
// is otherwise only populated by `message_accepted`, so a reconnect or history
// hydration (frequent in long sessions) would leave it empty and push the
// fragment to the array tail. A run's assistant messages follow its user message
// in projection order, so the most-recent preceding user row is the owner.
function hydrateRunClientMessageMap(messages: ProjectedMessage[]): Map<string, string> {
  const map = new Map<string, string>()
  let lastUserId: string | null = null
  for (const message of messages) {
    if (message.role === 'user') {
      // A CLI-written row (Stop interrupt marker) is not a real user turn and
      // must never anchor a following assistant run.
      if (message.synthetic) continue
      if (typeof message.id === 'string') lastUserId = message.id
      continue
    }
    const runId = message.run_id
    if (typeof runId === 'string' && runId && lastUserId !== null) map.set(runId, lastUserId)
  }
  return map
}

function projectLiveUserMessage(
  message: SessionUserMessage,
  clientMessageId: string,
  status: PreviewMessageStatus,
): PreviewChatMessage {
  return { ...projectMessage(message, status), clientMessageId }
}

function replaceWithAuthoritativeHistory(
  items: PreviewChatMessage[],
  authoritative: PreviewChatMessage[],
  preserveLocalOnly: boolean,
  onReplaced: (message: PreviewChatMessage) => void,
  acceptedClientMessageIds: ReadonlySet<string>,
): PreviewChatMessage[] {
  if (!preserveLocalOnly) {
    for (const message of items) onReplaced(message)
    return authoritative
  }
  const authoritativeIndexById = new Map(authoritative.map((message, index) => [message.id, index]))
  const matchedAuthoritativeIds = new Set<string>()
  const authoritativeIdByLocalIndex = new Map<number, string>()
  const unresolved: number[] = []
  for (const [index, message] of items.entries()) {
    if (authoritativeIndexById.has(message.id)) {
      matchedAuthoritativeIds.add(message.id)
      authoritativeIdByLocalIndex.set(index, message.id)
      onReplaced(message)
    } else {
      unresolved.push(index)
    }
  }

  const unmatchedLocalIndices: number[] = []
  for (const index of unresolved) {
    const message = items[index]!
    const clientMessageId = message.clientMessageId
    let matched = false
    if (
      message.role === 'user' &&
      clientMessageId &&
      acceptedClientMessageIds.has(clientMessageId)
    ) {
      // A failed model run has no message_committed event, so its optimistic row
      // still carries client_message_id while history carries the SDK UUID. Match
      // only accepted turns, inside the surrounding known history anchors. The
      // one-to-one matching keeps intentionally repeated prompts distinct and a
      // POST-rejected local error can never be consumed by an older server row.
      let start = 0
      let end = authoritative.length
      for (let cursor = index - 1; cursor >= 0; cursor -= 1) {
        const anchor = authoritativeIndexById.get(items[cursor]!.id)
        if (anchor !== undefined) {
          start = anchor + 1
          break
        }
      }
      for (let cursor = index + 1; cursor < items.length; cursor += 1) {
        const anchor = authoritativeIndexById.get(items[cursor]!.id)
        if (anchor !== undefined) {
          end = anchor
          break
        }
      }
      const candidate = authoritative
        .slice(start, end)
        .find(
          (item) =>
            item.role === 'user' &&
            item.content === message.content &&
            !matchedAuthoritativeIds.has(item.id),
        )
      if (candidate) {
        matchedAuthoritativeIds.add(candidate.id)
        authoritativeIdByLocalIndex.set(index, candidate.id)
        onReplaced(message)
        matched = true
      }
    }
    if (!matched) unmatchedLocalIndices.push(index)
  }

  // Place local rows only after every optimistic user has been reconciled: an
  // error can precede the optimistic user that will become its next anchor.
  // Keeping these rows before that next anchor preserves their original turn;
  // appending them after the projection makes an old error look newly emitted.
  const localOnlyByNextAnchor = new Map<string, PreviewChatMessage[]>()
  const trailingLocalOnly: PreviewChatMessage[] = []
  for (const index of unmatchedLocalIndices) {
    const message = items[index]!
    let nextAnchor: string | undefined
    for (let cursor = index + 1; cursor < items.length; cursor += 1) {
      nextAnchor = authoritativeIdByLocalIndex.get(cursor)
      if (nextAnchor) break
    }
    if (nextAnchor) {
      const group = localOnlyByNextAnchor.get(nextAnchor) ?? []
      group.push(message)
      localOnlyByNextAnchor.set(nextAnchor, group)
    } else {
      trailingLocalOnly.push(message)
    }
  }
  return [
    ...authoritative.flatMap((message) => [
      ...(localOnlyByNextAnchor.get(message.id) ?? []),
      message,
    ]),
    ...trailingLocalOnly,
  ]
}

function upsertUserMessage(
  items: PreviewChatMessage[],
  message: PreviewChatMessage,
): PreviewChatMessage[] {
  const index = items.findIndex(
    (item) =>
      item.role === 'user' &&
      (item.clientMessageId === message.clientMessageId || item.id === message.id),
  )
  if (index < 0) return [...items, message]
  const next = [...items]
  next[index] = message
  return next.filter(
    (item, itemIndex) => itemIndex === index || item.role !== 'user' || item.id !== message.id,
  )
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
  // No eager knowledge was configured. Ready and failed stay visible: they
  // share the header notice banner with other system notices.
  'knowledge_none',
])

export function useAgentSession({
  sessionId,
  transport,
  onSessionIdChange,
}: UseAgentSessionArgs): UseAgentSessionResult {
  const [runState, setRunState] = useState<SessionState>(createInitialSessionState)
  const [history, setHistory] = useState<PreviewChatMessage[]>([])
  const messageObjectUrlsRef = useRef(new Set<string>())
  // Readiness is reactive (契约 §6): the detail endpoint no longer carries
  // `instance_status`, so a session is optimistically ready until a send/events
  // fault code (initializing / unavailable / maintenance) says otherwise.
  const [instanceStatus, setInstanceStatus] = useState<PreviewInstanceStatus>('ready')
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
  // A browser-local key per platform session isolates stateful Dify tool
  // executors across tabs without changing Claude's own session identity.
  const sessionKeysRef = useRef(new Map<string, string>())
  const sessionKeyFor = useCallback((id: string): string => {
    const existing = sessionKeysRef.current.get(id)
    if (existing) return existing
    const created = newId()
    sessionKeysRef.current.set(id, created)
    return created
  }, [])
  // True once the user has driven local activity (sent a message) for the
  // current session, so a late history fetch never clobbers optimistic state.
  const hasLocalActivityRef = useRef(false)
  // The sessionId the probe effect last ran a fresh-session reset for, so a
  // session switch is distinguished from a same-session re-run and does not wipe
  // optimistic state.
  const lastProbedSessionIdRef = useRef<string | null>(null)
  // Parent passes a fresh inline callback each render; hold it in a ref so the
  // probe effect can call it without listing it as a dependency (which would
  // otherwise re-run the effect on every parent render).
  const onSessionIdChangeRef = useRef(onSessionIdChange)
  onSessionIdChangeRef.current = onSessionIdChange
  // message_accepted is the ordering anchor between the optimistic user message
  // and Assistant fragments that may arrive only after another user turn is queued.
  const runClientMessageIdsRef = useRef(new Map<string, string>())
  // Only server-accepted optimistic rows may be reconciled by content/history
  // anchors. A POST-rejected row must stay visible even when an older server
  // message has the same text.
  const acceptedClientMessageIdsRef = useRef(new Set<string>())
  // The history row that was last when each optimistic message was sent
  // (clientMessageId → row id, null when the list was empty). An absorbed
  // mid-turn prompt is the transcript projection's child of exactly that row,
  // so on the backend's absorbed `message_end` its bubble moves back here
  // instead of sitting under later assistant output that leapfrogged it.
  const sendAnchorsRef = useRef(new Map<string, string | null>())
  // True while isRunning was inferred from the session detail's run_status
  // rather than a live SSE frame. A confirmed idle detail may clear either a
  // server-adopted run or the same locally accepted run snapshot.
  const serverAdoptedRef = useRef(false)
  // Monotonic token so a slow detail response cannot overwrite a newer one.
  const detailEpochRef = useRef(0)

  useEffect(() => {
    const ownedUrls = messageObjectUrlsRef.current
    return () => {
      for (const url of ownedUrls) URL.revokeObjectURL(url)
      ownedUrls.clear()
    }
  }, [sessionId])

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
    // A live frame owns the run from here. A later idle catalog read must not
    // clear it; only a run we adopted from the server (no frames yet) yields to
    // a newer idle snapshot.
    if (
      next.isRunning &&
      (event.event === 'message_accepted' ||
        event.event === 'message' ||
        event.event === 'thinking' ||
        event.event === 'agent_thought' ||
        event.event === 'interaction_required')
    )
      serverAdoptedRef.current = false
    // Keep one ordered transcript. The first visible fragment inserts its
    // Assistant message at that point; later fragments update it in place, so
    // a user message queued mid-run remains after the Assistant output already
    // visible when it was sent.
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
          let insertionIndex =
            previousMessageIndex >= 0
              ? previousMessageIndex + 1
              : userIndex >= 0
                ? userIndex + 1
                : merged.length
          // An absorbed mid-turn prompt was relocated back to its send-time
          // spot; the rest of the owning turn's output belongs BELOW it (the
          // transcript projection orders the absorbed user row the same way),
          // so never insert between the anchor row and such a bubble.
          while (insertionIndex < merged.length && merged[insertionIndex]?.absorbedMidTurn === true)
            insertionIndex += 1
          merged.splice(insertionIndex, 0, projected)
        } else {
          merged[index] = projected
        }
        changed = true
      }
      if (!changed) return items
      // The server-adopted placeholder only covers the gap before the first
      // live fragment. Once a real assistant row exists, drop it.
      return merged.filter((item) => item.id !== SERVER_INFLIGHT_ASSISTANT_ID)
    })

    switch (event.event) {
      case 'message_accepted':
        if (event.clientMessageId) acceptedClientMessageIdsRef.current.add(event.clientMessageId)
        if (event.runId && event.clientMessageId)
          runClientMessageIdsRef.current.set(event.runId, event.clientMessageId)
        if (event.clientMessageId && event.userMessage) {
          const accepted = projectLiveUserMessage(
            event.userMessage,
            event.clientMessageId,
            'sending',
          )
          setHistory((items) => {
            const optimistic = items.find(
              (item) => item.role === 'user' && item.clientMessageId === event.clientMessageId,
            )
            return upsertUserMessage(items, {
              ...accepted,
              ...(optimistic?.attachments ? { attachments: optimistic.attachments } : {}),
            })
          })
        }
        setError(null)
        setInstanceStatus((s) => (s === 'initializing' ? 'ready' : s))
        break
      case 'message_committed':
        if (event.clientMessageId) acceptedClientMessageIdsRef.current.add(event.clientMessageId)
        if (event.clientMessageId && event.userMessage) {
          const committed = projectLiveUserMessage(event.userMessage, event.clientMessageId, 'done')
          setHistory((items) => {
            const optimistic = items.find(
              (item) => item.role === 'user' && item.clientMessageId === event.clientMessageId,
            )
            for (const attachment of optimistic?.attachments ?? []) {
              if (attachment.localUrl)
                revokeObjectUrl(attachment.localUrl, messageObjectUrlsRef.current)
            }
            return upsertUserMessage(items, committed)
          })
        }
        break
      case 'message_end': {
        // A successful SDK result is authoritative even when transcript
        // enrichment missed its bounded window. Do not leave the optimistic user
        // row saying "sending"; reconnect/history will replace it when available.
        // An absorbed mid-turn prompt (backend `absorbed_mid_turn`) is still a
        // real user message: Claude merges it into the running turn instead of
        // answering it as its own turn, so it has no `message_committed` and its
        // bubble would otherwise sit at "sending" forever. Keep it visible as
        // "done" — history hydration now projects the absorbed prompt back as a
        // user row, so it is never lost on refresh either.
        const endedRunId = event.runId
        if (endedRunId) {
          const clientMessageId = runClientMessageIdsRef.current.get(endedRunId)
          if (clientMessageId) {
            const anchor = sendAnchorsRef.current.get(clientMessageId)
            sendAnchorsRef.current.delete(clientMessageId)
            const absorbed = event.raw?.absorbed_mid_turn === true
            setHistory((items) => {
              const index = items.findIndex(
                (item) => item.clientMessageId === clientMessageId && item.status === 'sending',
              )
              const bubble = index >= 0 ? items[index] : undefined
              if (!bubble) return items
              const done: PreviewChatMessage = {
                ...bubble,
                status: 'done',
                ...(absorbed ? { absorbedMidTurn: true } : {}),
              }
              // Match the committed row whichever id it currently carries: a
              // committed user row swaps its optimistic id for the transcript
              // one, but keeps clientMessageId.
              const anchorIndex =
                absorbed && anchor != null
                  ? items.findIndex((item) => item.id === anchor || item.clientMessageId === anchor)
                  : -1
              if (anchorIndex < 0 || anchorIndex === index)
                return items.map((item, i) => (i === index ? done : item))
              const next = items.filter((_, i) => i !== index)
              next.splice(anchorIndex > index ? anchorIndex : anchorIndex + 1, 0, done)
              return next
            })
          }
        }
        break
      }
      case 'error':
        if (event.clientMessageId) {
          sendAnchorsRef.current.delete(event.clientMessageId)
          setHistory((items) =>
            items.map((item) =>
              item.clientMessageId === event.clientMessageId && item.status === 'sending'
                ? { ...item, status: 'error' }
                : item,
            ),
          )
        }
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

  const handleStreamError = useCallback((code: string, _httpStatus?: number) => {
    // A mid-session container loss heals into a credentialed rebuild and answers
    // 409 `app_instance_initializing`. Treat it as "starting", NOT "unavailable":
    // readiness is reactive, so the session returns to `ready` once a later
    // `message_accepted` (or a successful re-send) lands. Must be tested BEFORE
    // the broad `409 && !maintenance` arm below, which would otherwise collapse
    // it to `unavailable` and strand the panel.
    if (code === 'app_instance_initializing') {
      setInstanceStatus('initializing')
    } else if (
      code === 'app_instance_unavailable' ||
      code === 'app_instance_config_fault' ||
      code === 'unavailable'
    )
      setInstanceStatus('unavailable')
    else if (code === 'app_instance_maintenance') setInstanceStatus('maintenance')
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
    const { session_id: created } = await transport.createSession()
    sessionIdRef.current = created
    onSessionIdChange?.(created)
    return created
  }, [transport, onSessionIdChange])

  const sendMessage = useCallback(
    async ({ text, attachments, uploadIds, group_id }: SendMessageInput) => {
      if (!text.trim() && uploadIds.length === 0) return false
      const clientMessageId = newId()
      for (const attachment of attachments) {
        if (attachment.localUrl) messageObjectUrlsRef.current.add(attachment.localUrl)
      }
      // Local activity: a late history fetch must not clobber this optimistic turn.
      hasLocalActivityRef.current = true
      setHistory((items) => {
        // Idempotent under StrictMode's double-invoked updaters (same items in,
        // same anchor out).
        sendAnchorsRef.current.set(
          clientMessageId,
          items.length > 0 ? (items[items.length - 1]?.id ?? null) : null,
        )
        return [
          ...items,
          {
            id: clientMessageId,
            role: 'user',
            content: text,
            clientMessageId,
            status: 'sending',
            attachments,
          },
        ]
      })
      let activeSessionId: string
      try {
        activeSessionId = await ensureSession()
      } catch {
        for (const attachment of attachments) {
          if (attachment.localUrl) messageObjectUrlsRef.current.delete(attachment.localUrl)
        }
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
          sessionKey: sessionKeyFor(activeSessionId),
          body: {
            client_message_id: clientMessageId,
            text,
            upload_ids: uploadIds,
            ...(group_id !== undefined && group_id !== null ? { group_id } : {}),
          },
        })
      } catch (error) {
        for (const attachment of attachments) {
          if (attachment.localUrl) messageObjectUrlsRef.current.delete(attachment.localUrl)
        }
        const code = error instanceof SendMessageError ? error.code : undefined
        const httpStatus = error instanceof SendMessageError ? error.httpStatus : undefined
        if (code && INSTANCE_FAULT_STATUS[code]) handleStreamError(code, httpStatus)
        sendAnchorsRef.current.delete(clientMessageId)
        setHistory((items) =>
          items.map((item) =>
            item.clientMessageId === clientMessageId ? { ...item, status: 'error' } : item,
          ),
        )
        return false
      }
      return true
    },
    [transport, ensureSession, handleStreamError, sessionKeyFor],
  )

  const stop = useCallback(async () => {
    // Do NOT abort the SSE stream. The backend's interrupt emits an
    // `agent_stopped` terminal frame back over that same live stream, and
    // `onEvent` resets the run state when it arrives. Aborting here would drop
    // that frame, leaving isRunning=true forever so the composer never
    // re-enables — the stream ends on its own once the run is interrupted.
    const activeSessionId = sessionIdRef.current
    if (activeSessionId) await transport.stop(activeSessionId, '')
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
      const { session_id: created } = await transport.createSession()
      sessionIdRef.current = created
      onSessionIdChange?.(created)
    } catch {
      setInstanceStatus('unavailable')
    }
    setHistory([])
    setError(null)
    setSystemNotices([])
    hasLocalActivityRef.current = false
    sendAnchorsRef.current.clear()
    acceptedClientMessageIdsRef.current.clear()
    serverAdoptedRef.current = false
    const fresh = createInitialSessionState()
    runStateRef.current = fresh
    setRunState(fresh)
  }, [transport, onSessionIdChange])

  // Fold one session detail into history + the composer running flag. A webhook
  // or schedule run is already in the transcript and in `session.run_status`,
  // but its `message_accepted` frame is not replayed on the events channel.
  const applyLoadedDetail = useCallback(
    (res: SessionDetail, preserveLocalOnly: boolean, requestedRuns: RunSnapshot) => {
      runClientMessageIdsRef.current = hydrateRunClientMessageMap(res.messages)
      const current = runStateRef.current
      // Only a snapshot-valid running response may create a streaming placeholder
      // or adopt a server run; a stale response must not revive either one.
      const serverRunning =
        res.session?.run_status === 'running' && isSameRunSnapshot(requestedRuns, current)
      const showServerInFlightPlaceholder =
        serverRunning ||
        (res.session?.run_status === 'unknown' && current.isRunning && serverAdoptedRef.current)
      setHistory((items) =>
        withServerInFlightPlaceholder(
          replaceWithAuthoritativeHistory(
            items,
            projectHistory(res.messages),
            preserveLocalOnly,
            (message) => releaseMessageObjectUrls(message, messageObjectUrlsRef.current),
            acceptedClientMessageIdsRef.current,
          ),
          showServerInFlightPlaceholder,
        ),
      )
      if (serverRunning) {
        if (current.isRunning) return
        serverAdoptedRef.current = true
        const next = { ...current, isRunning: true }
        runStateRef.current = next
        setRunState(next)
        return
      }
      // A failed runtime status lookup is UNKNOWN, not proof of completion. Only
      // a confirmed idle response may recover a local run whose terminal SSE frame
      // was missed. Runs already known at request time may finish or advance;
      // only a newly accepted current or queued run invalidates this response.
      if (res.session?.run_status !== 'idle' || !current.isRunning) {
        if (!current.isRunning) serverAdoptedRef.current = false
        return
      }
      if (hasNewAcceptedRun(requestedRuns, current)) return
      if (requestedRuns.currentRunId === null && !serverAdoptedRef.current) return
      serverAdoptedRef.current = false
      const next = { ...current, isRunning: false, currentRunId: null, queuedRunIds: [] }
      runStateRef.current = next
      setRunState(next)
    },
    [],
  )

  const reloadDetail = useCallback(() => {
    const activeSessionId = sessionIdRef.current
    if (!activeSessionId) return Promise.resolve()
    const epoch = ++detailEpochRef.current
    const requestedRuns = snapshotRuns(runStateRef.current)
    return transport
      .getSession(activeSessionId)
      .then((res) => {
        if (epoch !== detailEpochRef.current) return
        if (sessionIdRef.current !== activeSessionId) return
        setInstanceStatus('ready')
        applyLoadedDetail(res, true, requestedRuns)
      })
      .catch(() => {})
  }, [transport, applyLoadedDetail])

  // Probe once per session + list sessions, and load the selected session's
  // stored history. Re-runs when sessionId changes (session switch). There is no
  // readiness polling: the detail endpoint no longer carries `instance_status`
  // (契约 §6), so readiness is reactive via send/events fault codes.
  useEffect(() => {
    let cancelled = false
    // A NEW session selection starts clean; allow history hydration for it.
    if (lastProbedSessionIdRef.current !== sessionId) {
      lastProbedSessionIdRef.current = sessionId
      hasLocalActivityRef.current = false
      sendAnchorsRef.current.clear()
      acceptedClientMessageIdsRef.current.clear()
      serverAdoptedRef.current = false
      const fresh = createInitialSessionState()
      runStateRef.current = fresh
      setRunState(fresh)
    }

    // No session selected yet (first entry into Preview): pick one before probing.
    // Reuse the most recent stored session (history preserved) or create a fresh
    // draft; the resulting id is lifted to the page-level state, which re-runs
    // this effect with it set.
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
          return transport.createSession().then(({ session_id: created }) => {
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

    const epoch = ++detailEpochRef.current
    const requestedRuns = snapshotRuns(runStateRef.current)
    transport
      .getSession(sessionId)
      .then((res) => {
        if (cancelled || epoch !== detailEpochRef.current) return
        // A successful detail read means the runtime is addressable; the detail
        // no longer reports container readiness, so treat it as ready and let
        // fault codes degrade it reactively from here.
        setInstanceStatus('ready')
        // History is authoritative for committed messages, while active local
        // optimistic turns survive a late hydrate until their commit arrives.
        // `run_status` covers a run this client did not start (webhook).
        applyLoadedDetail(res, hasLocalActivityRef.current, requestedRuns)
      })
      .catch((probeError) => {
        if (cancelled) return
        setInstanceStatus(faultStatus(probeError) ?? 'unavailable')
      })

    return () => {
      cancelled = true
    }
  }, [sessionId, transport, applyLoadedDetail])

  // Subscribe to the session-level events channel once a session is selected.
  // One long-lived SSE carries ALL runs' events + system notices (broadcast on
  // the backend), replacing the old one-stream-per-message model — so mid-turn
  // sends and onlookers all render from this single stream. onEvent/onError are
  // read through refs so the subscription is not town down on every render;
  // it re-subscribes only on session switch. A dropped connection auto-reconnects
  // (unless the effect was cancelled). Because SSE has no persistent replay,
  // reconnect also hydrates history before subscribing again.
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
        const epoch = ++detailEpochRef.current
        const requestedRuns = snapshotRuns(runStateRef.current)
        void transport
          .getSession(activeSessionId)
          .then((res) => {
            if (cancelled || epoch !== detailEpochRef.current) return
            // A successful detail read means the runtime is addressable again
            // (cold start finished / rebuild completed). Without flipping back
            // to `ready` here, a panel that entered `initializing` on the first
            // 409 would stay on "正在准备预览" forever: no message can be sent
            // (composer closed), so the `message_accepted` recovery never fires.
            setInstanceStatus('ready')
            applyLoadedDetail(res, true, requestedRuns)
          })
          .catch(() => {})
          .finally(subscribe)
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
  }, [sessionId, transport, applyLoadedDetail])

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
    reloadDetail,
    onEvent,
  }
}
