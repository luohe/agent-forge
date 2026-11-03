import type {
  BulkAuthorizePolicyChoice,
  BulkAuthorizeResult,
  BulkAuthorizeRowFailure,
} from '@/service/bulk-login-binding'
import type { AppTrigger } from '@/service/use-tools'
import { toast } from '@langgenius/dify-ui/toast'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { BulkResultSummary } from '../bulk-result-summary'

const previewServiceFn = vi.fn()
const confirmServiceFn = vi.fn()
const previewTriggerFn = vi.fn()
const confirmTriggerFn = vi.fn()

let mockServiceEligibility: object | undefined
let mockTriggerEligibility: object | undefined
let mockTriggers: AppTrigger[] = []

vi.mock('@/service/offline-login-bindings', async () => {
  const actual = await vi.importActual<typeof import('@/service/offline-login-bindings')>(
    '@/service/offline-login-bindings',
  )
  return {
    ...actual,
    useOfflineLoginBindingEligibility: () => ({ data: mockServiceEligibility }),
    usePreviewOfflineLoginBinding: () => ({ mutateAsync: previewServiceFn }),
    useConfirmOfflineLoginBinding: () => ({ mutateAsync: confirmServiceFn }),
  }
})

vi.mock('@/service/trigger-login-bindings', async () => {
  const actual = await vi.importActual<typeof import('@/service/trigger-login-bindings')>(
    '@/service/trigger-login-bindings',
  )
  return {
    ...actual,
    useTriggerLoginBindingEligibility: () => ({ data: mockTriggerEligibility }),
    usePreviewTriggerLoginBinding: () => ({ mutateAsync: previewTriggerFn }),
    useConfirmTriggerLoginBinding: () => ({ mutateAsync: confirmTriggerFn }),
  }
})

vi.mock('@/service/use-tools', async () => {
  const actual = await vi.importActual<typeof import('@/service/use-tools')>('@/service/use-tools')
  return {
    ...actual,
    useAppTriggers: () => ({ data: { data: mockTriggers } }),
  }
})

vi.mock('@langgenius/dify-ui/toast', () => ({
  toast: { success: vi.fn(), error: vi.fn() },
}))

const eligibilityRow = (toolId: string, domain: string, declarationType: string) => ({
  tool_id: toolId,
  tool_title: `${toolId} title`,
  tool_index: 0,
  registered_domain: domain,
  declaration_type: declarationType,
  cookie_name: 'thor',
  cookie_natural_ttl_seconds: null,
  cookie_natural_expires_at: null,
  current_binding: null,
})

const serviceApiRow = buildFailure({
  scope_type: 'service_api',
  scope_id: 'app-1',
  tool_id: 'tool-1',
  tool_title: 'Tool One',
  registered_domain: 'alpha.io',
  reason_code: 'missing_cookie',
  message: 'missing cookie: thor',
})

const triggerRow = buildFailure({
  scope_type: 'trigger',
  scope_id: 'trg-1',
  tool_id: 'tool-2',
  tool_title: 'Tool Two',
  registered_domain: 'beta.io',
  reason_code: 'target_rejected',
  message: '状态码: 401',
})

function buildResult(failed: BulkAuthorizeRowFailure[]): BulkAuthorizeResult {
  return {
    summary: {
      total_rows: failed.length + 2,
      succeeded: 2,
      failed: failed.length,
      duration_ms: 42,
    },
    succeeded: [],
    failed,
  }
}

function buildFailure(overrides: Partial<BulkAuthorizeRowFailure>): BulkAuthorizeRowFailure {
  return {
    scope_type: 'service_api',
    scope_id: 'app-1',
    tool_id: 'tool-1',
    tool_title: 'Tool One',
    registered_domain: 'alpha.io',
    reason_code: 'missing_cookie',
    message: 'missing cookie: thor',
    ...overrides,
  }
}

/** v2:重试策略来自提交快照 policyChoices,按行独立 (不再回读全局配置)。 */
const policyChoices: ReadonlyMap<string, BulkAuthorizePolicyChoice> = new Map([
  ['service_api:app-1:tool-1:alpha.io', { user_expires_policy: 'custom_days', custom_days: 30 }],
  ['trigger:trg-1:tool-2:beta.io', { user_expires_policy: 'follow_cookie', custom_days: null }],
])

