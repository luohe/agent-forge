import type { BulkAuthorizeResult } from '@/service/bulk-login-binding'
import { toast } from '@langgenius/dify-ui/toast'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { BulkAuthorizeAction } from '../openapi-authorization-modal/bulk-authorize-action'

const mockMutateAsync = vi.fn()

vi.mock('@langgenius/dify-ui/toast', () => ({
  toast: {
    success: vi.fn(),
    warning: vi.fn(),
    error: vi.fn(),
  },
}))

vi.mock('@/service/bulk-login-binding', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/service/bulk-login-binding')>()
  return {
    ...actual,
    useScopeBulkAuthorize: () => ({
      mutateAsync: mockMutateAsync,
      isPending: false,
    }),
  }
})

const BUTTON_LABEL = 'agentV2.agentDetail.access.scopeBulkAuthorize.label'
const FAILURE_TITLE = 'agentV2.agentDetail.access.scopeBulkAuthorize.failureList.title'

const resultOf = (overrides: Partial<BulkAuthorizeResult> = {}): BulkAuthorizeResult => ({
  summary: { total_rows: 2, succeeded: 2, failed: 0, duration_ms: 12 },
  succeeded: [],
  failed: [],
  ...overrides,
})

const renderAction = () => render(<BulkAuthorizeAction appId="app-1" kind="service_api" />)

describe('BulkAuthorizeAction', () => {
  beforeEach(() => vi.clearAllMocks())

  it('全成功 → 成功 toast,不展开失败行列表', async () => {
    mockMutateAsync.mockResolvedValue(resultOf())
    renderAction()

    await userEvent.click(screen.getByRole('button', { name: BUTTON_LABEL }))

    expect(mockMutateAsync).toHaveBeenCalledWith({ appId: 'app-1', kind: 'service_api' })
    await waitFor(() => {
      expect(toast.success).toHaveBeenCalledWith(
        'agentV2.agentDetail.access.scopeBulkAuthorize.success:{"count":2}',
      )
    })
    expect(screen.queryByText(new RegExp(FAILURE_TITLE))).not.toBeInTheDocument()
  })

  it('部分失败 → warning toast + 失败行列表(tool/domain/reason),重试再发请求', async () => {
    mockMutateAsync.mockResolvedValue(
      resultOf({
        summary: { total_rows: 2, succeeded: 1, failed: 1, duration_ms: 12 },
        failed: [
          {
            scope_type: 'service_api',
            scope_id: 'svc-1',
            tool_id: 'tool-1',
            tool_title: 'Inventory API',
            registered_domain: 'api.example.com',
            reason_code: 'missing_cookie',
            message: 'cookie SESSION not found',
          },
        ],
      }),
    )
    renderAction()

    await userEvent.click(screen.getByRole('button', { name: BUTTON_LABEL }))

    expect(await screen.findByText(/Inventory API/)).toBeInTheDocument()
    expect(screen.getByText(/api\.example\.com/)).toBeInTheDocument()
    expect(screen.getByText(/missing_cookie/)).toBeInTheDocument()
    expect(toast.warning).toHaveBeenCalledWith(
      'agentV2.agentDetail.access.scopeBulkAuthorize.partial:{"success":1,"fail":1}',
    )

    await userEvent.click(screen.getByRole('button', { name: 'common.operation.retry' }))
    expect(mockMutateAsync).toHaveBeenCalledTimes(2)
  })

  it('整轮 400 → error toast 服务端 message,不展开失败行', async () => {
    mockMutateAsync.mockRejectedValue(
      new Response(JSON.stringify({ code: 'invalid_param', message: 'scope 下无可授权行' }), {
        status: 400,
      }),
    )
    renderAction()

    await userEvent.click(screen.getByRole('button', { name: BUTTON_LABEL }))

    await waitFor(() => {
      expect(toast.error).toHaveBeenCalledWith('scope 下无可授权行')
    })
    expect(screen.queryByText(new RegExp(FAILURE_TITLE))).not.toBeInTheDocument()
  })

  it('非 Response 错误 → error toast 兜底文案', async () => {
    mockMutateAsync.mockRejectedValue(new Error('boom'))
    renderAction()

    await userEvent.click(screen.getByRole('button', { name: BUTTON_LABEL }))

    await waitFor(() => {
      expect(toast.error).toHaveBeenCalledWith(
        'agentV2.agentDetail.access.scopeBulkAuthorize.error',
      )
    })
  })
})
