import type { ReactNode } from 'react'
import type { BulkAuthorizeResult } from './bulk-login-binding'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderHook, waitFor } from '@testing-library/react'
// oxlint-disable-next-line no-restricted-imports -- Spec asserts the transport call boundary; production code stays behind the feature adapter.
import { post } from '@/service/base'
import { offlineLoginBindingEligibilityKey } from '@/service/offline-login-bindings'
import { triggerLoginBindingEligibilityKey } from '@/service/trigger-login-bindings'
import { useScopeBulkAuthorize } from './bulk-login-binding'

vi.mock('@/service/base', () => ({
  get: vi.fn(),
  post: vi.fn(),
  put: vi.fn(),
  del: vi.fn(),
}))

const mockPost = vi.mocked(post)

const APP_ID = 'app-1'

const RESULT: BulkAuthorizeResult = {
  summary: { total_rows: 2, succeeded: 1, failed: 1, duration_ms: 12 },
  succeeded: [],
  failed: [],
}

const createWrapper = (queryClient: QueryClient) => {
  return ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  )
}

const renderScopeAuthorize = () => {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const invalidateSpy = vi.spyOn(queryClient, 'invalidateQueries')
  const { result } = renderHook(() => useScopeBulkAuthorize(), {
    wrapper: createWrapper(queryClient),
  })
  return { result, invalidateSpy }
}

describe('useScopeBulkAuthorize (v3.5, 决策 12)', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mockPost.mockResolvedValue(RESULT)
  })

  it('service_api kind 打向 service-api 段且只失效 service-api eligibility 前缀', async () => {
    const { result, invalidateSpy } = renderScopeAuthorize()

    await result.current.mutateAsync({ appId: APP_ID, kind: 'service_api' })

    expect(mockPost).toHaveBeenCalledWith(
      `/apps/${APP_ID}/offline-login-bindings/bulk-authorize/service-api`,
    )
    expect(invalidateSpy).toHaveBeenCalledTimes(1)
    expect(invalidateSpy).toHaveBeenCalledWith({
      queryKey: [offlineLoginBindingEligibilityKey(APP_ID)[0]],
    })
  })

  it('trigger kind 打向 triggers 段且只失效 trigger eligibility 前缀', async () => {
    const { result, invalidateSpy } = renderScopeAuthorize()

    await result.current.mutateAsync({ appId: APP_ID, kind: 'trigger' })

    expect(mockPost).toHaveBeenCalledWith(
      `/apps/${APP_ID}/offline-login-bindings/bulk-authorize/triggers`,
    )
    expect(invalidateSpy).toHaveBeenCalledTimes(1)
    expect(invalidateSpy).toHaveBeenCalledWith({
      queryKey: [triggerLoginBindingEligibilityKey(APP_ID, '')[0]],
    })
  })

  it('空 scope 400 → 错误原样上抛,不做有效性失效', async () => {
    mockPost.mockRejectedValue(
      new Response(JSON.stringify({ code: 'invalid_param' }), { status: 400 }),
    )
    const { result, invalidateSpy } = renderScopeAuthorize()

    await expect(
      result.current.mutateAsync({ appId: APP_ID, kind: 'trigger' }),
    ).rejects.toBeInstanceOf(Response)

    await waitFor(() => {
      expect(result.current.isError).toBe(true)
    })
    expect(invalidateSpy).not.toHaveBeenCalled()
  })
})
