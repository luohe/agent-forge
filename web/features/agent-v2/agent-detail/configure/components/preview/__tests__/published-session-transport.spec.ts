import { PASSPORT_HEADER_NAME, PUBLIC_API_PREFIX, WEB_APP_SHARE_CODE_HEADER_NAME } from '@/config'

vi.mock('@/service/webapp-auth', () => ({
  getWebAppAccessToken: vi.fn(() => null),
  getWebAppPassport: vi.fn((code: string) => `passport-for-${code}`),
}))

function okJson(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

describe('createPublishedSessionTransport', () => {
  const fetchMock = vi.fn<(url: string, init: RequestInit) => Promise<Response>>()

  beforeEach(() => {
    vi.clearAllMocks()
    globalThis.fetch = fetchMock as unknown as typeof globalThis.fetch
  })

  it('creates a session on the PUBLIC api prefix with no agentId in the path', async () => {
    const { createPublishedSessionTransport } = await import('../session-transport')
    fetchMock.mockResolvedValueOnce(okJson({ session_id: 'pub-1' }, 201))

    const transport = createPublishedSessionTransport('share-code-1')
    const result = await transport.createSession()

    expect(result).toEqual({ session_id: 'pub-1' })
    const request = fetchMock.mock.calls[0]![0] as unknown as Request
    expect(request.url).toBe(`${PUBLIC_API_PREFIX}/agent/sessions`)
    expect(request.method).toBe('POST')
  })

  it('sends the web-app share code and passport on every request', async () => {
    const { createPublishedSessionTransport } = await import('../session-transport')
    fetchMock.mockResolvedValueOnce(okJson([], 200))

    const transport = createPublishedSessionTransport('share-code-1')
    await transport.listSessions()

    const request = fetchMock.mock.calls[0]![0] as unknown as Request
    const headers = request.headers
    expect(headers.get(WEB_APP_SHARE_CODE_HEADER_NAME)).toBe('share-code-1')
    expect(headers.get(PASSPORT_HEADER_NAME)).toBe('passport-for-share-code-1')
  })

  it('posts a message to the session messages endpoint (no agentId)', async () => {
    const { createPublishedSessionTransport } = await import('../session-transport')
    fetchMock.mockResolvedValueOnce(okJson({}, 200))

    const transport = createPublishedSessionTransport('share-code-1')
    await transport.sendMessage({
      sessionId: 'sess-9',
      body: { client_message_id: 'm1', text: 'hi', upload_ids: [] },
    })

    const request = fetchMock.mock.calls[0]![0] as unknown as Request
    expect(request.url).toBe(`${PUBLIC_API_PREFIX}/agent/sessions/sess-9/messages`)
    expect(request.method).toBe('POST')
    const sentBody = await request.clone().json()
    expect(sentBody).toEqual({ client_message_id: 'm1', text: 'hi', upload_ids: [] })
    // The published payload forbids unknown fields; the preview-only `files`
    // field must be stripped before the request goes out.
    expect(sentBody).not.toHaveProperty('files')
  })

  it('maps a 409 instance fault on send to a SendMessageError carrying the code', async () => {
    const { createPublishedSessionTransport, SendMessageError } =
      await import('../session-transport')
    fetchMock.mockResolvedValueOnce(okJson({ code: 'app_instance_initializing' }, 409))

    const transport = createPublishedSessionTransport('share-code-1')
    const error = await transport
      .sendMessage({
        sessionId: 'sess-9',
        body: { client_message_id: 'm1', text: 'hi', upload_ids: [] },
      })
      .then(
        () => null,
        (e: unknown) => e,
      )

    expect(error).toBeInstanceOf(SendMessageError)
    expect(error).toMatchObject({ code: 'app_instance_initializing', httpStatus: 409 })
  })

  it('subscribes to app-events at the app level with the share code and passport', async () => {
    const { createPublishedSessionTransport } = await import('../session-transport')
    fetchMock.mockResolvedValueOnce(okJson({}, 200))

    const transport = createPublishedSessionTransport('share-code-1')
    const handle = transport.subscribeAppEvents({
      onEvent: vi.fn(),
      onOpen: vi.fn(),
      onError: vi.fn(),
      onDone: vi.fn(),
    })

    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalled())
    const request = fetchMock.mock.calls[0]![0] as unknown as Request
    expect(request.url).toBe(`${PUBLIC_API_PREFIX}/agent/app-events`)
    expect(request.method).toBe('GET')
    expect(request.headers.get(WEB_APP_SHARE_CODE_HEADER_NAME)).toBe('share-code-1')
    expect(request.headers.get(PASSPORT_HEADER_NAME)).toBe('passport-for-share-code-1')
    handle.abort()
  })

  it('rejects file upload as unsupported (published attachments are not supported)', async () => {
    const { createPublishedSessionTransport } = await import('../session-transport')
    const transport = createPublishedSessionTransport('share-code-1')
    await expect(transport.uploadFile(new File([''], 'f.txt'))).rejects.toThrow(/not supported/i)
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('projects the breaking detail shape { session_id, session, messages } (no instance_status)', async () => {
    const { createPublishedSessionTransport } = await import('../session-transport')
    fetchMock.mockResolvedValueOnce(
      okJson(
        {
          session_id: 'sess-9',
          session: null,
          messages: [{ role: 'user', content: 'hi' }],
        },
        200,
      ),
    )

    const transport = createPublishedSessionTransport('share-code-1')
    const detail = await transport.getSession('sess-9')

    expect(detail.session_id).toBe('sess-9')
    expect(detail.session).toBeNull()
    expect(detail.messages).toEqual([{ role: 'user', content: 'hi' }])
    const request = fetchMock.mock.calls[0]![0] as unknown as Request
    expect(request.url).toBe(`${PUBLIC_API_PREFIX}/agent/sessions/sess-9`)
  })

  it('answers a pending interaction on the resolve endpoint with the share code and passport', async () => {
    const { createPublishedSessionTransport } = await import('../session-transport')
    fetchMock.mockResolvedValueOnce(okJson({}, 200))

    const transport = createPublishedSessionTransport('share-code-1')
    await transport.respondInteraction('sess-9', 'ir-1', {
      kind: 'tool_permission',
      behavior: 'allow',
      updated_input: null,
    })

    const request = fetchMock.mock.calls[0]![0] as unknown as Request
    expect(request.url).toBe(`${PUBLIC_API_PREFIX}/agent/sessions/sess-9/interactions/ir-1/resolve`)
    expect(request.method).toBe('POST')
    const headers = request.headers
    expect(headers.get(WEB_APP_SHARE_CODE_HEADER_NAME)).toBe('share-code-1')
    expect(headers.get(PASSPORT_HEADER_NAME)).toBe('passport-for-share-code-1')
    expect(await request.clone().json()).toEqual({
      kind: 'tool_permission',
      behavior: 'allow',
      updated_input: null,
    })
  })

  it('preserves status and domain code when interaction resolution fails', async () => {
    const { createPublishedSessionTransport } = await import('../session-transport')
    fetchMock.mockResolvedValueOnce(okJson({ code: 'approval_authority_transferred' }, 409))

    const transport = createPublishedSessionTransport('share-code-1')
    await expect(
      transport.respondInteraction('sess-9', 'ir-1', {
        kind: 'tool_permission',
        behavior: 'allow',
      }),
    ).rejects.toMatchObject({
      code: 'approval_authority_transferred',
      httpStatus: 409,
    })
  })

  it('switches the permission mode with a client_request_id envelope', async () => {
    const { createPublishedSessionTransport } = await import('../session-transport')
    fetchMock.mockResolvedValueOnce(okJson({}, 200))

    const transport = createPublishedSessionTransport('share-code-1')
    await transport.setPermissionMode('sess-9', 'plan', 'req-1')

    const request = fetchMock.mock.calls[0]![0] as unknown as Request
    expect(request.url).toBe(`${PUBLIC_API_PREFIX}/agent/sessions/sess-9/runtime/permission-mode`)
    expect(request.method).toBe('POST')
    expect(await request.clone().json()).toEqual({ client_request_id: 'req-1', mode: 'plan' })
  })

  it('rejects a failed permission-mode command with its domain error', async () => {
    const { createPublishedSessionTransport } = await import('../session-transport')
    fetchMock.mockResolvedValueOnce(okJson({ code: 'runtime_control_rejected' }, 409))

    const transport = createPublishedSessionTransport('share-code-1')
    await expect(transport.setPermissionMode('sess-9', 'plan', 'req-1')).rejects.toMatchObject({
      code: 'runtime_control_rejected',
      httpStatus: 409,
    })
  })

  it('switches the model with a client_request_id envelope', async () => {
    const { createPublishedSessionTransport } = await import('../session-transport')
    fetchMock.mockResolvedValueOnce(okJson({}, 200))

    const transport = createPublishedSessionTransport('share-code-1')
    await transport.setModel('sess-9', 'claude-sonnet-5', 'req-2')

    const request = fetchMock.mock.calls[0]![0] as unknown as Request
    expect(request.url).toBe(`${PUBLIC_API_PREFIX}/agent/sessions/sess-9/runtime/model`)
    expect(request.method).toBe('POST')
    expect(await request.clone().json()).toEqual({
      client_request_id: 'req-2',
      model: 'claude-sonnet-5',
    })
  })

  it('rejects a failed model command with its HTTP status', async () => {
    const { createPublishedSessionTransport } = await import('../session-transport')
    fetchMock.mockResolvedValueOnce(okJson({}, 503))

    const transport = createPublishedSessionTransport('share-code-1')
    await expect(transport.setModel('sess-9', 'claude-sonnet-5', 'req-2')).rejects.toMatchObject({
      code: 'unavailable',
      httpStatus: 503,
    })
  })
})
