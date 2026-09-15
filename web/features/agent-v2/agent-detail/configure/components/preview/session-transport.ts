// Preview session transport (contract §3): the browser-facing edge of the App
// container runtime's 3-hop SSE (browser ↔ Console API ↔ Node Agent ↔ Runner).
//
// Why this is hand-written and NOT the generated `consoleClient`:
//   1. The events endpoint is a long-lived SSE stream. The OpenAPI contract now
//      carries `/agent/{agent_id}/preview/sessions/{session_id}/events`, but the
//      generated client cannot drive a streamed body — it decodes a single JSON
//      response — so the stream reader stays hand-written regardless.
//   2. `service/base.ts`'s get/post carry a documented exception for
//      "endpoints whose generated contract is missing or too loose, and for
//      non-console flows such as streaming, upload".
//   3. SSE is an established generated-client exception already (ssePost /
//      sseGeneratorPost are both hand-written).
//
// EXIT CONDITION (deletion-safety): once the OpenAPI contract is generated,
// list/get/stop/create/upload move to `consoleClient`; only `streamMessage`
// (SSE) stays hand-written. The SSE reader mirrors `sseGeneratorPost`.

import type { UploadedAttachment } from './attachments/types'
import type { ProjectedToolEvent } from './session-command-state'
import type { SessionStreamEvent } from './session-stream-adapter'
import Cookies from 'js-cookie'
import {
  API_PREFIX,
  CSRF_COOKIE_NAME,
  CSRF_HEADER_NAME,
  PASSPORT_HEADER_NAME,
  PUBLIC_API_PREFIX,
  WEB_APP_SHARE_CODE_HEADER_NAME,
} from '@/config'
// oxlint-disable-next-line no-restricted-imports
import { get, post } from '@/service/base'
import { getWebAppAccessToken, getWebAppPassport } from '@/service/webapp-auth'
import { parseSessionEvent } from './session-stream-adapter'

export type PreviewFileRef = {
  path: string
  name: string
}

export type AttachmentContentRef = {
  sessionId: string
  messageId: string
  blockIndex: number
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
  attachments?: Array<{
    block_index: number
    kind: 'image' | 'document'
    name: string
    original_name?: string | null
    media_type: string
    size: number
    width?: number | null
    height?: number | null
    previewable: boolean
    downloadable: boolean
  }>
  run_id?: string | null
  [key: string]: unknown
}

export type SendMessageArgs = {
  sessionId: string
  body: {
    client_message_id: string
    text: string
    upload_ids: string[]
  }
}

export type SubscribeEventsArgs = {
  sessionId: string
  onEvent: (event: SessionStreamEvent) => void
  onError: (code: string, httpStatus?: number) => void
  onDone: () => void
}

export type StreamHandle = {
  abort: () => void
}

// The session transport interface is intentionally free of any runtime identity
// (agentId / app / share code). Those are construction-time dependencies bound
// once by a transport factory (createPreviewSessionTransport /
// createPublishedSessionTransport) into the base path + auth, so every method
// signature stays the same across surfaces and the session hook is transport-
// agnostic. A caller MUST memoize the factory result — the hook re-subscribes
// its events channel whenever the transport reference changes.
export type SessionTransport = {
  // Inject a message into the session (POST → 200 ack). Events do NOT come back
  // on this call — they arrive on the session-level events channel below.
  sendMessage: (args: SendMessageArgs) => Promise<void>
  // Subscribe to the session's long-lived SSE events channel (all runs +
  // system notices). Returns a handle to abort (leave the session).
  subscribeEvents: (args: SubscribeEventsArgs) => StreamHandle
  createSession: () => Promise<{ sessionId: string }>
  listSessions: () => Promise<SessionSummary[]>
  getSession: (
    sessionId: string,
  ) => Promise<{ instanceStatus: string; messages: ProjectedMessage[] }>
  stop: (sessionId: string, clientMessageId: string) => Promise<void>
  // Answer a pending HITL interaction (allow/deny/answers). Routed by requestId
  // to the runtime's InteractionBroker; only the current takeover holder is
  // accepted (a 409 approval_authority_transferred surfaces as ControlError).
  respondInteraction: (
    sessionId: string,
    requestId: string,
    body: ResolveInteractionBody,
  ) => Promise<void>
  // Switch the session's permission mode / model (control commands, §4.2/§4.3).
  setPermissionMode: (sessionId: string, mode: string, clientRequestId: string) => Promise<void>
  setModel: (sessionId: string, model: string | null, clientRequestId: string) => Promise<void>
  uploadFile: (file: File) => Promise<PreviewFileRef>
  uploadAttachment?: (file: File, signal?: AbortSignal) => Promise<UploadedAttachment>
  getAttachmentContent?: (ref: AttachmentContentRef, download?: boolean) => Promise<Blob>
}

