import { beforeEach, describe, expect, it, vi } from 'vitest'

const agentSessionRawRequestMock = vi.hoisted(() => vi.fn())

vi.mock('@/service/agent-session', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/service/agent-session')>()),
  agentSessionRawRequest: agentSessionRawRequestMock,
}))

import { AgentSessionRequestError } from '@/service/agent-session'
import { parseAppRuntimeEvent, subscribeAppEvents } from '../app-events'

// ASCII-only encoder so the reader test does not depend on TextEncoder being a
// global under happy-dom (the decode path uses TextDecoder, which the reader
// builds itself).
function enc(s: string): Uint8Array {
  const bytes = new Uint8Array(s.length)
  for (let i = 0; i < s.length; i += 1) bytes[i] = s.charCodeAt(i)
  return bytes
}

function joinBytes(...chunks: Uint8Array[]): Uint8Array {
  const total = chunks.reduce((sum, c) => sum + c.length, 0)
  const out = new Uint8Array(total)
  let offset = 0
  for (const c of chunks) {
    out.set(c, offset)
    offset += c.length
  }
  return out
}

const VALID_EVENT = {
  v: 1,
  type: 'session_run_state_changed',
  app_id: 'app-1',
  role: 'preview',
  session_id: 's1',
  seq: 7,
  ts: '2026-11-17T00:00:00.000000Z',
}

function frame(event: Record<string, unknown>): string {
  return `data: ${JSON.stringify(event)}\n\n`
}

function noopCallbacks() {
  return { onEvent: vi.fn(), onOpen: vi.fn(), onError: vi.fn(), onDone: vi.fn() }
}

describe('parseAppRuntimeEvent', () => {
  it('parses a valid v1 session_run_state_changed frame', () => {
    expect(parseAppRuntimeEvent(frame(VALID_EVENT))).toEqual({
      v: 1,
      type: 'session_run_state_changed',
      app_id: 'app-1',
      tenant_id: null,
      role: 'preview',
      session_id: 's1',
      seq: 7,
      ts: '2026-11-17T00:00:00.000000Z',
    })
  })

  it('normalizes a null/absent tenant_id and session_id, and keeps a present one', () => {
    expect(parseAppRuntimeEvent(frame({ ...VALID_EVENT, session_id: null }))?.session_id).toBeNull()
    expect(parseAppRuntimeEvent(frame({ ...VALID_EVENT, tenant_id: null }))?.tenant_id).toBeNull()
    expect(parseAppRuntimeEvent(frame({ ...VALID_EVENT, tenant_id: 't1' }))?.tenant_id).toBe('t1')
  })

  it('returns null for a ping comment, a blank line, or malformed json', () => {
    expect(parseAppRuntimeEvent(': ping')).toBeNull()
    expect(parseAppRuntimeEvent('')).toBeNull()
    expect(parseAppRuntimeEvent('   ')).toBeNull()
    expect(parseAppRuntimeEvent('data: not-json')).toBeNull()
  })

  it('tolerates a missing data prefix by parsing the bare json line', () => {
    expect(parseAppRuntimeEvent(JSON.stringify(VALID_EVENT))).toMatchObject({ app_id: 'app-1' })
  })

  it('rejects non-v1, wrong-type, bad-role, or incomplete envelopes', () => {
    expect(parseAppRuntimeEvent(frame({ ...VALID_EVENT, v: 2 }))).toBeNull()
    expect(parseAppRuntimeEvent(frame({ ...VALID_EVENT, type: 'other' }))).toBeNull()
    expect(parseAppRuntimeEvent(frame({ ...VALID_EVENT, role: 'admin' }))).toBeNull()
    expect(parseAppRuntimeEvent(frame({ ...VALID_EVENT, app_id: undefined }))).toBeNull()
    expect(parseAppRuntimeEvent(frame({ ...VALID_EVENT, seq: 'x' }))).toBeNull()
    expect(parseAppRuntimeEvent(frame({ ...VALID_EVENT, ts: 5 }))).toBeNull()
  })
})

