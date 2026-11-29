// Preview session client-side reducer (contract §3.4 / G-15/G-16).
//
// Folds parsed `SessionStreamEvent`s into a `SessionState` for the UI. Rules:
// - Monotonic `sequence` de-dup: an event at or below `lastSequence` is dropped
//   (returns the same state reference so React can skip a re-render).
// - `message_accepted` starts a run (running=true, currentRunId set, answer reset
//   for the new run's incremental text).
// - `message` appends incremental `answer` text — but only for the active run;
//   late output from a superseded run is ignored.
// - `message_end` ends the current run WITHOUT clearing the session (it stays open
//   for the next message).
// - `error` ends the run; a neutral terminal (agent_stopped) is a clean stop, so
//   `error` stays null. A non-neutral error surfaces its code.
// - `sdk_session_id` is back-filled the first time an event carries it (G-7).

import type { SessionStreamEvent } from './session-stream-adapter'

// One tool call surfaced by agent_thought. A tool_use opens it (running); the
// matching tool_result (by toolUseId) fills result/isError and closes it.
// A Task/Agent tool spawns a subagent whose own text + tool activity (carried by
// events with parent_tool_use_id === this toolUseId) nest under it: `childText`
// accumulates the subagent's answer, `children` its tool calls. Subagents emit
// no partial stream, so childText fills from complete AssistantMessage deltas.
export type ToolInvocation = {
  toolUseId: string
  name: string
  args?: Record<string, unknown>
  result?: unknown
  structuredResult?: unknown
  isError?: boolean
  status: 'running' | 'done' | 'error'
  // Workspace-import progress (tool_progress ticks). Only updated while the call
  // is running; a progress tick never closes the card or flips status.
  bytesWritten?: number
  bytesTotal?: number | null
  // Set when this tool call itself ran inside a subagent (its parent Task/Agent
  // tool_use id); undefined/null for a main-agent tool call.
  parentToolUseId?: string | null
  // Subagent activity nested under a Task/Agent tool call.
  childText?: string
  // In-progress subagent thinking, accumulated from `thinking` deltas.
  childThinking?: string
  children?: ToolInvocation[]
}

// One persisted tool event from the history projection (backend contract §4):
// tool_use already paired with its tool_result into a single flat item. Distinct
// from the real-time SSE `tool` shape, which arrives as two separate events.
export type ProjectedToolEvent = {
  tool_use_id: string
  name?: string
  args?: Record<string, unknown>
  result?: unknown
  structured_result?: unknown
  is_error?: boolean
}

// Map persisted history tool_events (already paired, snake_case) to the UI's
// ToolInvocation. Unlike `reduceToolEvent`, which folds live SSE events one at a
// time, each history item is a complete call, so this is a 1:1 map. `status` is
// derived: a present result closes it (error/done); no result reads as running.
export function toolEventsToInvocations(
  events: ProjectedToolEvent[] | undefined,
): ToolInvocation[] {
  if (!events) return []
  return events.map((event) => {
    const hasResult = 'result' in event
    const isError = event.is_error ?? false
    const invocation: ToolInvocation = {
      toolUseId: event.tool_use_id,
      name: event.name ?? '',
      args: event.args,
      isError,
      status: hasResult ? (isError ? 'error' : 'done') : 'running',
    }
    if (hasResult) invocation.result = event.result
    if ('structured_result' in event) invocation.structuredResult = event.structured_result
    return invocation
  })
}

type AssistantMessageDraft = {
  id: string
  runId: string | null
  content: string
  toolInvocations: ToolInvocation[]
  status: 'streaming' | 'done' | 'error'
  // In-progress thinking tail accumulated from `thinking` deltas.
  thinking: string
}

