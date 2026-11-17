import { beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  json: vi.fn(async (..._args: unknown[]) => ({})),
  raw: vi.fn(async (..._args: unknown[]) => ({ body: null })),
  blob: vi.fn(async (..._args: unknown[]) => new Blob()),
}))

vi.mock('@/service/agent-session', () => ({
  agentSessionJsonRequest: mocks.json,
  agentSessionRawRequest: mocks.raw,
  agentSessionBlobRequest: mocks.blob,
  AgentSessionRequestError: class AgentSessionRequestError extends Error {
    code: string
    status: number
    constructor(data: { code: string; message?: string; status: number }) {
      super(data.message ?? data.code)
      this.name = 'AgentSessionRequestError'
      this.code = data.code
      this.status = data.status
    }
  },
}))

vi.mock('@/service/webapp-auth', () => ({
  getWebAppPassport: vi.fn(() => 'passport-x'),
}))

import { createPreviewSessionTransport } from '../session-transport'

function noopCallbacks() {
  return { onEvent: vi.fn(), onOpen: vi.fn(), onError: vi.fn(), onDone: vi.fn() }
}

describe('createPreviewSessionTransport', () => {
  beforeEach(() => {
    mocks.json.mockClear()
    mocks.raw.mockClear()
    mocks.blob.mockClear()
    mocks.raw.mockResolvedValue({ body: null })
  })

  it('subscribes to app-events at the agent preview level (not under a session)', () => {
    const transport = createPreviewSessionTransport('ag-1')
    const handle = transport.subscribeAppEvents(noopCallbacks())

    expect(mocks.raw).toHaveBeenCalledWith('console', 'agent/ag-1/preview/app-events', {
      method: 'GET',
      signal: expect.any(AbortSignal),
      headers: undefined,
    })
    handle.abort()
  })
})