export type ResolveInteractionBody = {
  kind: 'tool_permission' | 'ask_question' | 'exit_plan'
  behavior: 'allow' | 'deny'
  updated_input?: Record<string, unknown> | null
  permission_mode?: 'default' | 'acceptEdits'
  message?: string
  interrupt?: boolean
}

const UNAVAILABLE = 'unavailable'
const STREAM_READ_ERROR = 'stream_read_error'
// Domain fault codes the backend surfaces on a 409 (contract §3.3). Includes
// `app_instance_initializing`: a serviceable session whose container was lost
// mid-session heals into a rebuild and answers 409 initializing — the hook must
// see that code (to re-arm the probe), not have it collapsed to `unavailable`.
const INSTANCE_FAULT_CODES = new Set([
  'app_instance_unavailable',
  'app_instance_maintenance',
  'app_instance_initializing',
])

function isAbortError(error: unknown): boolean {
  return error instanceof Error && error.name === 'AbortError'
}

// A send that failed with a domain fault carries the code so the hook can map
// it to an instance status (unavailable / maintenance / initializing).
export class SendMessageError extends Error {
  readonly code: string
  readonly httpStatus?: number
  constructor(code: string, httpStatus?: number) {
    super(code)
    this.name = 'SendMessageError'
    this.code = code
    this.httpStatus = httpStatus
  }
}

export class SessionCommandError extends Error {
  readonly code: string
  readonly httpStatus: number
  constructor(code: string, httpStatus: number) {
    super(code)
    this.name = 'SessionCommandError'
    this.code = code
    this.httpStatus = httpStatus
  }
}

async function assertPublishedCommandSucceeded(response: Response): Promise<void> {
  if (/^[23]\d{2}$/.test(String(response.status))) return
  const data = (await response.json().catch(() => ({}))) as { code?: unknown }
  const code = typeof data.code === 'string' ? data.code : UNAVAILABLE
  throw new SessionCommandError(code, response.status)
}

/**
 * Build the Preview session transport for one agent. The Console CSRF-cookie
 * auth and the agent-scoped base path (`agent/<id>/preview/sessions`, on the
 * Console API prefix) are bound here once, so the returned transport carries no
 * agentId in any method signature.
 */