export type SessionState = {
  sessionId: string | null
  sdkSessionId: string | null
  currentRunId: string | null
  queuedRunIds: string[]
  isRunning: boolean
  answer: string
  toolInvocations: ToolInvocation[]
  assistantMessages: AssistantMessageDraft[]
  error: string | null
  // Per-run de-dup water marks. Keyed by run_id: each run has its OWN sequence
  // space (the backend's sequence counter resets to 0 when a container is
  // rebuilt on config save, so a session-wide single water mark would wrongly
  // drop the new run's frames — that was bug B-1). A run is de-duped only
  // against its own last-seen sequence.
  runSequences: Record<string, number>
  // Pending HITL interactions keyed by requestId, in arrival order. The UI
  // renders an operable card only for the current takeover holder; an
  // interaction_resolved event (answer / cancel / expire) removes its entry.
  pendingInteractions: PendingInteraction[]
  // Current runtime model + permission mode, mirrored from runtime_state events
  // so the composer's control affordances reflect the live session.
  runtimeState: RuntimeStateView | null
}

// One pending HITL interaction surfaced to the UI (contract §3.1).
export type PendingInteraction = {
  requestId: string
  runId: string | null
  kind: 'tool_permission' | 'ask_question' | 'exit_plan'
  takeoverPrincipal: string | null
  payload: Record<string, unknown>
}

export type RuntimeStateView = {
  model: string | null
  permissionMode: string | null
  availablePermissionModes: string[]
  availableModels: string[]
}

export function createInitialSessionState(): SessionState {
  return {
    sessionId: null,
    sdkSessionId: null,
    currentRunId: null,
    queuedRunIds: [],
    isRunning: false,
    answer: '',
    toolInvocations: [],
    assistantMessages: [],
    error: null,
    runSequences: {},
    pendingInteractions: [],
    runtimeState: null,
  }
}

// Fold an agent_thought's tool event into the invocation list. tool_use appends
// a running entry; tool_result pairs onto the matching toolUseId. Only the
// changed entry is rebuilt (new object) — the rest keep their reference so the
// downstream converter's per-message cache is not invalidated (TRD §4.2/§6).
// A subagent's tool events (parentToolUseId set) nest under their parent Task
// tool call's `children` rather than appearing at the top level.
function reduceToolEvent(
  invocations: ToolInvocation[],
  tool: NonNullable<SessionStreamEvent['tool']>,
  parentToolUseId?: string | null,
): ToolInvocation[] {
  if (parentToolUseId) {
    // Nest under the parent Task/Agent tool call, recursing into its children.
    let matched = false
    const next = invocations.map((inv) => {
      if (inv.toolUseId !== parentToolUseId) return inv
      matched = true
      return { ...inv, children: reduceToolEvent(inv.children ?? [], tool) }
    })
    // If the parent is not found yet, drop to top level rather than lose it.
    return matched ? next : reduceToolEvent(invocations, tool)
  }
  if (tool.kind === 'tool_use') {
    const existingIndex = invocations.findIndex(
      (invocation) => invocation.toolUseId === tool.toolUseId,
    )
    const invocation: ToolInvocation = {
      toolUseId: tool.toolUseId,
      name: tool.name,
      args: tool.input,
      status: 'running',
    }
    if (existingIndex < 0) return [...invocations, invocation]
    return invocations.map((existing, index) =>
      index === existingIndex
        ? {
            ...existing,
            name: tool.name,
            args: tool.input,
            status: existing.status === 'running' ? 'running' : existing.status,
          }
        : existing,
    )
  }
  if (tool.kind === 'tool_progress') {
    // Progress tick: update bytes only, leave status untouched (never closes the
    // card — only tool_result does). Drop the frame if the tool_use is unknown.
    let matched = false
    const next = invocations.map((inv) => {
      if (inv.toolUseId !== tool.toolUseId) return inv
      matched = true
      return {
        ...inv,
        bytesWritten: tool.bytesWritten,
        bytesTotal: tool.bytesTotal,
      } satisfies ToolInvocation
    })
    return matched ? next : invocations
  }
  // tool_result: pair onto the matching tool_use (backend leaves name empty here).
  let matched = false
  const next = invocations.map((inv) => {
    if (inv.toolUseId !== tool.toolUseId) return inv
    matched = true
    return {
      ...inv,
      result: tool.resultContent,
      structuredResult: tool.structuredResult,
      isError: tool.isError,
      status: tool.isError ? 'error' : 'done',
    } satisfies ToolInvocation
  })
  return matched ? next : invocations
}

