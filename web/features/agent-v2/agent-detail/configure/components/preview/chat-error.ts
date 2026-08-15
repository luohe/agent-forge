/**
 * Extracts the error fields from an agent debug SSE `error` event for the shared
 * chat runtime's `onUnhandledEvent` hook.
 *
 * Note on the neutral stop: a user-initiated stop arrives as
 * `{event:"error", status:499, code:"agent_stopped"}`. That is neutralized
 * upstream in `service/base.ts` (the stream parser finishes it cleanly so the
 * partial answer survives with no error toast and no interrupt), so it never
 * reaches this hook. This mapper therefore only shapes genuine failures that
 * fall through to the unhandled-event path.
 */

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

  return {
    conversationId: typeof event.conversation_id === 'string' ? event.conversation_id : undefined,
    messageId: typeof event.message_id === 'string' ? event.message_id : undefined,
    errorMessage: event.message,
    errorCode: typeof event.code === 'string' ? event.code : undefined,
  }
}
