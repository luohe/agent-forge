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

export type SessionState = {
  sessionId: string | null
  sdkSessionId: string | null
  currentRunId: string | null
  isRunning: boolean
  answer: string
  error: string | null
  lastSequence: number
}

export function createInitialSessionState(): SessionState {
  return {
    sessionId: null,
    sdkSessionId: null,
    currentRunId: null,
    isRunning: false,
    answer: '',
    error: null,
    lastSequence: -1,
  }
}

export function reduceSessionState(state: SessionState, event: SessionStreamEvent): SessionState {
  // Monotonic de-dup / stale filter: keep the same reference so consumers can
  // bail out of a re-render.
  if (event.sequence <= state.lastSequence) return state

  const base: SessionState = {
    ...state,
    lastSequence: event.sequence,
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
        error: null,
      }

    case 'message': {
      // Ignore late output from a run other than the active one.
      if (event.runId !== base.currentRunId) return base
      return { ...base, answer: base.answer + (event.answer ?? '') }
    }

    case 'agent_thought':
      // Tool events do not change the answer text; the UI reads them off the
      // event stream separately. State only advances the sequence.
      return base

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