// Append a subagent's answer text onto its parent Task/Agent tool call's
// `childText` (subagents have no partial stream; text arrives as complete deltas).
function appendChildText(
  invocations: ToolInvocation[],
  parentToolUseId: string,
  text: string,
): ToolInvocation[] {
  return invocations.map((inv) =>
    inv.toolUseId === parentToolUseId ? { ...inv, childText: (inv.childText ?? '') + text } : inv,
  )
}

function appendChildThinking(
  invocations: ToolInvocation[],
  parentToolUseId: string,
  text: string,
): ToolInvocation[] {
  return invocations.map((inv) =>
    inv.toolUseId === parentToolUseId
      ? { ...inv, childThinking: (inv.childThinking ?? '') + text }
      : inv,
  )
}

// On a neutral stop (agent_stopped), any tool still running was cancelled by the
// interrupt: mark it failed so the card turns red instead of staying "running"
// forever. The backend also synthesizes a failure tool_result for imports, but
// this fallback covers non-import tools and any frame that raced the stop.
function failRunningInvocations(invocations: ToolInvocation[]): ToolInvocation[] {
  return invocations.map((inv) => {
    const children = inv.children ? failRunningInvocations(inv.children) : inv.children
    const next: ToolInvocation =
      inv.status === 'running' ? { ...inv, status: 'error', isError: true } : inv
    return children === inv.children ? next : { ...next, children }
  })
}

// On a neutral stop, fail any running tool inside the assistant messages too. The
// real rendered cards live in `assistantMessages[].toolInvocations` (the top-level
// `state.toolInvocations` field is a legacy mirror with no consumer), so this is
// what actually turns a stuck "running" card red. Also flips the message to done.
function failRunningInAssistantMessages(
  messages: AssistantMessageDraft[],
  event: SessionStreamEvent,
): AssistantMessageDraft[] {
  const messageId = event.messageId
  return messages.map((message) => {
    const matches =
      message.status === 'streaming' &&
      (messageId ? message.id === messageId : message.runId === event.runId)
    if (!matches) return message
    return {
      ...message,
      status: 'done',
      toolInvocations: failRunningInvocations(message.toolInvocations),
    }
  })
}

function assistantMessageId(event: SessionStreamEvent): string | null {
  if (event.messageId) return event.messageId
  return event.runId ? `run-${event.runId}` : null
}

function updateAssistantMessage(
  messages: AssistantMessageDraft[],
  event: SessionStreamEvent,
): AssistantMessageDraft[] {
  const eventMessageId = assistantMessageId(event)
  const matchedToolMessage =
    event.event === 'agent_thought' && event.tool
      ? messages.find((message) =>
          message.toolInvocations.some(
            (invocation) => invocation.toolUseId === event.tool?.toolUseId,
          ),
        )
      : undefined
  const id = matchedToolMessage?.id ?? event.messageId ?? eventMessageId
  if (!id) return messages
  const index = messages.findIndex((message) => message.id === id)
  const current: AssistantMessageDraft =
    index >= 0
      ? messages[index]!
      : {
          id,
          runId: event.runId,
          content: '',
          toolInvocations: [],
          status: 'streaming',
          thinking: '',
        }

  let next = current
  if (event.event === 'thinking') {
    const text = event.thinking ?? ''
    next = event.parentToolUseId
      ? {
          ...current,
          toolInvocations: appendChildThinking(
            current.toolInvocations,
            event.parentToolUseId,
            text,
          ),
        }
      : { ...current, thinking: current.thinking + text }
  } else if (event.event === 'message') {
    if (event.parentToolUseId) {
      next = {
        ...current,
        toolInvocations: appendChildText(
          current.toolInvocations,
          event.parentToolUseId,
          event.answer ?? '',
        ),
      }
    } else {
      next = { ...current, content: current.content + (event.answer ?? '') }
    }
  } else if (event.event === 'agent_thought' && event.tool) {
    next = {
      ...current,
      toolInvocations: reduceToolEvent(current.toolInvocations, event.tool, event.parentToolUseId),
    }
  }

  if (index < 0) return [...messages, next]
  return messages.map((message, messageIndex) => (messageIndex === index ? next : message))
}

