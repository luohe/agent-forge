import type { BulkAuthorizeSettings } from '../settings-store'
import type { BulkAuthorizeResult } from '@/service/bulk-login-binding'
import type { AppTrigger } from '@/service/use-tools'
import { toast } from '@langgenius/dify-ui/toast'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { BulkAuthorizeModal } from '../bulk-authorize-modal'

const authorizeFn = vi.fn()
const saveSettingsFn = vi.fn()

let mockServiceEligibility: object | undefined
let mockTriggerEligibilities: object[] = []
let mockTriggers: AppTrigger[] = []
let mockStoredSettings: BulkAuthorizeSettings | undefined

vi.mock('../settings-store', () => ({
  useBulkAuthorizeSettings: () => mockStoredSettings,
  useSaveBulkAuthorizeSettings: () => saveSettingsFn,
}))

vi.mock('@/service/bulk-login-binding', async () => {
  const actual = await vi.importActual<typeof import('@/service/bulk-login-binding')>(
    '@/service/bulk-login-binding',
  )
  return {
    ...actual,
    useBulkAuthorizeLoginBindings: () => ({ mutateAsync: authorizeFn, isPending: false }),
  }
})

vi.mock('@/service/offline-login-bindings', async () => {
  const actual = await vi.importActual<typeof import('@/service/offline-login-bindings')>(
    '@/service/offline-login-bindings',
  )
  return {
    ...actual,
    useOfflineLoginBindingEligibility: () => ({ data: mockServiceEligibility }),
  }
})

vi.mock('@/service/trigger-login-bindings', async () => {
  const actual = await vi.importActual<typeof import('@/service/trigger-login-bindings')>(
    '@/service/trigger-login-bindings',
  )
  return {
    ...actual,
    useTriggerLoginBindingEligibilityMany: () => mockTriggerEligibilities,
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
  toast: { success: vi.fn(), error: vi.fn(), warning: vi.fn() },
}))

const eligibilityRow = (
  toolId: string,
  domain: string,
  declarationType: string,
  overrides: Record<string, unknown> = {},
): Record<string, unknown> => ({
  tool_id: toolId,
  tool_title: `${toolId} title`,
  tool_index: 0,
  registered_domain: domain,
  declaration_type: declarationType,
  cookie_name: 'thor',
  cookie_natural_ttl_seconds: 3600,
  cookie_natural_expires_at: null,
  current_binding: null,
  ...overrides,
})

const buildResult = (overrides: Partial<BulkAuthorizeResult> = {}): BulkAuthorizeResult => ({
  summary: { total_rows: 3, succeeded: 3, failed: 0, duration_ms: 7 },
  succeeded: [],
  failed: [],
  ...overrides,
})

const followCookieRadios = () => screen.getAllByRole('radio', { name: /policyFollowCookie/ })
const customDaysRadios = () => screen.getAllByRole('radio', { name: /policyCustomDays/ })
const daysFieldOf = (toolTitle: string) =>
  screen.getByLabelText(new RegExp(`policyCustomDays — ${toolTitle}`)) as HTMLInputElement
const rowCheckbox = (toolTitle: string, domain: string) =>
  screen.getByRole('checkbox', { name: `${toolTitle} · ${domain}` })

const seedRows = () => {
  mockServiceEligibility = {
    data: [
      // forward + 自然寿命已知 + 无 binding → 默认 follow_cookie
      eligibilityRow('tool-1', 'alpha.io', 'forward'),
      // exchange → v2.1 乐观放开 follow_cookie;binding 的 follow_cookie 原样回源
      eligibilityRow('tool-2', 'beta.io', 'exchange', {
        cookie_natural_ttl_seconds: null,
        current_binding: { user_expires_policy: 'follow_cookie', custom_days: null },
      }),
    ],
  }
  mockTriggers = [
    { id: 'trg-1', trigger_type: 'trigger-schedule', title: '每天抓数' } as AppTrigger,
  ]
  mockTriggerEligibilities = [
    {
      data: {
        data: [
          // 已绑定 custom_days=45 → 回显
          eligibilityRow('tool-3', 'gamma.io', 'forward', {
            cookie_natural_ttl_seconds: 7200,
            current_binding: { user_expires_policy: 'custom_days', custom_days: 45 },
          }),
        ],
      },
    },
  ]
}

