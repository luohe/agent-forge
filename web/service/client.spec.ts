import type { ComposerResponse } from '@dify/contracts/api/console/agent/types.gen'
import type { ApiBasedExtensionResponse } from '@dify/contracts/api/console/api-based-extension/types.gen'
import type { TagResponse as Tag } from '@dify/contracts/api/console/tags/types.gen'
import type { DocumentProcessingTaskEvent } from '@dify/contracts/knowledge-fs/types.gen'
import type { MutationFunctionContext, QueryFunctionContext } from '@tanstack/react-query'
import type { consoleQuery as ConsoleQuery } from './client'
import { QueryClient } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { normalizeConsoleOpenAPIURL } from './console-openapi-url'

const loadGetBaseURL = async (isClientValue: boolean) => {
  vi.resetModules()
  vi.doMock('@/utils/client', () => ({ isClient: isClientValue, isServer: !isClientValue }))
  const warnSpy = vi.spyOn(console, 'warn').mockImplementation(() => {})
  const module = await import('./client')
  warnSpy.mockClear()
  return { getBaseURL: module.getBaseURL, warnSpy }
}

const loadConsoleQuery = async () => {
  vi.resetModules()
  vi.doMock('@/utils/client', () => ({ isClient: true, isServer: false }))
  const warnSpy = vi.spyOn(console, 'warn').mockImplementation(() => {})
  const module = await import('./client')
  warnSpy.mockRestore()
  return module.consoleQuery
}

const loadConsoleQueryWithRequest = async (request: ReturnType<typeof vi.fn>) => {
  vi.resetModules()
  vi.doMock('@/utils/client', () => ({ isClient: true, isServer: false }))
  vi.doMock('./base', () => ({ request }))
  const warnSpy = vi.spyOn(console, 'warn').mockImplementation(() => {})
  const module = await import('./client')
  warnSpy.mockRestore()
  return module.consoleQuery
}

const loadConsoleQueryWithFetch = async () => {
  vi.resetModules()
  vi.doUnmock('./base')
  vi.doMock('@/utils/client', () => ({ isClient: true, isServer: false }))
  const warnSpy = vi.spyOn(console, 'warn').mockImplementation(() => {})
  const module = await import('./client')
  warnSpy.mockRestore()
  return module.consoleQuery
}

const loadWorkflowGenerationStream = async (sseGeneratorPost: ReturnType<typeof vi.fn>) => {
  vi.resetModules()
  vi.doMock('@/utils/client', () => ({ isClient: true, isServer: false }))
  vi.doMock('./base', () => ({ request: vi.fn(), sseGeneratorPost }))
  const module = await import('./client')
  return module.streamWorkflowGeneration
}

const createMutationContext = (queryClient: QueryClient): MutationFunctionContext => ({
  client: queryClient,
  meta: undefined,
})

const createTag = (overrides: Partial<Tag> = {}): Tag => ({
  id: 'tag-1',
  name: 'Frontend',
  type: 'app',
  binding_count: '1',
  ...overrides,
})

const createApiBasedExtension = (
  overrides: Partial<ApiBasedExtensionResponse> = {},
): ApiBasedExtensionResponse => ({
  id: 'extension-1',
  name: 'Weather',
  api_endpoint: 'https://api.example.com/weather',
  api_key: 'secret-key',
  ...overrides,
})

type AgentMutationResponse = Parameters<
  NonNullable<ReturnType<typeof ConsoleQuery.agent.post.mutationOptions>['onSuccess']>
>[0]
type AgentPublishMutationResponse = Parameters<
  NonNullable<
    ReturnType<typeof ConsoleQuery.agent.byAgentId.publish.post.mutationOptions>['onSuccess']
  >
>[0]
type RetryFn = (failureCount: number, error: unknown) => boolean

const getRetryFn = (queryOptions: object): RetryFn => {
  const retry = (queryOptions as { retry?: unknown }).retry
  expect(typeof retry).toBe('function')
  if (typeof retry !== 'function') throw new TypeError('Expected query retry to be a function.')

  return retry as RetryFn
}