function resumeInFlightRun(state: SessionState, runId: string | null): SessionState {
  // A refresh misses message_accepted. The next token or tool event still
  // carries the run id, so adopt that run; otherwise the rest of the reply is
  // dropped until the next history load.
  if (state.currentRunId !== null || runId === null) return state
  return {
    ...state,
    currentRunId: runId,
    isRunning: true,
    answer: '',
    toolInvocations: [],
    error: null,
  }
}

function finishAssistantMessages(
  messages: AssistantMessageDraft[],
  event: SessionStreamEvent,
  status: 'done' | 'error',
): AssistantMessageDraft[] {
  const messageId = event.messageId
  return messages.map((message) =>
    message.status === 'streaming' &&
    (messageId ? message.id === messageId : message.runId === event.runId)
      ? { ...message, status }
      : message,
  )
}

export function reduceSessionState(state: SessionState, event: SessionStreamEvent): SessionState {
  // Per-run monotonic de-dup: an event is stale only relative to its OWN run's
  // last-seen sequence. A run with no water mark yet (first frame, incl. a run
  // whose sequence restarts at 0 after a container rebuild — bug B-1) is never
  // dropped. Events with no run_id (system notices) are not sequence-de-duped
  // here. Keep the same state reference on a drop so consumers can skip a render.
  const runKey = event.runId
  if (runKey !== null) {
    const seen = state.runSequences[runKey]
    if (seen !== undefined && event.sequence <= seen) return state
  }

  const base: SessionState = {
    ...state,
    runSequences:
      runKey !== null ? { ...state.runSequences, [runKey]: event.sequence } : state.runSequences,
    sessionId: state.sessionId ?? event.sessionId ?? null,
    sdkSessionId: state.sdkSessionId ?? event.sdkSessionId ?? null,
  }

  switch (event.event) {
    case 'message_accepted': {
      if (event.runId === null) return base
      if (base.currentRunId === null) {
        return {
          ...base,
          currentRunId: event.runId,
          isRunning: true,
          answer: '',
          toolInvocations: [],
          error: null,
        }
      }
      if (event.runId === base.currentRunId || base.queuedRunIds.includes(event.runId)) return base
      return { ...base, queuedRunIds: [...base.queuedRunIds, event.runId], isRunning: true }
    }

    case 'thinking': {
      const active = resumeInFlightRun(base, event.runId)
      if (event.runId !== null && event.runId !== active.currentRunId) return active
      const assistantMessages = updateAssistantMessage(active.assistantMessages, event)
      if (event.runId === null) return { ...active, assistantMessages }
      if (!event.parentToolUseId) return { ...active, assistantMessages }
      return {
        ...active,
        assistantMessages,
        toolInvocations: appendChildThinking(
          active.toolInvocations,
          event.parentToolUseId,
          event.thinking ?? '',
        ),
      }
    }

    case 'message': {
      // A task notification can trigger a new Assistant message after the platform
      // run has ended. It has message_id but no run_id and must remain independent
      // from the prior run's text and tools.
      const active = resumeInFlightRun(base, event.runId)
      if (event.runId !== null && event.runId !== active.currentRunId) return active
      const assistantMessages = updateAssistantMessage(active.assistantMessages, event)
      if (event.runId === null) return { ...active, assistantMessages }
      if (event.parentToolUseId)
        return {
          ...active,
          assistantMessages,
          toolInvocations: appendChildText(
            active.toolInvocations,
            event.parentToolUseId,
            event.answer ?? '',
          ),
        }
      return {
        ...active,
        assistantMessages,
        answer: active.answer + (event.answer ?? ''),
      }
    }

    case 'agent_thought': {
      if (!event.tool) return base
      // A runless result is a background-task terminal. It must not mutate a
      // completed Bash card from an earlier platform run.
      if (event.runId === null && event.tool.kind === 'tool_result') return base
      const active = resumeInFlightRun(base, event.runId)
      if (event.runId !== null && event.runId !== active.currentRunId) return active
      const assistantMessages = updateAssistantMessage(active.assistantMessages, event)
      if (event.runId === null) return { ...active, assistantMessages }
      return {
        ...active,
        assistantMessages,
        toolInvocations: reduceToolEvent(active.toolInvocations, event.tool, event.parentToolUseId),
      }
    }

    case 'message_end': {
      const assistantMessages = finishAssistantMessages(base.assistantMessages, event, 'done')
      if (event.runId !== null && event.runId !== base.currentRunId) {
        // A queued mid-turn Run can end without ever becoming current when Claude
        // absorbs that prompt into the active turn. Drop it from the queue so the
        // UI does not keep germinating under the absorbed user bubble.
        if (base.queuedRunIds.includes(event.runId)) {
          return {
            ...base,
            assistantMessages,
            queuedRunIds: base.queuedRunIds.filter((id) => id !== event.runId),
          }
        }
        return assistantMessages === base.assistantMessages ? base : { ...base, assistantMessages }
      }
      const [nextRunId, ...remainingRunIds] = base.queuedRunIds
      if (nextRunId) {
        return {
          ...base,
          assistantMessages,
          currentRunId: nextRunId,
          queuedRunIds: remainingRunIds,
          isRunning: true,
          answer: '',
          toolInvocations: [],
          error: null,
        }
      }
      return { ...base, assistantMessages, isRunning: false, currentRunId: null }
    }

    case 'error': {
      if (event.runId !== base.currentRunId) return base
      const [nextRunId, ...remainingRunIds] = base.queuedRunIds
      const assistantMessages = event.neutral
        ? failRunningInAssistantMessages(base.assistantMessages, event)
        : finishAssistantMessages(base.assistantMessages, event, 'error')
      const toolInvocations = nextRunId
        ? []
        : event.neutral
          ? failRunningInvocations(base.toolInvocations)
          : base.toolInvocations
      return {
        ...base,
        assistantMessages,
        currentRunId: nextRunId ?? null,
        queuedRunIds: remainingRunIds,
        isRunning: nextRunId !== undefined,
        answer: nextRunId ? '' : base.answer,
        toolInvocations,
        error: event.neutral ? null : (event.code ?? 'error'),
      }
    }

    case 'interaction_required': {
      if (!event.interaction) return base
      // De-dup: a re-broadcast of an already-pending request keeps one entry.
      if (base.pendingInteractions.some((it) => it.requestId === event.interaction!.requestId))
        return base
      return {
        ...resumeInFlightRun(base, event.runId),
        pendingInteractions: [
          ...base.pendingInteractions,
          {
            requestId: event.interaction.requestId,
            runId: event.runId,
            kind: event.interaction.kind,
            takeoverPrincipal: event.interaction.takeoverPrincipal,
            payload: event.interaction.payload,
          },
        ],
      }
    }

    case 'interaction_resolved': {
      if (!event.interactionResolved) return base
      const { requestId } = event.interactionResolved
      if (!base.pendingInteractions.some((it) => it.requestId === requestId)) return base
      return {
        ...base,
        pendingInteractions: base.pendingInteractions.filter((it) => it.requestId !== requestId),
      }
    }

    case 'runtime_state': {
      if (!event.runtimeState) return base
      return {
        ...base,
        runtimeState: {
          model: event.runtimeState.model,
          permissionMode: event.runtimeState.permissionMode,
          availablePermissionModes: event.runtimeState.availablePermissionModes ?? [],
          availableModels: event.runtimeState.availableModels ?? [],
        },
      }
    }

    default:
      return base
  }
}