export function createPreviewSessionTransport(agentId: string): SessionTransport {
  const basePath = `agent/${agentId}/preview/sessions`

  async function sendMessage({ sessionId, body }: SendMessageArgs): Promise<void> {
    const url = `${API_PREFIX}/${basePath}/${sessionId}/messages`
    const res = await globalThis.fetch(url, {
      method: 'POST',
      mode: 'cors',
      credentials: 'include',
      redirect: 'follow',
      headers: new Headers({
        [CSRF_HEADER_NAME]: Cookies.get(CSRF_COOKIE_NAME())! || '',
        'Content-Type': 'application/json',
      }),
      body: JSON.stringify(body),
    })
    if (/^[23]\d{2}$/.test(String(res.status))) return
    const data = (await res.json().catch(() => ({}))) as { code?: string }
    const code = typeof data?.code === 'string' ? data.code : undefined
    if (res.status === 409 && code && INSTANCE_FAULT_CODES.has(code))
      throw new SendMessageError(code, 409)
    throw new SendMessageError(UNAVAILABLE, res.status)
  }

  function subscribeEvents({
    sessionId,
    onEvent,
    onError,
    onDone,
  }: SubscribeEventsArgs): StreamHandle {
    const abortController = new AbortController()

    const url = `${API_PREFIX}/${basePath}/${sessionId}/events`
    const options: RequestInit = {
      method: 'GET',
      mode: 'cors',
      credentials: 'include',
      redirect: 'follow',
      signal: abortController.signal,
      headers: new Headers({
        [CSRF_HEADER_NAME]: Cookies.get(CSRF_COOKIE_NAME())! || '',
      }),
    }

    readSessionEventStream(url, options, { onEvent, onError, onDone })

    return { abort: () => abortController.abort() }
  }

  async function createSession(): Promise<{ sessionId: string }> {
    const data = await post<{ session_id: string }>(basePath)
    return { sessionId: data.session_id }
  }

  async function listSessions(): Promise<SessionSummary[]> {
    const data = await get<SessionSummary[]>(basePath)
    return Array.isArray(data) ? data : []
  }

  async function getSession(
    sessionId: string,
  ): Promise<{ instanceStatus: string; messages: ProjectedMessage[] }> {
    const data = await get<{ instance_status?: string; messages?: ProjectedMessage[] }>(
      `${basePath}/${sessionId}`,
    )
    return {
      instanceStatus:
        typeof data?.instance_status === 'string' ? data.instance_status : UNAVAILABLE,
      messages: Array.isArray(data?.messages) ? data.messages : [],
    }
  }

  async function stop(sessionId: string, clientMessageId: string): Promise<void> {
    await post(`${basePath}/${sessionId}/stop`, {
      body: { client_message_id: clientMessageId },
    })
  }

  async function respondInteraction(
    sessionId: string,
    requestId: string,
    body: ResolveInteractionBody,
  ): Promise<void> {
    await post(`${basePath}/${sessionId}/interactions/${requestId}/resolve`, { body })
  }

  async function setPermissionMode(
    sessionId: string,
    mode: string,
    clientRequestId: string,
  ): Promise<void> {
    await post(`${basePath}/${sessionId}/runtime/permission-mode`, {
      body: { client_request_id: clientRequestId, mode },
    })
  }

  async function setModel(
    sessionId: string,
    model: string | null,
    clientRequestId: string,
  ): Promise<void> {
    await post(`${basePath}/${sessionId}/runtime/model`, {
      body: { client_request_id: clientRequestId, model },
    })
  }

  async function uploadAttachment(file: File, signal?: AbortSignal): Promise<UploadedAttachment> {
    const form = new FormData()
    form.append('file', file)
    const res = await globalThis.fetch(
      `${API_PREFIX}/agent/${agentId}/preview/attachments/uploads`,
      {
        method: 'POST',
        credentials: 'include',
        headers: new Headers({ [CSRF_HEADER_NAME]: Cookies.get(CSRF_COOKIE_NAME())! || '' }),
        body: form,
        signal,
      },
    )
    if (!/^[23]\d{2}$/.test(String(res.status))) throw new Error(`upload failed: ${res.status}`)
    const data = await res.json()
    return {
      uploadId: data.upload_id,
      name: data.name,
      mediaType: data.media_type,
      size: data.size,
      width: data.width ?? null,
      height: data.height ?? null,
      expiresAt: data.expires_at,
    }
  }

  async function getAttachmentContent(ref: AttachmentContentRef, download = false): Promise<Blob> {
    const query = download ? '?download=true' : ''
    const url = `${API_PREFIX}/${basePath}/${ref.sessionId}/messages/${ref.messageId}/attachments/${ref.blockIndex}/content${query}`
    const res = await globalThis.fetch(url, {
      credentials: 'include',
      headers: new Headers({ [CSRF_HEADER_NAME]: Cookies.get(CSRF_COOKIE_NAME())! || '' }),
    })
    if (!res.ok) throw new Error(`attachment download failed: ${res.status}`)
    return res.blob()
  }

  async function uploadFile(file: File): Promise<PreviewFileRef> {
    const form = new FormData()
    form.append('file', file)
    const url = `${API_PREFIX}/${basePath}/files`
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

  return {
    sendMessage,
    subscribeEvents,
    createSession,
    listSessions,
    getSession,
    stop,
    respondInteraction,
    setPermissionMode,
    setModel,
    uploadFile,
    uploadAttachment,
    getAttachmentContent,
  }
}

// Shared SSE reader for a session events channel: mirrors `sseGeneratorPost`'s
// abort + line-buffer reader, decoding with `parseSessionEvent`. Auth and URL
// are supplied by the caller (surface-specific), so Preview (CSRF cookie) and
// Published (web-app bearer + passport) reuse the exact same stream decoding.
function readSessionEventStream(
  url: string,
  options: RequestInit,
  { onEvent, onError, onDone }: Pick<SubscribeEventsArgs, 'onEvent' | 'onError' | 'onDone'>,
): void {
  const fail = (error: unknown) => {
    // Aborts are intentional (leaving the session) — never surface them.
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
}

// Web-app auth for the Published surface: the shared runtime's published web API
// authenticates the end user by the same triple the rest of the web app sends —
// a bearer access token, the per-share passport, and the share code header. The
// backend derives the app (and its tenant) from these; the client never carries
// an agentId. Bound once into the published transport's headers.
function publishedAuthHeaders(shareCode: string, extra?: Record<string, string>): Headers {
  const headers = new Headers(extra)
  const accessToken = getWebAppAccessToken()
  if (accessToken) headers.set('Authorization', `Bearer ${accessToken}`)
  if (shareCode) {
    headers.set(WEB_APP_SHARE_CODE_HEADER_NAME, shareCode)
    headers.set(PASSPORT_HEADER_NAME, getWebAppPassport(shareCode))
  }
  return headers
}

async function publishedJson<T>(url: string, init: RequestInit, fallback: T): Promise<T> {
  const res = await globalThis.fetch(url, init)
  if (!/^[23]\d{2}$/.test(String(res.status))) throw new SendMessageError(UNAVAILABLE, res.status)
  return (await res.json().catch(() => fallback)) as T
}

/**
 * Build the Published session transport for one shared web-app. The web-app auth
 * triple (bearer + passport + share-code header) and the token-scoped base path
 * (`agent/sessions`, on the PUBLIC API prefix) are bound here once; the backend
 * derives the app + tenant from the auth, so no agentId appears in any method.
 * The interface is identical to Preview's, so the session hook is unchanged.
 */
export function createPublishedSessionTransport(shareCode: string): SessionTransport {
  const basePath = `${PUBLIC_API_PREFIX}/agent/sessions`

  async function sendMessage({ sessionId, body }: SendMessageArgs): Promise<void> {
    // Published attachments are not wired yet, and the published payload rejects
    // unknown fields (extra="forbid"). Send only the fields the published
    // endpoint accepts — the shared `files` field is preview-only for now.
    const res = await globalThis.fetch(`${basePath}/${sessionId}/messages`, {
      method: 'POST',
      mode: 'cors',
      credentials: 'include',
      redirect: 'follow',
      headers: publishedAuthHeaders(shareCode, { 'Content-Type': 'application/json' }),
      body: JSON.stringify({
        client_message_id: body.client_message_id,
        text: body.text,
        upload_ids: body.upload_ids,
      }),
    })
    if (/^[23]\d{2}$/.test(String(res.status))) return
    const data = (await res.json().catch(() => ({}))) as { code?: string }
    const code = typeof data?.code === 'string' ? data.code : undefined
    if (res.status === 409 && code && INSTANCE_FAULT_CODES.has(code))
      throw new SendMessageError(code, 409)
    throw new SendMessageError(UNAVAILABLE, res.status)
  }

  function subscribeEvents({
    sessionId,
    onEvent,
    onError,
    onDone,
  }: SubscribeEventsArgs): StreamHandle {
    const abortController = new AbortController()
    const options: RequestInit = {
      method: 'GET',
      mode: 'cors',
      credentials: 'include',
      redirect: 'follow',
      signal: abortController.signal,
      headers: publishedAuthHeaders(shareCode),
    }
    readSessionEventStream(`${basePath}/${sessionId}/events`, options, { onEvent, onError, onDone })
    return { abort: () => abortController.abort() }
  }

  async function createSession(): Promise<{ sessionId: string }> {
    const data = await publishedJson<{ session_id?: string }>(
      basePath,
      {
        method: 'POST',
        mode: 'cors',
        credentials: 'include',
        redirect: 'follow',
        headers: publishedAuthHeaders(shareCode, { 'Content-Type': 'application/json' }),
      },
      {},
    )
    return { sessionId: typeof data.session_id === 'string' ? data.session_id : '' }
  }

  async function listSessions(): Promise<SessionSummary[]> {
    const data = await publishedJson<SessionSummary[]>(
      basePath,
      {
        method: 'GET',
        mode: 'cors',
        credentials: 'include',
        redirect: 'follow',
        headers: publishedAuthHeaders(shareCode),
      },
      [],
    )
    return Array.isArray(data) ? data : []
  }

  async function getSession(
    sessionId: string,
  ): Promise<{ instanceStatus: string; messages: ProjectedMessage[] }> {
    const data = await publishedJson<{ instance_status?: string; messages?: ProjectedMessage[] }>(
      `${basePath}/${sessionId}`,
      {
        method: 'GET',
        mode: 'cors',
        credentials: 'include',
        redirect: 'follow',
        headers: publishedAuthHeaders(shareCode),
      },
      {},
    )
    return {
      instanceStatus:
        typeof data?.instance_status === 'string' ? data.instance_status : UNAVAILABLE,
      messages: Array.isArray(data?.messages) ? data.messages : [],
    }
  }

  async function stop(sessionId: string, clientMessageId: string): Promise<void> {
    await globalThis.fetch(`${basePath}/${sessionId}/stop`, {
      method: 'POST',
      mode: 'cors',
      credentials: 'include',
      redirect: 'follow',
      headers: publishedAuthHeaders(shareCode, { 'Content-Type': 'application/json' }),
      body: JSON.stringify({ client_message_id: clientMessageId }),
    })
  }

  async function respondInteraction(
    sessionId: string,
    requestId: string,
    body: ResolveInteractionBody,
  ): Promise<void> {
    const response = await globalThis.fetch(
      `${basePath}/${sessionId}/interactions/${requestId}/resolve`,
      {
        method: 'POST',
        mode: 'cors',
        credentials: 'include',
        redirect: 'follow',
        headers: publishedAuthHeaders(shareCode, { 'Content-Type': 'application/json' }),
        body: JSON.stringify(body),
      },
    )
    await assertPublishedCommandSucceeded(response)
  }

  async function setPermissionMode(
    sessionId: string,
    mode: string,
    clientRequestId: string,
  ): Promise<void> {
    const response = await globalThis.fetch(`${basePath}/${sessionId}/runtime/permission-mode`, {
      method: 'POST',
      mode: 'cors',
      credentials: 'include',
      redirect: 'follow',
      headers: publishedAuthHeaders(shareCode, { 'Content-Type': 'application/json' }),
      body: JSON.stringify({ client_request_id: clientRequestId, mode }),
    })
    await assertPublishedCommandSucceeded(response)
  }

  async function setModel(
    sessionId: string,
    model: string | null,
    clientRequestId: string,
  ): Promise<void> {
    const response = await globalThis.fetch(`${basePath}/${sessionId}/runtime/model`, {
      method: 'POST',
      mode: 'cors',
      credentials: 'include',
      redirect: 'follow',
      headers: publishedAuthHeaders(shareCode, { 'Content-Type': 'application/json' }),
      body: JSON.stringify({ client_request_id: clientRequestId, model }),
    })
    await assertPublishedCommandSucceeded(response)
  }

  async function uploadFile(): Promise<PreviewFileRef> {
    throw new Error('workspace file upload is not supported for published sessions')
  }

  async function uploadAttachment(file: File, signal?: AbortSignal): Promise<UploadedAttachment> {
    const form = new FormData()
    form.append('file', file)
    const res = await globalThis.fetch(`${PUBLIC_API_PREFIX}/agent/attachments/uploads`, {
      method: 'POST',
      credentials: 'include',
      headers: publishedAuthHeaders(shareCode),
      body: form,
      signal,
    })
    if (!/^[23]\d{2}$/.test(String(res.status))) throw new Error(`upload failed: ${res.status}`)
    const data = await res.json()
    return {
      uploadId: data.upload_id,
      name: data.name,
      mediaType: data.media_type,
      size: data.size,
      width: data.width ?? null,
      height: data.height ?? null,
      expiresAt: data.expires_at,
    }
  }

  async function getAttachmentContent(ref: AttachmentContentRef, download = false): Promise<Blob> {
    const query = download ? '?download=true' : ''
    const url = `${basePath}/${ref.sessionId}/messages/${ref.messageId}/attachments/${ref.blockIndex}/content${query}`
    const res = await globalThis.fetch(url, {
      credentials: 'include',
      headers: publishedAuthHeaders(shareCode),
    })
    if (!res.ok) throw new Error(`attachment download failed: ${res.status}`)
    return res.blob()
  }

  return {
    sendMessage,
    subscribeEvents,
    createSession,
    listSessions,
    getSession,
    stop,
    respondInteraction,
    setPermissionMode,
    setModel,
    uploadFile,
    uploadAttachment,
    getAttachmentContent,
  }
}
