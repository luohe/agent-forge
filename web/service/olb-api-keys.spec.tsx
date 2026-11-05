import type { ReactNode } from 'react'
import type { OlbApiKeyItem } from './olb-api-keys'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderHook, waitFor } from '@testing-library/react'
// oxlint-disable-next-line no-restricted-imports -- Spec asserts the transport call boundary; production code stays behind the feature adapter.
import { del, get, post } from '@/service/base'
import {
  OLB_API_KEY_TYPE,
  olbApiKeysQueryKey,
  parseOlbApiKeyError,
  useCreateOlbApiKey,
  useDeleteOlbApiKey,
  useOlbApiKeys,
} from './olb-api-keys'

vi.mock('@/service/base', () => ({
  get: vi.fn(),
  post: vi.fn(),
  put: vi.fn(),
  del: vi.fn(),
}))

const mockGet = vi.mocked(get)
const mockPost = vi.mocked(post)
const mockDel = vi.mocked(del)

const APP_ID = 'app-1'

const olbKey = (overrides: Partial<OlbApiKeyItem> = {}): OlbApiKeyItem => ({
  id: 'key-1',
  token: 'olb-secret-token-xyz',
  type: OLB_API_KEY_TYPE,
  name: null,
  last_used_at: null,
  created_at: 1700000000,
  ...overrides,
})

const renderServiceHook = <T,>(hook: () => T) => {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const invalidateSpy = vi.spyOn(queryClient, 'invalidateQueries')
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  )
  return { ...renderHook(hook, { wrapper }), invalidateSpy }
}

describe('useOlbApiKeys', () => {
  beforeEach(() => vi.clearAllMocks())

  it('list 响应按 type 过滤,只留下 olb- key', async () => {
    mockGet.mockResolvedValue({
      data: [
        olbKey({ id: 'o1', token: 'olb-Ab3d****' }),
        olbKey({ id: 'a1', type: 'app', token: 'app-xxxx' }),
        olbKey({ id: 'o2', type: OLB_API_KEY_TYPE }),
      ],
    })

    const { result } = renderServiceHook(() => useOlbApiKeys(APP_ID))
    await waitFor(() => expect(result.current.isSuccess).toBe(true))

    expect(mockGet).toHaveBeenCalledWith(`/apps/${APP_ID}/api-keys?type=${OLB_API_KEY_TYPE}`)
    expect(result.current.data?.map((key) => key.id)).toEqual(['o1', 'o2'])
  })
})

describe('useCreateOlbApiKey', () => {
  beforeEach(() => vi.clearAllMocks())

  it('body 只带 type(未给 name)且成功返回一次性完整 token', async () => {
    mockPost.mockResolvedValue(olbKey())
    const { result, invalidateSpy } = renderServiceHook(() => useCreateOlbApiKey())

    const created = await result.current.mutateAsync({ appId: APP_ID })

    expect(mockPost).toHaveBeenCalledWith(`/apps/${APP_ID}/api-keys`, {
      body: { type: OLB_API_KEY_TYPE },
    })
    expect(created.token).toBe('olb-secret-token-xyz')
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: olbApiKeysQueryKey(APP_ID) })
  })

  it('name 去首尾空白后随 body 上传', async () => {
    mockPost.mockResolvedValue(olbKey({ name: 'ci-refresh' }))
    const { result } = renderServiceHook(() => useCreateOlbApiKey())

    await result.current.mutateAsync({ appId: APP_ID, name: '  ci-refresh  ' })

    expect(mockPost).toHaveBeenCalledWith(`/apps/${APP_ID}/api-keys`, {
      body: { type: OLB_API_KEY_TYPE, name: 'ci-refresh' },
    })
  })
})

describe('useDeleteOlbApiKey', () => {
  beforeEach(() => vi.clearAllMocks())

  it('调 DELETE /api-keys/<id> 并失效列表', async () => {
    mockDel.mockResolvedValue(undefined)
    const { result, invalidateSpy } = renderServiceHook(() => useDeleteOlbApiKey())

    await result.current.mutateAsync({ appId: APP_ID, apiKeyId: 'key-9' })

    expect(mockDel).toHaveBeenCalledWith(`/apps/${APP_ID}/api-keys/key-9`)
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: olbApiKeysQueryKey(APP_ID) })
  })
})

describe('parseOlbApiKeyError', () => {
  it('Response 错误取出 wire code / message', async () => {
    const error = new Response(
      JSON.stringify({ code: 'max_keys_exceeded', message: 'too many keys' }),
      { status: 400 },
    )
    await expect(parseOlbApiKeyError(error)).resolves.toEqual({
      code: 'max_keys_exceeded',
      message: 'too many keys',
    })
  })

  it('非 Response 返回 null', async () => {
    await expect(parseOlbApiKeyError(new Error('boom'))).resolves.toBeNull()
  })

  it('Response body 非 JSON 时返回空对象', async () => {
    await expect(parseOlbApiKeyError(new Response('not-json', { status: 500 }))).resolves.toEqual(
      {},
    )
  })
})