const createAgent = (overrides: Partial<AgentMutationResponse> = {}): AgentMutationResponse => ({
  ...overrides,
  active_config_has_model: overrides.active_config_has_model ?? true,
  active_config_is_published: overrides.active_config_is_published ?? false,
  debug_conversation_has_messages: overrides.debug_conversation_has_messages ?? false,
  debug_conversation_message_count: overrides.debug_conversation_message_count ?? 0,
  created_at: overrides.created_at ?? 1710000000,
  enable_api: overrides.enable_api ?? true,
  enable_site: overrides.enable_site ?? true,
  description: overrides.description ?? 'Agent description',
  hidden_app_backed: overrides.hidden_app_backed ?? false,
  id: overrides.id ?? 'agent-1',
  icon_url: overrides.icon_url ?? null,
  mode: overrides.mode ?? 'agent',
  name: overrides.name ?? 'Agent',
  role: overrides.role ?? 'Assistant',
  scope: overrides.scope ?? 'roster',
  source: overrides.source ?? 'roster',
  status: overrides.status ?? 'active',
  updated_at: overrides.updated_at ?? 1710000000,
})

const createComposerState = (overrides: Partial<ComposerResponse> = {}): ComposerResponse => ({
  active_config_is_published: false,
  active_config_snapshot: {
    id: 'snapshot-1',
    version: 1,
  },
  draft: {
    id: 'draft-1',
    updated_at: 1710000100,
  },
  agent_soul: {
    config_note: '',
    schema_version: 1,
  },
  runtime_ready: true,
  ...overrides,
})

const createAgentPublishResponse = (
  overrides: Partial<AgentPublishMutationResponse> = {},
): AgentPublishMutationResponse => ({
  published: true,
  snapshot_id: 'snapshot-2',
  version: 2,
  ...overrides,
})

// Scenario: base URL selection and warnings.
describe('getBaseURL', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  afterEach(() => {
    vi.restoreAllMocks()
  })

  // Scenario: client environment uses window origin.
  it('should use window origin when running on the client', async () => {
    // Arrange
    const { origin } = window.location
    const { getBaseURL, warnSpy } = await loadGetBaseURL(true)

    // Act
    const url = getBaseURL('/api')

    // Assert
    expect(url.href).toBe(`${origin}/api`)
    expect(warnSpy).not.toHaveBeenCalled()
  })

  // Scenario: server environment falls back to localhost with warning.
  it('should fall back to localhost and warn on the server', async () => {
    // Arrange
    const { getBaseURL, warnSpy } = await loadGetBaseURL(false)

    // Act
    const url = getBaseURL('/api')

    // Assert
    expect(url.href).toBe('http://localhost/api')
    expect(warnSpy).toHaveBeenCalledTimes(1)
    expect(warnSpy).toHaveBeenCalledWith(
      'Using localhost as base URL in server environment, please configure accordingly.',
    )
  })

  // Scenario: non-http protocols surface warnings.
  it('should warn when protocol is not http or https', async () => {
    // Arrange
    const { getBaseURL, warnSpy } = await loadGetBaseURL(true)

    // Act
    const url = getBaseURL('localhost:5001/console/api')

    // Assert
    expect(url.protocol).toBe('localhost:')
    expect(url.href).toBe('localhost:5001/console/api')
    expect(warnSpy).toHaveBeenCalledTimes(1)
    expect(warnSpy).toHaveBeenCalledWith(
      'Unexpected protocol for API requests, expected http or https. Current protocol: localhost:. Please configure accordingly.',
    )
  })

  // Scenario: absolute http URLs are preserved.
  it('should keep absolute http URLs intact', async () => {
    // Arrange
    const { getBaseURL, warnSpy } = await loadGetBaseURL(true)

    // Act
    const url = getBaseURL('https://api.example.com/console/api')

    // Assert
    expect(url.href).toBe('https://api.example.com/console/api')
    expect(warnSpy).not.toHaveBeenCalled()
  })
})