describe('BulkResultSummary (失败明细列表 + 单行重试, v2 行级策略)', () => {
  beforeEach(() => {
    mockServiceEligibility = { data: [eligibilityRow('tool-1', 'alpha.io', 'forward')] }
    mockTriggerEligibility = { data: [eligibilityRow('tool-2', 'beta.io', 'exchange')] }
    mockTriggers = [
      { id: 'trg-1', trigger_type: 'trigger-schedule', title: '每天抓数' } as AppTrigger,
    ]
    previewServiceFn.mockReset().mockResolvedValue({ preview_token: 'tok-svc' })
    confirmServiceFn.mockReset().mockResolvedValue({})
    previewTriggerFn.mockReset().mockResolvedValue({ preview_token: 'tok-trg' })
    confirmTriggerFn.mockReset().mockResolvedValue({})
    vi.clearAllMocks()
  })

  it('渲染失败行:scope 标题 + 工具 + 域名 + 原因文案(trigger 有标题映射)', () => {
    const onOpenChange = vi.fn()
    render(
      <BulkResultSummary
        appId="app-1"
        result={buildResult([serviceApiRow, triggerRow])}
        policyChoices={policyChoices}
        open
        onOpenChange={onOpenChange}
      />,
    )

    expect(screen.getByText('[service_api] Tool One · alpha.io')).toBeInTheDocument()
    expect(screen.getByText('[trigger: 每天抓数] Tool Two · beta.io')).toBeInTheDocument()
    expect(screen.getByText(/reasonMissingCookie/)).toBeInTheDocument()
    expect(screen.getByText(/reasonTargetRejected/)).toBeInTheDocument()
  })

  it('service_api 行重试 :service 版 preview → confirm,策略沿用该行提交值,成功后行移除,清空则自动关闭', async () => {
    const user = userEvent.setup()
    const onOpenChange = vi.fn()
    render(
      <BulkResultSummary
        appId="app-1"
        result={buildResult([serviceApiRow])}
        policyChoices={policyChoices}
        open
        onOpenChange={onOpenChange}
      />,
    )

    await user.click(screen.getByRole('button', { name: /failureList.retry/ }))

    await waitFor(() => {
      expect(previewServiceFn).toHaveBeenCalledWith({
        appId: 'app-1',
        payload: {
          tool_id: 'tool-1',
          declaration_type: 'forward',
          registered_domain: 'alpha.io',
        },
      })
    })
    expect(confirmServiceFn).toHaveBeenCalledWith({
      appId: 'app-1',
      payload: { preview_token: 'tok-svc', user_expires_policy: 'custom_days', custom_days: 30 },
    })
    // 重试成功 → 行移除;列表清空 → 自动关闭 Modal
    await waitFor(() => {
      expect(screen.queryByText('[service_api] Tool One · alpha.io')).not.toBeInTheDocument()
    })
    await waitFor(() => {
      expect(onOpenChange).toHaveBeenCalledWith(false)
    })
  })

  it('trigger 行重试 :trigger 版 hooks,该行为 follow_cookie → confirm 不带 custom_days', async () => {
    const user = userEvent.setup()
    render(
      <BulkResultSummary
        appId="app-1"
        result={buildResult([triggerRow])}
        policyChoices={policyChoices}
        open
        onOpenChange={vi.fn()}
      />,
    )

    await user.click(screen.getByRole('button', { name: /failureList.retry/ }))

    await waitFor(() => {
      expect(previewTriggerFn).toHaveBeenCalledWith({
        appId: 'app-1',
        triggerId: 'trg-1',
        payload: {
          tool_id: 'tool-2',
          declaration_type: 'exchange',
          registered_domain: 'beta.io',
        },
      })
    })
    expect(confirmTriggerFn).toHaveBeenCalledWith({
      appId: 'app-1',
      triggerId: 'trg-1',
      payload: {
        preview_token: 'tok-trg',
        user_expires_policy: 'follow_cookie',
        custom_days: null,
      },
    })
  })

  it('policyChoices 缺失行 → 退化 follow_cookie 兜底 (防御性)', async () => {
    const user = userEvent.setup()
    render(
      <BulkResultSummary
        appId="app-1"
        result={buildResult([serviceApiRow])}
        policyChoices={null}
        open
        onOpenChange={vi.fn()}
      />,
    )

    await user.click(screen.getByRole('button', { name: /failureList.retry/ }))

    await waitFor(() => {
      expect(confirmServiceFn).toHaveBeenCalledWith({
        appId: 'app-1',
        payload: {
          preview_token: 'tok-svc',
          user_expires_policy: 'follow_cookie',
          custom_days: null,
        },
      })
    })
  })

  it('重试失败 → 行保留并 toast 错误;全部移除后自动关闭 Modal', async () => {
    const user = userEvent.setup()
    const onOpenChange = vi.fn()
    previewServiceFn.mockRejectedValue(
      Object.assign(new Error('boom'), {
        json: async () => ({ code: 'target_login_failed', message: 'still broken' }),
      }),
    )
    render(
      <BulkResultSummary
        appId="app-1"
        result={buildResult([serviceApiRow])}
        policyChoices={policyChoices}
        open
        onOpenChange={onOpenChange}
      />,
    )

    await user.click(screen.getByRole('button', { name: /failureList.retry/ }))

    await waitFor(() => {
      expect(toast.error).toHaveBeenCalledWith('still broken')
    })
    expect(screen.getByText('[service_api] Tool One · alpha.io')).toBeInTheDocument()
    expect(onOpenChange).not.toHaveBeenCalledWith(false)
  })
})