describe('subscribeAppEvents', () => {
  beforeEach(() => {
    agentSessionRawRequestMock.mockReset()
  })

  it('requests the app-events path with GET and the abort signal', () => {
    agentSessionRawRequestMock.mockResolvedValueOnce({ body: null })
    subscribeAppEvents('console', 'agent/a/preview/app-events', noopCallbacks())
    expect(agentSessionRawRequestMock).toHaveBeenCalledWith(
      'console',
      'agent/a/preview/app-events',
      expect.objectContaining({ method: 'GET', signal: expect.any(AbortSignal) }),
    )
  })

  it('aborts the underlying request signal on abort()', () => {
    agentSessionRawRequestMock.mockResolvedValueOnce({ body: null })
    const handle = subscribeAppEvents('console', 'agent/a/preview/app-events', noopCallbacks())
    const { signal } = agentSessionRawRequestMock.mock.calls[0]![2] as { signal: AbortSignal }
    expect(signal.aborted).toBe(false)
    handle.abort()
    expect(signal.aborted).toBe(true)
  })

  it('parses frames into events, firing onOpen once then onDone at end of stream', async () => {
    const reader = { read: vi.fn() }
    agentSessionRawRequestMock.mockResolvedValueOnce({ body: { getReader: () => reader } })
    reader.read
      .mockResolvedValueOnce({ done: false, value: enc(frame({ ...VALID_EVENT, seq: 1 })) })
      .mockResolvedValueOnce({
        done: false,
        value: enc(frame({ ...VALID_EVENT, seq: 2, session_id: null })),
      })
      .mockResolvedValueOnce({ done: true })

    const onEvent = vi.fn()
    const onOpen = vi.fn()
    const onDone = vi.fn()
    subscribeAppEvents('console', 'agent/a/preview/app-events', {
      onEvent,
      onOpen,
      onError: vi.fn(),
      onDone,
    })

    await vi.waitFor(() => expect(onEvent).toHaveBeenCalledTimes(2))
    expect(onOpen).toHaveBeenCalledTimes(1)
    expect(onDone).toHaveBeenCalledTimes(1)
    expect(onEvent).toHaveBeenNthCalledWith(
      1,
      expect.objectContaining({ seq: 1, session_id: 's1' }),
    )
    expect(onEvent).toHaveBeenNthCalledWith(
      2,
      expect.objectContaining({ seq: 2, session_id: null }),
    )
  })

  it('skips a ping comment between data frames without erroring', async () => {
    const reader = { read: vi.fn() }
    agentSessionRawRequestMock.mockResolvedValueOnce({ body: { getReader: () => reader } })
    reader.read
      .mockResolvedValueOnce({ done: false, value: enc(`: ping\n\n${frame(VALID_EVENT)}`) })
      .mockResolvedValueOnce({ done: true })

    const onEvent = vi.fn()
    subscribeAppEvents('console', 'agent/a/preview/app-events', { ...noopCallbacks(), onEvent })

    await vi.waitFor(() => expect(onEvent).toHaveBeenCalledTimes(1))
    expect(onEvent).toHaveBeenCalledWith(expect.objectContaining({ app_id: 'app-1' }))
  })

  it('maps an AgentSessionRequestError to onError(code, status)', async () => {
    agentSessionRawRequestMock.mockRejectedValueOnce(
      new AgentSessionRequestError({ code: 'not_found', message: 'nf', status: 404 }),
    )
    const onError = vi.fn()
    subscribeAppEvents('console', 'agent/a/preview/app-events', { ...noopCallbacks(), onError })
    await vi.waitFor(() => expect(onError).toHaveBeenCalledWith('not_found', 404))
  })

  it('maps a generic stream failure to stream_read_error', async () => {
    agentSessionRawRequestMock.mockRejectedValueOnce(new Error('boom'))
    const onError = vi.fn()
    subscribeAppEvents('console', 'agent/a/preview/app-events', { ...noopCallbacks(), onError })
    await vi.waitFor(() => expect(onError).toHaveBeenCalledWith('stream_read_error'))
  })

  it('fires onDone when the response has no readable body', async () => {
    agentSessionRawRequestMock.mockResolvedValueOnce({ body: null })
    const onDone = vi.fn()
    subscribeAppEvents('console', 'agent/a/preview/app-events', { ...noopCallbacks(), onDone })
    await vi.waitFor(() => expect(onDone).toHaveBeenCalledTimes(1))
  })

  it('reassembles an SSE frame split across network chunks (P3-3)', async () => {
    const full = frame(VALID_EVENT)
    const cut = Math.floor(full.length / 2)
    const reader = { read: vi.fn() }
    agentSessionRawRequestMock.mockResolvedValueOnce({ body: { getReader: () => reader } })
    reader.read
      .mockResolvedValueOnce({ done: false, value: enc(full.slice(0, cut)) })
      .mockResolvedValueOnce({ done: false, value: enc(full.slice(cut)) })
      .mockResolvedValueOnce({ done: true })

    const onEvent = vi.fn()
    subscribeAppEvents('console', 'agent/a/preview/app-events', { ...noopCallbacks(), onEvent })

    await vi.waitFor(() => expect(onEvent).toHaveBeenCalledTimes(1))
    expect(onEvent).toHaveBeenCalledWith(expect.objectContaining({ seq: 7, session_id: 's1' }))
  })

  it('decodes a UTF-8 multibyte codepoint split across chunk boundaries (P3-3)', async () => {
    // 租 = E7 A7 9F, 户 = E6 88 B7 (UTF-8). The chunk cut lands *inside* 租, so
    // a naive per-chunk decode would corrupt it; TextDecoder({stream:true})
    // must hold the partial sequence.
    const cjk = new Uint8Array([0xE7, 0xA7, 0x9F, 0xE6, 0x88, 0xB7]) // "租户"
    const prefix = enc('data: {"v":1,"type":"session_run_state_changed","app_id":"app-1","tenant_id":"')
    const suffix = enc('","role":"preview","session_id":"s1","seq":7,"ts":"2026-11-17T00:00:00.000000Z"}\n\n')
    const chunk1 = joinBytes(prefix, cjk.slice(0, 2)) // ends mid-character
    const chunk2 = joinBytes(cjk.slice(2), suffix)

    const reader = { read: vi.fn() }
    agentSessionRawRequestMock.mockResolvedValueOnce({ body: { getReader: () => reader } })
    reader.read
      .mockResolvedValueOnce({ done: false, value: chunk1 })
      .mockResolvedValueOnce({ done: false, value: chunk2 })
      .mockResolvedValueOnce({ done: true })

    const onEvent = vi.fn()
    subscribeAppEvents('console', 'agent/a/preview/app-events', { ...noopCallbacks(), onEvent })

    await vi.waitFor(() => expect(onEvent).toHaveBeenCalledTimes(1))
    expect(onEvent).toHaveBeenCalledWith(expect.objectContaining({ tenant_id: '租户' }))
  })
})
