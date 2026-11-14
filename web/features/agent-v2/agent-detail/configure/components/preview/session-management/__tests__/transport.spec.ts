import { beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  json: vi.fn(async (..._args: unknown[]) => ({})),
  raw: vi.fn(async (..._args: unknown[]) => ({})),
}))

vi.mock('@/service/agent-session', () => ({
  agentSessionJsonRequest: mocks.json,
  agentSessionRawRequest: mocks.raw,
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

import { AgentSessionRequestError } from '@/service/agent-session'
import {
  catalogQueryString,
  createPreviewSessionManagementTransport,
  createPublishedSessionManagementTransport,
} from '../transport'

describe('catalogQueryString', () => {
  it('omits empty/undefined values', () => {
    expect(catalogQueryString({})).toBe('')
    expect(catalogQueryString({ q: '   ' })).toBe('')
  })

  it('serializes q/status/group_id/unread/limit/cursor in order', () => {
    expect(
      catalogQueryString({
        q: ' hi ',
        status: 'active',
        group_id: 'ungrouped',
        unread: false,
        limit: 20,
        cursor: 'c1',
      }),
    ).toBe('?q=hi&status=active&group_id=ungrouped&unread=false&limit=20&cursor=c1')
  })

  it('drops a non-positive limit', () => {
    expect(catalogQueryString({ limit: 0 })).toBe('')
  })
})

describe('createPreviewSessionManagementTransport', () => {
  beforeEach(() => {
    mocks.json.mockClear()
    mocks.raw.mockClear()
    mocks.json.mockResolvedValue({})
    mocks.raw.mockResolvedValue({})
  })

  it('lists the catalog against the preview base path', async () => {
    const transport = createPreviewSessionManagementTransport('ag-1')
    await transport.listCatalog({ status: 'active', group_id: 'ungrouped', q: ' hi ', limit: 20 })
    expect(mocks.json).toHaveBeenCalledWith(
      'console',
      'agent/ag-1/preview/sessions/catalog?q=hi&status=active&group_id=ungrouped&limit=20',
      { headers: {} },
    )
  })

  it('creates a session with POST and no body', async () => {
    const transport = createPreviewSessionManagementTransport('ag-1')
    await transport.createSession()
    expect(mocks.json).toHaveBeenCalledWith('console', 'agent/ag-1/preview/sessions', {
      method: 'POST',
      headers: {},
    })
  })

  it('archives with If-Match revision', async () => {
    const transport = createPreviewSessionManagementTransport('ag-1')
    await transport.archiveSession('s1', '7')
    expect(mocks.json).toHaveBeenCalledWith('console', 'agent/ag-1/preview/sessions/s1/archive', {
      method: 'POST',
      headers: { 'If-Match': '7' },
    })
  })

  it('renames with If-Match and JSON body', async () => {
    const transport = createPreviewSessionManagementTransport('ag-1')
    await transport.renameSession('s1', 'new title', '7')
    expect(mocks.json).toHaveBeenCalledWith('console', 'agent/ag-1/preview/sessions/s1', {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json', 'If-Match': '7' },
      body: JSON.stringify({ title: 'new title' }),
    })
  })

  it('creates a group session against the group path', async () => {
    const transport = createPreviewSessionManagementTransport('ag-1')
    await transport.createGroupSession('g1')
    expect(mocks.json).toHaveBeenCalledWith(
      'console',
      'agent/ag-1/preview/session-groups/g1/sessions',
      { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({}) },
    )
  })

  it('deletes a session through the raw request helper', async () => {
    const transport = createPreviewSessionManagementTransport('ag-1')
    await transport.deleteSession('s1', '7')
    expect(mocks.raw).toHaveBeenCalledWith('console', 'agent/ag-1/preview/sessions/s1', {
      method: 'DELETE',
      headers: { 'If-Match': '7' },
    })
  })

  it('maps an AgentSessionRequestError to a SessionManagementError with code/status', async () => {
    mocks.json.mockRejectedValueOnce(
      new AgentSessionRequestError({ code: 'session_busy', message: 'session_busy', status: 409 }),
    )
    const transport = createPreviewSessionManagementTransport('ag-1')
    await expect(transport.archiveSession('s1', '7')).rejects.toMatchObject({
      code: 'session_busy',
      status: 409,
    })
  })
})

describe('createPublishedSessionManagementTransport', () => {
  it('attaches the share code and passport headers', async () => {
    const transport = createPublishedSessionManagementTransport('share-1')
    await transport.listCatalog({})
    const call = mocks.json.mock.calls.at(-1)
    expect(call).toBeDefined()
    const [surface, path, options] = call!
    const headers = (options as { headers?: Record<string, string> }).headers ?? {}
    expect(Object.values(headers)).toContain('share-1')
    expect(Object.values(headers)).toContain('passport-x')
    expect(surface).toBe('published')
    expect(path).toBe('agent/sessions/catalog')
  })
})
