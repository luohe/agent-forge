// oxlint-disable-next-line no-restricted-imports -- This adapter is the public boundary for raw session responses.
import { request } from './base'

export type AgentSessionSurface = 'console' | 'published'

type AgentSessionRequestOptions = Omit<RequestInit, 'body'> & {
  params?: Record<string, unknown>
  body?: BodyInit | Record<string, unknown> | null
}

type SessionErrorResponse = {
  code?: unknown
  message?: unknown
  error?: unknown
  status?: unknown
}

export type AgentSessionErrorData = {
  code: string
  message: string
  status: number
}

export class AgentSessionRequestError extends Error {
  readonly code: string
  readonly status: number

  constructor({ code, message, status }: AgentSessionErrorData) {
    super(message)
    this.name = 'AgentSessionRequestError'
    this.code = code
    this.status = status
  }
}

const isResponse = (value: unknown): value is Response =>
  typeof Response !== 'undefined' && value instanceof Response

async function toRequestError(response: Response): Promise<AgentSessionRequestError> {
  const fallback = response.statusText || `Request failed with status ${response.status}`
  let data: SessionErrorResponse = {}
  try {
    data = (await response.clone().json()) as SessionErrorResponse
  } catch {}
  return new AgentSessionRequestError({
    code: typeof data.code === 'string' ? data.code : 'request_failed',
    message:
      typeof data.message === 'string'
        ? data.message
        : typeof data.error === 'string'
          ? data.error
          : fallback,
    status: typeof data.status === 'number' ? data.status : response.status,
  })
}

export async function agentSessionRawRequest(
  surface: AgentSessionSurface,
  path: string,
  options: AgentSessionRequestOptions = {},
): Promise<Response> {
  try {
    return await request<Response>(path, options, {
      isPublicAPI: surface === 'published',
      needAllResponseContent: true,
      bodyStringify: false,
      deleteContentType: options.body instanceof FormData,
      silent: true,
    })
  } catch (error) {
    if (isResponse(error)) throw await toRequestError(error)
    throw error
  }
}

export async function agentSessionJsonRequest<T>(
  surface: AgentSessionSurface,
  path: string,
  options: AgentSessionRequestOptions = {},
): Promise<T> {
  const response = await agentSessionRawRequest(surface, path, options)
  try {
    return (await response.json()) as T
  } catch {
    throw new AgentSessionRequestError({
      code: 'invalid_response',
      message: 'The server returned an invalid JSON response.',
      status: response.status,
    })
  }
}

export async function agentSessionBlobRequest(
  surface: AgentSessionSurface,
  path: string,
  options: AgentSessionRequestOptions = {},
): Promise<Blob> {
  const response = await agentSessionRawRequest(surface, path, options)
  return response.blob()
}