describe('streamWorkflowGeneration', () => {
  it('should preserve the generator stream transport contract', async () => {
    const expectedResult = Promise.resolve()
    const sseGeneratorPost = vi.fn().mockReturnValue(expectedResult)
    const streamWorkflowGeneration = await loadWorkflowGenerationStream(sseGeneratorPost)
    const body = { instruction: 'Build a researched answer' }
    const callbacks = { onCompleted: vi.fn() }

    const result = streamWorkflowGeneration('/workflow-generate/stream', body, callbacks)

    expect(result).toBe(expectedResult)
    expect(sseGeneratorPost).toHaveBeenCalledWith('/workflow-generate/stream', body, callbacks)
  })
})

// Scenario: oRPC operation context controls transport behavior without handwritten REST helpers.
describe('consoleQuery transport context', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('should forward silent context to the base request transport', async () => {
    const request = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({}), {
        status: 200,
        headers: {
          'content-type': 'application/json',
        },
      }),
    )
    const consoleQuery = await loadConsoleQueryWithRequest(request)
    const queryOptions = consoleQuery.agent.byAgentId.composer.get.queryOptions({
      input: {
        params: {
          agent_id: 'agent-1',
        },
      },
      context: {
        silent: true,
      },
    })

    await Promise.resolve(
      queryOptions.queryFn({ signal: new AbortController().signal } as QueryFunctionContext),
    ).catch(() => undefined)

    expect(request).toHaveBeenCalledWith(
      expect.stringContaining('/agent/agent-1/composer'),
      expect.any(Object),
      expect.objectContaining({
        fetchCompat: true,
        silent: true,
      }),
    )
  })

  it('should forward keepalive context to the base request transport', async () => {
    const request = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({}), {
        status: 200,
        headers: {
          'content-type': 'application/json',
        },
      }),
    )
    const consoleQuery = await loadConsoleQueryWithRequest(request)
    const queryOptions = consoleQuery.agent.byAgentId.composer.get.queryOptions({
      input: {
        params: {
          agent_id: 'agent-1',
        },
      },
      context: {
        keepalive: true,
      },
    })

    await Promise.resolve(
      queryOptions.queryFn({ signal: new AbortController().signal } as QueryFunctionContext),
    ).catch(() => undefined)

    expect(request).toHaveBeenCalledWith(
      expect.stringContaining('/agent/agent-1/composer'),
      expect.objectContaining({
        keepalive: true,
      }),
      expect.objectContaining({
        fetchCompat: true,
      }),
    )
  })

  it('should serialize trial app dataset ids as repeated query params', async () => {
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(
        JSON.stringify({
          data: [],
          has_more: false,
          limit: 20,
          page: 1,
          total: 0,
        }),
        {
          status: 200,
          headers: {
            'content-type': 'application/json',
          },
        },
      ),
    )
    const consoleQuery = await loadConsoleQueryWithFetch()
    const queryOptions = consoleQuery.trialApps.byAppId.datasets.get.queryOptions({
      input: {
        params: {
          app_id: 'app-1',
        },
        query: {
          ids: ['id-1', 'id-2'],
        },
      },
    })

    await queryOptions.queryFn({ signal: new AbortController().signal } as QueryFunctionContext)

    expect(fetchSpy).toHaveBeenCalledTimes(1)
    const resource = fetchSpy.mock.calls[0]![0]
    const requestURL = new URL(resource instanceof Request ? resource.url : resource.toString())
    expect(requestURL.searchParams.getAll('ids')).toEqual(['id-1', 'id-2'])
    expect(requestURL.searchParams.has('ids[0]')).toBe(false)
    expect(requestURL.searchParams.has('ids[1]')).toBe(false)
  })

  it('should consume KnowledgeFS processing events through the generated stream contract', async () => {
    const request = vi.fn().mockResolvedValue(
      new Response(
        [
          'id: task-1:1',
          'event: message',
          'data: {"event":"progress","data":{"progressPercent":25,"stage":"parsed","state":"running","updatedAt":"2026-07-22T10:00:00.000Z"}}',
          '',
          'id: task-1:terminal',
          'event: message',
          'data: {"event":"terminal","data":{"state":"succeeded"}}',
          '',
          '',
        ].join('\n'),
        {
          status: 200,
          headers: {
            'content-type': 'text/event-stream',
          },
        },
      ),
    )
    const consoleQuery = await loadConsoleQueryWithRequest(request)
    const queryOptions =
      consoleQuery.knowledgeFs.getKnowledgeSpacesByIdDocumentsByDocumentIdProcessingTasksByTaskIdEvents.experimental_streamedOptions(
        {
          input: {
            headers: {
              'last-event-id': 'task-1:0',
            },
            params: {
              documentId: 'document-1',
              id: 'space-1',
              taskId: 'task-1',
            },
          },
        },
      )

    const events = await queryOptions.queryFn({
      client: new QueryClient(),
      signal: new AbortController().signal,
    } as QueryFunctionContext)

    expectTypeOf(events[0]!).toMatchTypeOf<DocumentProcessingTaskEvent>()
    expect(events).toEqual([
      {
        data: {
          progressPercent: 25,
          stage: 'parsed',
          state: 'running',
          updatedAt: '2026-07-22T10:00:00.000Z',
        },
        event: 'progress',
      },
      { data: { state: 'succeeded' }, event: 'terminal' },
    ])
    expect(request).toHaveBeenCalledWith(
      expect.stringContaining(
        '/knowledge-fs/knowledge-spaces/space-1/documents/document-1/processing-tasks/task-1/events',
      ),
      expect.any(Object),
      expect.objectContaining({
        fetchCompat: true,
      }),
    )
  })
})

