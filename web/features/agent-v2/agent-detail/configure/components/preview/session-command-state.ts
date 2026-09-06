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
  isError?: boolean
  status: 'running' | 'done' | 'error'
  // Set when this tool call itself ran inside a subagent (its parent Task/Agent
  // tool_use id); undefined/null for a main-agent tool call.
  parentToolUseId?: string | null
  // Subagent activity nested under a Task/Agent tool call.
  childText?: string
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
    return invocation
  })
}

export type SessionState = {
  sessionId: string | null
  sdkSessionId: string | null
  currentRunId: string | null
  isRunning: boolean
  answer: string
  toolInvocations: ToolInvocation[]
  error: string | null
  // Per-run de-dup water marks. Keyed by run_id: each run has its OWN sequence
  // space (the backend's sequence counter resets to 0 when a container is
  // rebuilt on config save, so a session-wide single water mark would wrongly
  // drop the new run's frames — that was bug B-1). A run is de-duped only
  // against its own last-seen sequence.
  runSequences: Record<string, number>
}

export function createInitialSessionState(): SessionState {
  return {
    sessionId: null,
    sdkSessionId: null,
    currentRunId: null,
    isRunning: false,
    answer: '',
    toolInvocations: [],
    error: null,
    runSequences: {},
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
    return [
      ...invocations,
      { toolUseId: tool.toolUseId, name: tool.name, args: tool.input, status: 'running' },
    ]
  }
  // tool_result: pair onto the matching tool_use (backend leaves name empty here).
  let matched = false
  const next = invocations.map((inv) => {
    if (inv.toolUseId !== tool.toolUseId) return inv
    matched = true
    return {
      ...inv,
      result: tool.resultContent,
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
    case 'message_accepted':
      return {
        ...base,
        currentRunId: event.runId,
        isRunning: true,
        answer: '',
        toolInvocations: [],
        error: null,
      }

    case 'message': {
      // Ignore late output from a run other than the active one.
      if (event.runId !== base.currentRunId) return base
      // Subagent text nests under its parent Task/Agent tool call; main-agent
      // text (no parent) accumulates the top-level answer.
      if (event.parentToolUseId)
        return {
          ...base,
          toolInvocations: appendChildText(
            base.toolInvocations,
            event.parentToolUseId,
            event.answer ?? '',
          ),
        }
      return { ...base, answer: base.answer + (event.answer ?? '') }
    }

    case 'agent_thought':
      // Tool events do not change the answer text; they fold into the tool
      // invocation list, which the UI renders alongside the streaming answer.
      // A subagent's tool events nest under their parent (event.parentToolUseId).
      if (!event.tool) return base
      return {
        ...base,
        toolInvocations: reduceToolEvent(base.toolInvocations, event.tool, event.parentToolUseId),
      }

    case 'message_end':
      // End the current run; the session content is retained.
      if (event.runId !== base.currentRunId) return base
      return { ...base, isRunning: false, currentRunId: null }

    case 'error':
      // Neutral terminal (agent_stopped) is a clean stop; a real error surfaces.
      return {
        ...base,
        isRunning: false,
        currentRunId: null,
        error: event.neutral ? null : (event.code ?? 'error'),
      }

    default:
      return base
  }
}
