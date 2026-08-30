// Preview session transport (contract §3): the browser-facing edge of the App
// container runtime's 3-hop SSE (browser ↔ Console API ↔ Node Agent ↔ Runner).
//
// Why this is hand-written and NOT the generated `consoleClient`:
//   1. `grep -rn "preview/sessions" packages/contracts/generated/` is empty —
//      these endpoints are not in the generated contract (they were registered
//      with flask_restx and the OpenAPI regen is blocked locally by a missing
//      libmagic; see the Task 12 leftover). The generated client physically
//      cannot call them.
//   2. `service/base.ts`'s get/post carry a documented exception for
//      "endpoints whose generated contract is missing or too loose, and for
//      non-console flows such as streaming, upload".
//   3. SSE is an established generated-client exception already (ssePost /
//      sseGeneratorPost are both hand-written).
//
// EXIT CONDITION (deletion-safety): once the OpenAPI contract is generated,
// list/get/stop/create/upload move to `consoleClient`; only `streamMessage`
// (SSE) stays hand-written. The SSE reader mirrors `sseGeneratorPost`.

import type { ProjectedToolEvent } from './session-command-state'
import type { SessionStreamEvent } from './session-stream-adapter'
import Cookies from 'js-cookie'
import { API_PREFIX, CSRF_COOKIE_NAME, CSRF_HEADER_NAME } from '@/config'
// oxlint-disable-next-line no-restricted-imports
import { get, post } from '@/service/base'
import { parseSessionEvent } from './session-stream-adapter'

export type PreviewFileRef = {
  path: string
  name: string
}

export type SessionSummary = {
  session_id: string
  // Populated by the node's list projection: a human title (may be empty) and
  // the last-activity epoch millis used for time grouping. Kept optional so a
  // partial/legacy payload still satisfies the type.
  title?: string
  updated_at?: number
  // The node's session projection shape is finalized in Task 14; keep this
  // loose so the list survives partial/added fields.
  [key: string]: unknown
}

export type ProjectedMessage = {
  role?: string
  content?: string
  tool_events?: ProjectedToolEvent[]
  run_id?: string | null
  [key: string]: unknown
}

export type StreamMessageArgs = {
  agentId: string
  sessionId: string
  body: {
    client_message_id: string
    text: string
    files: PreviewFileRef[]
  }
  onEvent: (event: SessionStreamEvent) => void
  onError: (code: string, httpStatus?: number) => void
  onDone: () => void
}

export type StreamHandle = {
  abort: () => void
}

export type SessionTransport = {
  streamMessage: (args: StreamMessageArgs) => StreamHandle
  createSession: (agentId: string) => Promise<{ sessionId: string }>
  listSessions: (agentId: string) => Promise<SessionSummary[]>
  getSession: (
    agentId: string,
    sessionId: string,
  ) => Promise<{ instanceStatus: string; messages: ProjectedMessage[] }>
  stop: (agentId: string, sessionId: string, clientMessageId: string) => Promise<void>
  uploadFile: (agentId: string, file: File) => Promise<PreviewFileRef>
}

const UNAVAILABLE = 'unavailable'
const STREAM_READ_ERROR = 'stream_read_error'
// Domain fault codes the backend surfaces on a 409 (contract §3.3).
const INSTANCE_FAULT_CODES = new Set(['app_instance_unavailable', 'app_instance_maintenance'])

function basePath(agentId: string): string {
  return `agent/${agentId}/preview/sessions`
}

function isAbortError(error: unknown): boolean {
  return error instanceof Error && error.name === 'AbortError'
}

/**
 * Send a message and stream the Runner SSE back, one flattened event at a time.
 * Mirrors `sseGeneratorPost`'s cookie-auth + CSRF + abort + line-buffer reader,
 * but decodes with the App-runtime event vocabulary via `parseSessionEvent`.
 */
function streamMessage({
  agentId,
  sessionId,
  body,
  onEvent,
  onError,
  onDone,
}: StreamMessageArgs): StreamHandle {
  const abortController = new AbortController()

  const url = `${API_PREFIX}/${basePath(agentId)}/${sessionId}/messages`
  const options: RequestInit = {
    method: 'POST',
    mode: 'cors',
    credentials: 'include',
    redirect: 'follow',
    signal: abortController.signal,
    headers: new Headers({
      [CSRF_HEADER_NAME]: Cookies.get(CSRF_COOKIE_NAME())! || '',
      'Content-Type': 'application/json',
    }),
    body: JSON.stringify(body),
  }

  const fail = (error: unknown) => {
    // Aborts are intentional (stop / leaving the page) — never surface them.
    if (isAbortError(error)) return
    onError(STREAM_READ_ERROR)
  }

  globalThis
    .fetch(url, options)
    .then((res) => {
      if (!/^[23]\d{2}$/.test(String(res.status))) {
        res
          .json()
          .then((data: { code?: string }) => {
            const code = typeof data?.code === 'string' ? data.code : undefined
            if (res.status === 409 && code && INSTANCE_FAULT_CODES.has(code)) onError(code, 409)
            else onError(UNAVAILABLE, res.status)
          })
          .catch(() => onError(UNAVAILABLE, res.status))
        return
      }

      const reader = res.body?.getReader()
      const decoder = new TextDecoder('utf-8')
      let buffer = ''
      const read = () => {
        reader
          ?.read()
          .then(({ done, value }) => {
            if (done) {
              onDone()
              return
            }
            buffer += decoder.decode(value, { stream: true })
            const lines = buffer.split('\n')
            // Process every complete line; keep the trailing partial buffered.
            lines.slice(0, -1).forEach((line) => {
              const event = parseSessionEvent(line)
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

async function createSession(agentId: string): Promise<{ sessionId: string }> {
  const data = await post<{ session_id: string }>(basePath(agentId))
  return { sessionId: data.session_id }
}

async function listSessions(agentId: string): Promise<SessionSummary[]> {
  const data = await get<SessionSummary[]>(basePath(agentId))
  return Array.isArray(data) ? data : []
}

async function getSession(
  agentId: string,
  sessionId: string,
): Promise<{ instanceStatus: string; messages: ProjectedMessage[] }> {
  const data = await get<{ instance_status?: string; messages?: ProjectedMessage[] }>(
    `${basePath(agentId)}/${sessionId}`,
  )
  return {
    instanceStatus: typeof data?.instance_status === 'string' ? data.instance_status : UNAVAILABLE,
    messages: Array.isArray(data?.messages) ? data.messages : [],
  }
}

async function stop(agentId: string, sessionId: string, clientMessageId: string): Promise<void> {
  await post(`${basePath(agentId)}/${sessionId}/stop`, {
    body: { client_message_id: clientMessageId },
  })
}

async function uploadFile(agentId: string, file: File): Promise<PreviewFileRef> {
  const form = new FormData()
  form.append('file', file)
  const url = `${API_PREFIX}/${basePath(agentId)}/files`
  const res = await globalThis.fetch(url, {
    method: 'POST',
    mode: 'cors',
    credentials: 'include',
    redirect: 'follow',
    headers: new Headers({
      [CSRF_HEADER_NAME]: Cookies.get(CSRF_COOKIE_NAME())! || '',
    }),
    body: form,
  })
  if (!/^[23]\d{2}$/.test(String(res.status))) throw new Error(`upload failed: ${res.status}`)
  return res.json()
}

export const previewSessionTransport: SessionTransport = {
  streamMessage,
  createSession,
  listSessions,
  getSession,
  stop,
  uploadFile,
}