// Scenario: console OpenAPI query arrays follow backend parser expectations.
describe('normalizeConsoleOpenAPIURL', () => {
  it('should serialize repeated-only query arrays as repeated params', () => {
    const url = normalizeConsoleOpenAPIURL(
      'https://example.com/console/api/agent/agent-1/logs?sources%5B1%5D=debug&sources%5B0%5D=api&statuses%5B0%5D=success&keyword=test',
    )
    const searchParams = new URL(url).searchParams

    expect(searchParams.getAll('sources')).toEqual(['api', 'debug'])
    expect(searchParams.getAll('statuses')).toEqual(['success'])
    expect(searchParams.get('keyword')).toBe('test')
    expect(searchParams.has('sources[0]')).toBe(false)
    expect(searchParams.has('statuses[0]')).toBe(false)
  })

  it('should serialize app list query arrays as repeated params', () => {
    const url = normalizeConsoleOpenAPIURL(
      'https://example.com/console/api/apps?tag_ids%5B0%5D=tag-1&creator_ids%5B0%5D=user-1',
    )
    const searchParams = new URL(url).searchParams

    expect(searchParams.getAll('tag_ids')).toEqual(['tag-1'])
    expect(searchParams.getAll('creator_ids')).toEqual(['user-1'])
    expect(searchParams.has('tag_ids[0]')).toBe(false)
    expect(searchParams.has('creator_ids[0]')).toBe(false)
  })

  it('should serialize snippet list query arrays as repeated params', () => {
    const url = normalizeConsoleOpenAPIURL(
      'https://example.com/console/api/workspaces/current/customized-snippets?tag_ids%5B0%5D=tag-1&creators%5B0%5D=user-1',
    )
    const searchParams = new URL(url).searchParams

    expect(searchParams.getAll('tag_ids')).toEqual(['tag-1'])
    expect(searchParams.getAll('creators')).toEqual(['user-1'])
    expect(searchParams.has('tag_ids[0]')).toBe(false)
    expect(searchParams.has('creators[0]')).toBe(false)
  })
})