describe('BulkAuthorizeModal (v2 选择式授权弹窗)', () => {
  beforeEach(() => {
    seedRows()
    authorizeFn.mockReset().mockResolvedValue(buildResult())
    mockStoredSettings = undefined
    saveSettingsFn.mockReset()
    vi.clearAllMocks()
  })

  it('聚合 service_api + trigger 行;默认全选;初始策略回源行 binding', () => {
    render(<BulkAuthorizeModal appId="app-1" open onOpenChange={vi.fn()} onSubmitted={vi.fn()} />)

    expect(screen.getByText('[service_api] tool-1 title · alpha.io')).toBeInTheDocument()
    expect(screen.getByText('[service_api] tool-2 title · beta.io')).toBeInTheDocument()
    expect(screen.getByText('[trigger: 每天抓数] tool-3 title · gamma.io')).toBeInTheDocument()
    for (const checkbox of screen.getAllByRole('checkbox')) {
      expect(checkbox).toHaveAttribute('aria-checked', 'true')
    }
    // tool-1: follow_cookie 可选且默认选中 (dify-ui Radio 是 aria-disabled 形态,非原生 disabled)
    expect(followCookieRadios()[0]).toHaveAttribute('aria-checked', 'true')
    expect(followCookieRadios()[0]).not.toHaveAttribute('aria-disabled', 'true')
    // tool-2: exchange → follow_cookie 乐观放开 (v2.1),binding 回源 follow_cookie + 降级提示
    expect(followCookieRadios()[1]).not.toHaveAttribute('aria-disabled', 'true')
    expect(followCookieRadios()[1]).toHaveAttribute('aria-checked', 'true')
    expect(screen.getByText(/authorizeModal.followCookieDegradedHint/)).toBeInTheDocument()
    // tool-3: 既有 binding custom_days=45 → 回显
    expect(customDaysRadios()[2]).toHaveAttribute('aria-checked', 'true')
    expect(daysFieldOf('tool-3 title').value).toBe('45')
  })

  it('exchange 无 binding 行: 默认 follow_cookie + 降级提示;切 custom_days 后提示消失', async () => {
    mockServiceEligibility = {
      data: [
        eligibilityRow('tool-9', 'delta.io', 'exchange', { cookie_natural_ttl_seconds: null }),
      ],
    }
    mockTriggers = []
    mockTriggerEligibilities = []
    const user = userEvent.setup()
    render(<BulkAuthorizeModal appId="app-1" open onOpenChange={vi.fn()} onSubmitted={vi.fn()} />)

    const followRadio = screen.getByRole('radio', { name: /policyFollowCookie/ })
    expect(followRadio).not.toHaveAttribute('aria-disabled', 'true')
    expect(followRadio).toHaveAttribute('aria-checked', 'true')
    expect(screen.getByText(/authorizeModal.followCookieDegradedHint/)).toBeInTheDocument()

    await user.click(screen.getByRole('radio', { name: /policyCustomDays/ }))
    expect(screen.queryByText(/authorizeModal.followCookieDegradedHint/)).not.toBeInTheDocument()
  })

  it('全选 checkbox 反选 → 提交按钮计数与 items 同步减少', async () => {
    const user = userEvent.setup()
    render(<BulkAuthorizeModal appId="app-1" open onOpenChange={vi.fn()} onSubmitted={vi.fn()} />)

    await user.click(rowCheckbox('tool-2 title', 'beta.io'))
    await user.click(screen.getByRole('button', { name: /authorizeModal.submit/ }))

    await waitFor(() => {
      expect(authorizeFn).toHaveBeenCalledTimes(1)
    })
    const { items } = authorizeFn.mock.calls.at(0)?.[0] as {
      items: { tool_id: string }[]
    }
    expect(items).toHaveLength(2)
    expect(items.map((item) => item.tool_id)).toEqual(['tool-1', 'tool-3'])
  })

  it('提交 items = 选中行 × 行内策略;成功 toast + 回传 result 与行级策略快照', async () => {
    const user = userEvent.setup()
    const onOpenChange = vi.fn()
    const onSubmitted = vi.fn()
    render(
      <BulkAuthorizeModal
        appId="app-1"
        open
        onOpenChange={onOpenChange}
        onSubmitted={onSubmitted}
      />,
    )

    await user.click(screen.getByRole('button', { name: /authorizeModal.submit/ }))

    await waitFor(() => {
      expect(authorizeFn).toHaveBeenCalledTimes(1)
    })
    expect(authorizeFn).toHaveBeenCalledWith({
      appId: 'app-1',
      items: [
        {
          scope_type: 'service_api',
          scope_id: 'app-1',
          tool_id: 'tool-1',
          registered_domain: 'alpha.io',
          declaration_type: 'forward',
          user_expires_policy: 'follow_cookie',
          custom_days: null,
        },
        {
          scope_type: 'service_api',
          scope_id: 'app-1',
          tool_id: 'tool-2',
          registered_domain: 'beta.io',
          declaration_type: 'exchange',
          user_expires_policy: 'follow_cookie',
          custom_days: null,
        },
        {
          scope_type: 'trigger',
          scope_id: 'trg-1',
          tool_id: 'tool-3',
          registered_domain: 'gamma.io',
          declaration_type: 'forward',
          user_expires_policy: 'custom_days',
          custom_days: 45,
        },
      ],
    })
    expect(toast.success).toHaveBeenCalledWith(expect.stringContaining('result.success'))
    expect(onSubmitted).toHaveBeenCalledWith(
      buildResult(),
      new Map([
        [
          'service_api:app-1:tool-1:alpha.io',
          { user_expires_policy: 'follow_cookie', custom_days: null },
        ],
        [
          'service_api:app-1:tool-2:beta.io',
          { user_expires_policy: 'follow_cookie', custom_days: null },
        ],
        ['trigger:trg-1:tool-3:gamma.io', { user_expires_policy: 'custom_days', custom_days: 45 }],
      ]),
    )
    expect(onOpenChange).toHaveBeenCalledWith(false)
  })

  it('「启用远程渠道」开关按需求方要求暂不渲染(远程通路未落地;端点与 hook 保留)', () => {
    render(<BulkAuthorizeModal appId="app-1" open onOpenChange={vi.fn()} onSubmitted={vi.fn()} />)

    expect(screen.queryByRole('switch', { name: /authorizeModal.remoteLabel/ })).toBeNull()
  })

  it('空 eligibility → 空态文案 + 提交禁用', () => {
    mockServiceEligibility = { data: [] }
    mockTriggerEligibilities = [{ data: { data: [] } }]
    render(<BulkAuthorizeModal appId="app-1" open onOpenChange={vi.fn()} onSubmitted={vi.fn()} />)

    expect(screen.getByText(/authorizeModal.empty/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /authorizeModal.submit/ })).toBeDisabled()
  })

  it('选中行 custom_days 为空 → 提交被 inline 校验拦截,不发请求', async () => {
    const user = userEvent.setup()
    render(<BulkAuthorizeModal appId="app-1" open onOpenChange={vi.fn()} onSubmitted={vi.fn()} />)

    await user.clear(daysFieldOf('tool-3 title'))
    await user.click(screen.getByRole('button', { name: /authorizeModal.submit/ }))

    expect(screen.getByRole('alert')).toHaveTextContent(/authorizeModal.invalidDays/)
    expect(authorizeFn).not.toHaveBeenCalled()
  })

  it('提交失败:wire message 透传 toast(invalid_policy);403 → forbidden 文案', async () => {
    const user = userEvent.setup()
    render(<BulkAuthorizeModal appId="app-1" open onOpenChange={vi.fn()} onSubmitted={vi.fn()} />)
    authorizeFn.mockRejectedValueOnce(
      Object.assign(new Error('boom'), {
        json: async () => ({ code: 'invalid_policy', message: 'policy mismatch' }),
      }),
    )

    await user.click(screen.getByRole('button', { name: /authorizeModal.submit/ }))
    await waitFor(() => {
      expect(toast.error).toHaveBeenCalledWith('policy mismatch')
    })

    authorizeFn.mockRejectedValueOnce(Object.assign(new Error('boom'), { status: 403 }))
    await user.click(screen.getByRole('button', { name: /authorizeModal.submit/ }))
    await waitFor(() => {
      expect(toast.error).toHaveBeenCalledWith(expect.stringContaining('result.forbidden'))
    })
  })

  it('v2.2 行级设置回灌: 打开弹窗以已保存设置为准(勾选与策略),无设置行回源 binding', () => {
    mockStoredSettings = new Map([
      [
        'service_api:app-1:tool-1:alpha.io',
        { selected: false, policy: 'custom_days', customDays: 12 },
      ],
      // tool-3 行 binding 是 custom_days=45,设置里显式改回 follow_cookie → 以设置为准
      [
        'trigger:trg-1:tool-3:gamma.io',
        { selected: true, policy: 'follow_cookie', customDays: null },
      ],
    ])
    render(<BulkAuthorizeModal appId="app-1" open onOpenChange={vi.fn()} onSubmitted={vi.fn()} />)

    // tool-1: 去勾 + custom_days=12
    expect(rowCheckbox('tool-1 title', 'alpha.io')).toHaveAttribute('aria-checked', 'false')
    expect(customDaysRadios()[0]).toHaveAttribute('aria-checked', 'true')
    expect(daysFieldOf('tool-1 title').value).toBe('12')
    // tool-2: 无设置行 → 回源 binding (follow_cookie)
    expect(followCookieRadios()[1]).toHaveAttribute('aria-checked', 'true')
    // tool-3: 设置 follow_cookie 覆盖 binding custom_days=45
    expect(followCookieRadios()[2]).toHaveAttribute('aria-checked', 'true')
    expect(daysFieldOf('tool-3 title')).toBeDisabled()
    // 提交按钮计数 = 已选两行
    expect(screen.getByRole('button', { name: /authorizeModal.submit/ })).toHaveTextContent('2')
  })

  it('v2.2 提交成功 → 全量行草稿(含去勾项)落本地设置,供主按钮直达使用', async () => {
    const user = userEvent.setup()
    render(<BulkAuthorizeModal appId="app-1" open onOpenChange={vi.fn()} onSubmitted={vi.fn()} />)

    await user.click(rowCheckbox('tool-2 title', 'beta.io'))
    await user.click(screen.getByRole('button', { name: /authorizeModal.submit/ }))

    await waitFor(() => {
      expect(saveSettingsFn).toHaveBeenCalledTimes(1)
    })
    expect(saveSettingsFn).toHaveBeenCalledWith(
      'app-1',
      new Map([
        [
          'service_api:app-1:tool-1:alpha.io',
          { selected: true, policy: 'follow_cookie', customDays: null },
        ],
        [
          'service_api:app-1:tool-2:beta.io',
          { selected: false, policy: 'follow_cookie', customDays: null },
        ],
        [
          'trigger:trg-1:tool-3:gamma.io',
          { selected: true, policy: 'custom_days', customDays: 45 },
        ],
      ]),
    )
  })

  it('v2.2 提交整体失败 → 不落行级设置(下次按钮行为不受失败尝试污染)', async () => {
    authorizeFn.mockRejectedValue(Object.assign(new Error('boom'), { status: 403 }))
    const user = userEvent.setup()
    render(<BulkAuthorizeModal appId="app-1" open onOpenChange={vi.fn()} onSubmitted={vi.fn()} />)

    await user.click(screen.getByRole('button', { name: /authorizeModal.submit/ }))

    await waitFor(() => {
      expect(toast.error).toHaveBeenCalled()
    })
    expect(saveSettingsFn).not.toHaveBeenCalled()
  })
})
