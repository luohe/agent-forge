/**
 * Agent debug SSE error events split into two outcomes for the console:
 *
 * - `agent_stopped` (backend status 499) is a neutral, user-initiated stop, not a
 *   failure. The shared chat runtime keeps the partial answer and re-enables the
 *   input on a clean completion, so we intentionally return `undefined` here to
 *   opt out of the destructive error path (no error toast, no interrupt signal).
 * - Every other `error` event is a real failure and is surfaced as an
 *   UnhandledEventError so the runtime shows the cause and lets the user retry.
 *
 * Only the shared runtime consumes the return value; keeping this a pure function
 * lets us assert the stopped-vs-failed split without driving the whole chat.
 */

export const AGENT_STOPPED_ERROR_CODE = 'agent_stopped'

export type AgentSseErrorOutcome = {
  conversationId?: string
  messageId?: string
  errorMessage: string
  errorCode?: string
}

export function mapAgentSseErrorEvent(
  event: Record<string, unknown>,
): AgentSseErrorOutcome | undefined {
  if (event.event !== 'error' || typeof event.message !== 'string') return undefined

  const errorCode = typeof event.code === 'string' ? event.code : undefined

  // Neutral stop: opt out of the failure path so the partial answer survives.
  if (errorCode === AGENT_STOPPED_ERROR_CODE) return undefined

  return {
    conversationId: typeof event.conversation_id === 'string' ? event.conversation_id : undefined,
    messageId: typeof event.message_id === 'string' ? event.message_id : undefined,
    errorMessage: event.message,
    errorCode,
  }
}