// Scenario: oRPC query defaults own shared Agent detail fetch behavior.
describe('consoleQuery agent query defaults', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('should not retry missing agent detail errors', async () => {
    const consoleQuery = await loadConsoleQuery()
    const queryOptions = consoleQuery.agent.byAgentId.get.queryOptions({
      input: {
        params: {
          agent_id: 'agent-1',
        },
      },
    })
    const retry = getRetryFn(queryOptions)

    expect(retry(0, new Response(null, { status: 404 }))).toBe(false)
  })

  it('should retry other agent detail errors fewer than three times', async () => {
    const consoleQuery = await loadConsoleQuery()
    const queryOptions = consoleQuery.agent.byAgentId.get.queryOptions({
      input: {
        params: {
          agent_id: 'agent-1',
        },
      },
    })
    const retry = getRetryFn(queryOptions)

    expect(retry(2, new Error('temporary failure'))).toBe(true)
    expect(retry(3, new Error('temporary failure'))).toBe(false)
  })
})

// Scenario: oRPC mutation defaults own shared Agent roster cache behavior.
describe('consoleQuery agent mutation defaults', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('should invalidate roster lists after creating an agent', async () => {
    const consoleQuery = await loadConsoleQuery()
    const queryClient = new QueryClient()
    const invalidateQueries = vi.spyOn(queryClient, 'invalidateQueries')
    const createdAgent = createAgent()

    const mutationOptions = consoleQuery.agent.post.mutationOptions()
    await mutationOptions.onSuccess?.(
      createdAgent,
      {
        body: {
          name: createdAgent.name,
          description: createdAgent.description,
          role: createdAgent.role ?? 'Assistant',
        },
      },
      undefined,
      createMutationContext(queryClient),
    )

    expect(invalidateQueries).toHaveBeenCalledWith({
      queryKey: consoleQuery.agent.get.key(),
    })
  })

  it('should cache the published snapshot and invalidate roster lists after publishing an agent config', async () => {
    const consoleQuery = await loadConsoleQuery()
    const queryClient = new QueryClient()
    const invalidateQueries = vi.spyOn(queryClient, 'invalidateQueries')
    const composerQueryKey = consoleQuery.agent.byAgentId.composer.get.queryKey({
      input: {
        params: {
          agent_id: 'agent-1',
        },
      },
    })
    queryClient.setQueryData<ComposerResponse>(
      composerQueryKey,
      createComposerState({
        active_config_snapshot: {
          id: 'snapshot-previous',
          version: 1,
        },
        agent_soul: {
          config_note: 'Keep the cached composer state',
          schema_version: 1,
        },
      }),
    )
    const publishResponse = createAgentPublishResponse()

    const mutationOptions = consoleQuery.agent.byAgentId.publish.post.mutationOptions()
    await mutationOptions.onSuccess?.(
      publishResponse,
      {
        params: {
          agent_id: 'agent-1',
        },
      },
      undefined,
      createMutationContext(queryClient),
    )

    expect(invalidateQueries).toHaveBeenCalledWith({
      queryKey: consoleQuery.agent.get.key(),
    })
    expect(queryClient.getQueryData(composerQueryKey)).toEqual(
      expect.objectContaining({
        active_config_is_published: true,
        active_config_snapshot: {
          id: publishResponse.snapshot_id,
          version: publishResponse.version,
        },
        agent_soul: {
          config_note: 'Keep the cached composer state',
          schema_version: 1,
        },
      }),
    )
  })

  it('should keep the cached composer soul after saving an agent draft', async () => {
    const consoleQuery = await loadConsoleQuery()
    const queryClient = new QueryClient()
    const invalidateQueries = vi.spyOn(queryClient, 'invalidateQueries')
    const composerQueryKey = consoleQuery.agent.byAgentId.composer.get.queryKey({
      input: {
        params: {
          agent_id: 'agent-1',
        },
      },
    })
    const cachedComposer = createComposerState({
      active_config_snapshot: {
        id: 'snapshot-1',
        version: 1,
      },
      agent_soul: {
        config_note: 'Before save',
        schema_version: 1,
      },
      runtime_ready: false,
    })
    queryClient.setQueryData<ComposerResponse>(composerQueryKey, cachedComposer)

    const mutationOptions = consoleQuery.agent.byAgentId.composer.put.mutationOptions()
    await mutationOptions.onSuccess?.(
      {
        runtime_ready: true,
        snapshot_id: 'snapshot-2',
        version: 2,
      },
      {
        params: {
          agent_id: 'agent-1',
        },
        body: {
          variant: 'agent_app',
          agent_soul: {
            config_note: 'Saved composer state',
            schema_version: 1,
          },
        },
      },
      undefined,
      createMutationContext(queryClient),
    )

    expect(invalidateQueries).toHaveBeenCalledWith({
      queryKey: consoleQuery.agent.get.key(),
    })
    expect(invalidateQueries).not.toHaveBeenCalledWith({
      queryKey: composerQueryKey,
    })
    expect(queryClient.getQueryData(composerQueryKey)).toEqual({
      ...cachedComposer,
      active_config_snapshot: {
        id: 'snapshot-2',
        version: 2,
      },
      agent_soul: {
        config_note: 'Saved composer state',
        schema_version: 1,
      },
      runtime_ready: true,
    })
  })

  it('should refetch the composer when a save left the cache without a soul', async () => {
    const consoleQuery = await loadConsoleQuery()
    const queryClient = new QueryClient()
    const invalidateQueries = vi.spyOn(queryClient, 'invalidateQueries')
    const composerQueryKey = consoleQuery.agent.byAgentId.composer.get.queryKey({
      input: {
        params: {
          agent_id: 'agent-1',
        },
      },
    })
    queryClient.setQueryData<ComposerResponse>(composerQueryKey, {
      runtime_ready: true,
    } as ComposerResponse)

    const mutationOptions = consoleQuery.agent.byAgentId.composer.put.mutationOptions()
    await mutationOptions.onSuccess?.(
      {
        runtime_ready: true,
        snapshot_id: 'snapshot-1',
        version: 1,
      },
      {
        params: {
          agent_id: 'agent-1',
        },
        body: {
          agent_soul: {
            schema_version: 1,
          },
        },
      },
      undefined,
      createMutationContext(queryClient),
    )

    expect(invalidateQueries).toHaveBeenCalledWith({
      queryKey: composerQueryKey,
    })
  })

  it('should invalidate roster lists after deleting an agent', async () => {
    const consoleQuery = await loadConsoleQuery()
    const queryClient = new QueryClient()
    const invalidateQueries = vi.spyOn(queryClient, 'invalidateQueries')
    const deletedAgent = createAgent()

    const mutationOptions = consoleQuery.agent.byAgentId.delete.mutationOptions()
    await mutationOptions.onSuccess?.(
      {},
      {
        params: {
          agent_id: deletedAgent.id,
        },
      },
      undefined,
      createMutationContext(queryClient),
    )

    expect(invalidateQueries).toHaveBeenCalledWith({
      queryKey: consoleQuery.agent.get.key(),
    })
  })
})

