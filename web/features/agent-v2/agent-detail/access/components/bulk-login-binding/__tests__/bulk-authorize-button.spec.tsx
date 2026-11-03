import type { BulkAuthorizeResult, BulkAuthorizeRowFailure } from '@/service/bulk-login-binding'
import { toast } from '@langgenius/dify-ui/toast'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { BulkAuthorizeButton } from '../bulk-authorize-button'

const authorizeFn = vi.fn<() => Promise<BulkAuthorizeResult>>()
let mockPending = false

vi.mock('@/service/bulk-login-binding', async () => {
  const actual = await vi.importActual<typeof import('@/service/bulk-login-binding')>(
    '@/service/bulk-login-binding',
  )
  return {
    ...actual,
    useBulkAuthorizeLoginBindings: () => ({ mutateAsync: authorizeFn, isPending: mockPending }),
    useBulkLoginBindingConfig: () => ({ data: null }),
  }
})

vi.mock('@langgenius/dify-ui/toast', () => ({
  toast: { success: vi.fn(), warning: vi.fn(), error: vi.fn() },
}))

const buildFailure = (
  overrides: Partial<BulkAuthorizeRowFailure> = {},
): BulkAuthorizeRowFailure => ({
  scope_type: 'service_api',
  scope_id: 'app-1',
  tool_id: 'tool-1',
  tool_title: 'Tool One',
  registered_domain: 'alpha.io',
  reason_code: 'missing_cookie',
  message: 'missing cookie: thor',
  ...overrides,
})

const buildResult = (overrides: Partial<BulkAuthorizeResult> = {}): BulkAuthorizeResult => ({
  summary: { total_rows: 2, succeeded: 2, failed: 0, duration_ms: 12 },
  succeeded: [],
  failed: [],
  ...overrides,
})

const errorWithBody = (body: { code: string; message?: string }, status = 400) =>
  Object.assign(new Error(body.message ?? body.code), {
    status,
    json: async () => body,
  })

describe('BulkAuthorizeButton (一键授权主按钮)', () => {
  beforeEach(() => {
    authorizeFn.mockReset()
    mockPending = false
    vi.clearAllMocks()
  })

  it('全部成功 → toast 成功摘要,结果回调透出,不弹失败列表所需的行', async () => {
    const user = userEvent.setup()
    const onNeedsConfig = vi.fn()
    const onResult = vi.fn()
    const result = buildResult()
    authorizeFn.mockResolvedValue(result)
    render(<BulkAuthorizeButton appId="app-1" onNeedsConfig={onNeedsConfig} onResult={onResult} />)

    await user.click(screen.getByRole('button', { name: /bulkLoginBinding.button.label/ }))

    await waitFor(() => {
      expect(toast.success).toHaveBeenCalledWith(
        expect.stringContaining('bulkLoginBinding.result.success'),
      )
    })
    expect(onResult).toHaveBeenCalledWith(result)
    expect(onNeedsConfig).not.toHaveBeenCalled()
  })

  it('部分失败 → toast 警示摘要,结果回调透出', async () => {
    const user = userEvent.setup()
    const result = buildResult({
      summary: { total_rows: 3, succeeded: 2, failed: 1, duration_ms: 34 },
      failed: [buildFailure()],
    })
    authorizeFn.mockResolvedValue(result)
    render(<BulkAuthorizeButton appId="app-1" onNeedsConfig={vi.fn()} onResult={vi.fn()} />)

    await user.click(screen.getByRole('button', { name: /bulkLoginBinding.button.label/ }))

    await waitFor(() => {
      expect(toast.warning).toHaveBeenCalledWith(
        expect.stringContaining('bulkLoginBinding.result.partial'),
      )
    })
  })

  it('404 bulk_config_missing → 提示先配置并回调开启配置 Modal', async () => {
    const user = userEvent.setup()
    const onNeedsConfig = vi.fn()
    authorizeFn.mockRejectedValue(errorWithBody({ code: 'bulk_config_missing', message: 'x' }, 404))
    render(<BulkAuthorizeButton appId="app-1" onNeedsConfig={onNeedsConfig} onResult={vi.fn()} />)

    await user.click(screen.getByRole('button', { name: /bulkLoginBinding.button.label/ }))

    await waitFor(() => {
      expect(toast.error).toHaveBeenCalledWith(
        expect.stringContaining('bulkLoginBinding.result.needConfig'),
      )
    })
    expect(onNeedsConfig).toHaveBeenCalledTimes(1)
  })

  it('400 bulk_disabled → toast 停用提示,不打开配置 Modal', async () => {
    const user = userEvent.setup()
    const onNeedsConfig = vi.fn()
    authorizeFn.mockRejectedValue(errorWithBody({ code: 'bulk_disabled' }, 400))
    render(<BulkAuthorizeButton appId="app-1" onNeedsConfig={onNeedsConfig} onResult={vi.fn()} />)

    await user.click(screen.getByRole('button', { name: /bulkLoginBinding.button.label/ }))

    await waitFor(() => {
      expect(toast.error).toHaveBeenCalledWith(
        expect.stringContaining('bulkLoginBinding.result.disabled'),
      )
    })
    expect(onNeedsConfig).not.toHaveBeenCalled()
  })

  it('403 → toast 无权限提示 (M6: 前端不做可见性/禁用控制)', async () => {
    const user = userEvent.setup()
    authorizeFn.mockRejectedValue(errorWithBody({ code: 'forbidden' }, 403))
    render(<BulkAuthorizeButton appId="app-1" onNeedsConfig={vi.fn()} onResult={vi.fn()} />)

    await user.click(screen.getByRole('button', { name: /bulkLoginBinding.button.label/ }))

    await waitFor(() => {
      expect(toast.error).toHaveBeenCalledWith(
        expect.stringContaining('bulkLoginBinding.result.forbidden'),
      )
    })
  })

  it('isPending 时按钮禁用,避免重复触发', () => {
    mockPending = true
    render(<BulkAuthorizeButton appId="app-1" onNeedsConfig={vi.fn()} onResult={vi.fn()} />)

    // TooltipTrigger 包装下 disabled 落到 aria-disabled + data-disabled (base-ui 行为)。
    expect(screen.getByRole('button', { name: /bulkLoginBinding.button.label/ })).toHaveAttribute(
      'aria-disabled',
      'true',
    )
  })
})
