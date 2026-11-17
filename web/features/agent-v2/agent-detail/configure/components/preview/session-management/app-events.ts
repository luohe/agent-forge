// AppEventBus frontend transport (TRD §3.1): the app-scoped invalidation SSE.
//
// The channel carries pure "something changed behind you — re-derive your view"
// notifications and nothing else. There is deliberately **no `state` field** on
// the envelope (D3): the single source of truth for `run_status`/`unread` stays
// the catalog, so a consumer must re-fetch rather than read a value out of an
// event. The only v1 producer is the `has_active_run` flip (阶段 B); the first
// consumer is the session-catalog re-fetch (阶段 C/E).
//
// This is app-scoped, NOT session-scoped: unlike the per-session message stream
// in `session-transport.ts`, switching the active session must NOT close/reopen
// this channel (the consumer mounts it at the agent-panel level, above the
// session hook).

import {
  agentSessionRawRequest,
  AgentSessionRequestError,
  type AgentSessionSurface,
} from '@/service/agent-session'

export type AppRuntimeEventType = 'session_run_state_changed'
export type AppRuntimeRole = 'preview' | 'published'

// Envelope v1 (契约 §3 / PRD §4.2). `seq` is monotonic only within the current
// Runner process generation — cross-reconnect dedup keys off
// `(session_id, type, ts)`, never `seq` (D6).
export type AppRuntimeEvent = {
  v: 1
  type: AppRuntimeEventType
  app_id: string
  tenant_id?: string | null
  role: AppRuntimeRole
  session_id?: string | null
  seq: number
  ts: string
}

export type AppEventStreamHandle = {
  abort: () => void
}

export type SubscribeAppEventsArgs = {
  onEvent: (event: AppRuntimeEvent) => void
  // Fired once the response has resolved and a readable body is available —
  // i.e. the stream is open. The hook maps the first open to `connected` and
  // every subsequent (re)open to `reconnected`.
  onOpen: () => void
  onError: (code: string, httpStatus?: number) => void
  onDone: () => void
}

const STREAM_READ_ERROR = 'stream_read_error'

function isAbortError(error: unknown): boolean {
  return error instanceof Error && error.name === 'AbortError'
}

// Decode one SSE line into an `AppRuntimeEvent`. The backend sends Dify's
// single-line `data: {json}` frames plus `: ping` comments (no `event:` line),
// mirroring `parseSessionEvent`. Returns `null` for comments, blanks, malformed
// JSON, and any frame that is not a v1 `session_run_state_changed` envelope
// (the topics filter is applied here so the hook never sees irrelevant frames).
export function parseAppRuntimeEvent(line: string): AppRuntimeEvent | null {
  const trimmed = line.trim()
  if (!trimmed) return null
  if (trimmed.startsWith(':')) return null
  const jsonText = trimmed.startsWith('data:')
    ? trimmed.slice('data:'.length).trim()
    : trimmed // tolerate a bare JSON line (same leniency as parseSessionEvent)

  let payload: unknown
  try {
    payload = JSON.parse(jsonText)
  } catch {
    return null
  }
  if (typeof payload !== 'object' || payload === null) return null
  const record = payload as Record<string, unknown>

  if (record.v !== 1) return null
  if (record.type !== 'session_run_state_changed') return null
  if (record.role !== 'preview' && record.role !== 'published') return null
  if (typeof record.app_id !== 'string') return null
  if (typeof record.seq !== 'number') return null
  if (typeof record.ts !== 'string') return null

  return {
    v: 1,
    type: 'session_run_state_changed',
    app_id: record.app_id,
    tenant_id: typeof record.tenant_id === 'string' ? record.tenant_id : null,
    role: record.role,
    session_id: typeof record.session_id === 'string' ? record.session_id : null,
    seq: record.seq,
    ts: record.ts,
  }
}

/**
 * Subscribe to one app-events stream. Mirrors `readSessionEventStream` (the
 * per-session SSE reader) plus an `onOpen` signal, swapping the parser for
 * `parseAppRuntimeEvent`. Surface + path + auth are supplied by the caller, so
 * Preview (CSRF cookie) and Published (web-app bearer + passport) reuse the
 * exact same stream decoding.
 */
export function subscribeAppEvents(
  surface: AgentSessionSurface,
  path: string,
  { onEvent, onOpen, onError, onDone }: SubscribeAppEventsArgs,
  headers?: HeadersInit,
): AppEventStreamHandle {
  const abortController = new AbortController()

  const fail = (error: unknown) => {
    if (abortController.signal.aborted || isAbortError(error)) return
    if (error instanceof AgentSessionRequestError) {
      onError(error.code, error.status)
      return
    }
    onError(STREAM_READ_ERROR)
  }

  agentSessionRawRequest(surface, path, {
    method: 'GET',
    signal: abortController.signal,
    headers,
  })
    .then((res) => {
      if (abortController.signal.aborted) return
      const reader = res.body?.getReader()
      if (!reader) {
        onDone()
        return
      }
      onOpen()
      const decoder = new TextDecoder('utf-8')
      let buffer = ''
      const read = () => {
        reader
          .read()
          .then(({ done, value }) => {
            if (abortController.signal.aborted) return
            if (done) {
              onDone()
              return
            }
            buffer += decoder.decode(value, { stream: true })
            const lines = buffer.split('\n')
            lines.slice(0, -1).forEach((line) => {
              const event = parseAppRuntimeEvent(line)
              if (event) onEvent(event)
            })
            buffer = lines[lines.length - 1] || ''
            read()
          })
          .catch(fail)
      }
      read()
    })
    .catch(fail)

  return { abort: () => abortController.abort() }
}