// Scenario: oRPC mutation defaults own shared Web app access cache behavior.
describe('consoleQuery Web app access mutation defaults', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('should invalidate access data and Agent details after updating Web app access', async () => {
    const consoleQuery = await loadConsoleQuery()
    const queryClient = new QueryClient()
    const invalidateQueries = vi.spyOn(queryClient, 'invalidateQueries')

    const mutationOptions =
      consoleQuery.enterprise.webAppAuth.updateWebAppWhitelistSubjects.mutationOptions()
    await mutationOptions.onSuccess?.(
      { message: 'updated' },
      {
        body: {
          appId: 'app-1',
          accessMode: 'private',
        },
      },
      undefined,
      createMutationContext(queryClient),
    )

    expect(invalidateQueries).toHaveBeenCalledWith({
      queryKey: consoleQuery.enterprise.webAppAuth.getWebAppAccessMode.key(),
    })
    expect(invalidateQueries).toHaveBeenCalledWith({
      queryKey: consoleQuery.enterprise.webAppAuth.getWebAppWhitelistSubjects.key(),
    })
    expect(invalidateQueries).toHaveBeenCalledWith({
      queryKey: consoleQuery.agent.byAgentId.get.key(),
    })
  })
})

// Scenario: oRPC mutation defaults own shared tag cache behavior.
describe('consoleQuery tag mutation defaults', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('should add created tags to the matching list query cache', async () => {
    const consoleQuery = await loadConsoleQuery()
    const queryClient = new QueryClient()
    const appListKey = consoleQuery.tags.get.queryKey({
      input: {
        query: {
          type: 'app',
        },
      },
    })
    const knowledgeListKey = consoleQuery.tags.get.queryKey({
      input: {
        query: {
          type: 'knowledge',
        },
      },
    })
    const existingAppTag = createTag({ id: 'tag-1', name: 'Existing' })
    const existingKnowledgeTag = createTag({
      id: 'knowledge-tag-1',
      name: 'Knowledge',
      type: 'knowledge',
    })
    const createdTag = createTag({ id: 'tag-2', name: 'Created' })

    queryClient.setQueryData(appListKey, [existingAppTag])
    queryClient.setQueryData(knowledgeListKey, [existingKnowledgeTag])

    const mutationOptions = consoleQuery.tags.post.mutationOptions()
    await mutationOptions.onSuccess?.(
      createdTag,
      {
        body: {
          name: createdTag.name,
          type: 'app',
        },
      },
      undefined,
      createMutationContext(queryClient),
    )

    expect(queryClient.getQueryData(appListKey)).toEqual([createdTag, existingAppTag])
    expect(queryClient.getQueryData(knowledgeListKey)).toEqual([existingKnowledgeTag])
  })

  it('should update matching tags across cached list queries', async () => {
    const consoleQuery = await loadConsoleQuery()
    const queryClient = new QueryClient()
    const appListKey = consoleQuery.tags.get.queryKey({
      input: {
        query: {
          type: 'app',
        },
      },
    })
    const knowledgeListKey = consoleQuery.tags.get.queryKey({
      input: {
        query: {
          type: 'knowledge',
        },
      },
    })
    const targetTag = createTag({ id: 'tag-1', name: 'Before' })
    const otherTag = createTag({ id: 'tag-2', name: 'Other' })
    const knowledgeTag = createTag({
      id: 'knowledge-tag-1',
      name: 'Knowledge',
      type: 'knowledge',
    })

    queryClient.setQueryData(appListKey, [targetTag, otherTag])
    queryClient.setQueryData(knowledgeListKey, [knowledgeTag])

    const updatedTag = createTag({
      ...targetTag,
      name: 'After',
      binding_count: '5',
    })
    const mutationOptions = consoleQuery.tags.byTagId.patch.mutationOptions()
    await mutationOptions.onSuccess?.(
      updatedTag,
      {
        params: {
          tag_id: targetTag.id,
        },
        body: {
          name: 'Ignored Client Name',
        },
      },
      undefined,
      createMutationContext(queryClient),
    )

    expect(queryClient.getQueryData(appListKey)).toEqual([updatedTag, otherTag])
    expect(queryClient.getQueryData(knowledgeListKey)).toEqual([knowledgeTag])
  })

  it('should remove deleted tags across cached list queries', async () => {
    const consoleQuery = await loadConsoleQuery()
    const queryClient = new QueryClient()
    const appListKey = consoleQuery.tags.get.queryKey({
      input: {
        query: {
          type: 'app',
        },
      },
    })
    const knowledgeListKey = consoleQuery.tags.get.queryKey({
      input: {
        query: {
          type: 'knowledge',
        },
      },
    })
    const deletedTag = createTag({ id: 'tag-1', name: 'Delete me' })
    const remainingTag = createTag({ id: 'tag-2', name: 'Keep me' })
    const knowledgeTag = createTag({
      id: 'knowledge-tag-1',
      name: 'Knowledge',
      type: 'knowledge',
    })

    queryClient.setQueryData(appListKey, [deletedTag, remainingTag])
    queryClient.setQueryData(knowledgeListKey, [knowledgeTag])

    const mutationOptions = consoleQuery.tags.byTagId.delete.mutationOptions()
    await mutationOptions.onSuccess?.(
      undefined,
      {
        params: {
          tag_id: deletedTag.id,
        },
      },
      undefined,
      createMutationContext(queryClient),
    )

    expect(queryClient.getQueryData(appListKey)).toEqual([remainingTag])
    expect(queryClient.getQueryData(knowledgeListKey)).toEqual([knowledgeTag])
  })
})

// Scenario: oRPC mutation defaults own shared API Extension cache behavior.
describe('consoleQuery apiBasedExtension mutation defaults', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('should add created API Extension to the list query cache', async () => {
    const consoleQuery = await loadConsoleQuery()
    const queryClient = new QueryClient()
    const listKey = consoleQuery.apiBasedExtension.get.queryKey()
    const existingExtension = createApiBasedExtension({ id: 'extension-1', name: 'Existing' })
    const createdExtension = createApiBasedExtension({ id: 'extension-2', name: 'Created' })

    queryClient.setQueryData(listKey, [existingExtension])

    const mutationOptions = consoleQuery.apiBasedExtension.post.mutationOptions()
    await mutationOptions.onSuccess?.(
      createdExtension,
      {
        body: {
          name: createdExtension.name,
          api_endpoint: createdExtension.api_endpoint,
          api_key: createdExtension.api_key,
        },
      },
      undefined,
      createMutationContext(queryClient),
    )

    expect(queryClient.getQueryData(listKey)).toEqual([createdExtension, existingExtension])
  })

  it('should update matching API Extension in the list query cache', async () => {
    const consoleQuery = await loadConsoleQuery()
    const queryClient = new QueryClient()
    const listKey = consoleQuery.apiBasedExtension.get.queryKey()
    const targetExtension = createApiBasedExtension({ id: 'extension-1', name: 'Before' })
    const otherExtension = createApiBasedExtension({ id: 'extension-2', name: 'Other' })
    const updatedExtension = createApiBasedExtension({ ...targetExtension, name: 'After' })

    queryClient.setQueryData(listKey, [targetExtension, otherExtension])

    const mutationOptions = consoleQuery.apiBasedExtension.byId.post.mutationOptions()
    await mutationOptions.onSuccess?.(
      updatedExtension,
      {
        params: {
          id: targetExtension.id,
        },
        body: {
          name: 'Ignored Client Name',
          api_endpoint: targetExtension.api_endpoint,
          api_key: '[__HIDDEN__]',
        },
      },
      undefined,
      createMutationContext(queryClient),
    )

    expect(queryClient.getQueryData(listKey)).toEqual([updatedExtension, otherExtension])
  })

  it('should remove deleted API Extension from the list query cache', async () => {
    const consoleQuery = await loadConsoleQuery()
    const queryClient = new QueryClient()
    const listKey = consoleQuery.apiBasedExtension.get.queryKey()
    const deletedExtension = createApiBasedExtension({ id: 'extension-1', name: 'Delete me' })
    const remainingExtension = createApiBasedExtension({ id: 'extension-2', name: 'Keep me' })

    queryClient.setQueryData(listKey, [deletedExtension, remainingExtension])

    const mutationOptions = consoleQuery.apiBasedExtension.byId.delete.mutationOptions()
    await mutationOptions.onSuccess?.(
      {},
      {
        params: {
          id: deletedExtension.id,
        },
      },
      undefined,
      createMutationContext(queryClient),
    )

    expect(queryClient.getQueryData(listKey)).toEqual([remainingExtension])
  })
})
