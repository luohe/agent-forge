import type { AuthorizableRow } from '../authorizable-rows'
import type { BulkAuthorizeSettings } from '../settings-store'
import type { BulkAuthorizeResult } from '@/service/bulk-login-binding'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { BulkAuthorizeButton } from '../bulk-authorize-button'

const runFn = vi.fn()

let mockSettings: BulkAuthorizeSettings | undefined
let mockRows: AuthorizableRow[] = []
let mockReady = true
let mockLoadFailed = false

vi.mock('../use-bulk-authorize-runner', () => ({
  useBulkAuthorizeRunner: () => ({ run: runFn, isPending: false }),
}))

vi.mock('../settings-store', () => ({
  useBulkAuthorizeSettings: () => mockSettings,
  useSaveBulkAuthorizeSettings: () => vi.fn(),
}))

vi.mock('../authorizable-rows', async () => {
  const actual =
    await vi.importActual<typeof import('../authorizable-rows')>('../authorizable-rows')
  return {
    ...actual,
    useAuthorizableRows: () => ({ rows: mockRows, ready: mockReady, loadFailed: mockLoadFailed }),
  }
})

const buildResult = (): BulkAuthorizeResult => ({
  summary: { total_rows: 1, succeeded: 1, failed: 0, duration_ms: 3 },
  succeeded: [],
  failed: [],
})

const row = (overrides: Partial<AuthorizableRow>): AuthorizableRow => ({
  scope_type: 'service_api',
  scope_id: 'app-1',
  scopeTitle: undefined,
  tool_id: 'tool-1',
  tool_title: 'Tool 1',
  registered_domain: 'alpha.io',
  declaration_type: 'forward',
  cookie_natural_ttl_seconds: 3600,
  currentBinding: null,
  ...overrides,
})

const rowsFixture = (): AuthorizableRow[] => [
  row({ tool_id: 'tool-1', registered_domain: 'alpha.io' }),
  row({
    scope_type: 'trigger',
    scope_id: 'trg-1',
    scopeTitle: '每天抓数',
    tool_id: 'tool-2',
    registered_domain: 'beta.io',
    tool_title: 'Tool 2',
  }),
]

const renderButton = (onOpenSettings = vi.fn(), onSubmitted = vi.fn()) => {
  const view = render(
    <BulkAuthorizeButton appId="app-1" onOpenSettings={onOpenSettings} onSubmitted={onSubmitted} />,
  )
  return {
    onOpenSettings,
    onSubmitted,
    rerender: () =>
      view.rerender(
        <BulkAuthorizeButton
          appId="app-1"
          onOpenSettings={onOpenSettings}
          onSubmitted={onSubmitted}
        />,
      ),
  }
}

const primary = () => screen.getByRole('button', { name: /bulkLoginBinding.button.label/ })
const gear = () => screen.getByRole('button', { name: /bulkLoginBinding.settingsButton.label/ })

describe('BulkAuthorizeButton (v2.2: ⚙ 开设置弹窗;主按钮按已保存设置直达)', () => {
  beforeEach(() => {
    mockRows = rowsFixture()
    mockReady = true
    mockLoadFailed = false
    mockSettings = undefined
    runFn.mockReset().mockResolvedValue({ result: buildResult(), policyChoices: new Map() })
  })

  it('渲染 ⚙ 设置按钮 + 主按钮;⚙ 始终直接开设置弹窗', async () => {
    const user = userEvent.setup()
    const { onOpenSettings } = renderButton()

    expect(gear()).toBeInTheDocument()
    expect(primary()).toBeInTheDocument()

    await user.click(gear())
    expect(onOpenSettings).toHaveBeenCalledTimes(1)
    expect(runFn).not.toHaveBeenCalled()
  })

  it('无已保存设置 → 主按钮回退打开设置弹窗,不发请求', async () => {
    const user = userEvent.setup()
    const { onOpenSettings } = renderButton()

    await user.click(primary())

    expect(onOpenSettings).toHaveBeenCalledTimes(1)
    expect(runFn).not.toHaveBeenCalled()
  })

  it('有设置但 eligibility 仍在取数 → 不弹窗不发请求;查询就绪后自动按设置执行(含去勾行)', async () => {
    mockSettings = new Map([
      [
        'service_api:app-1:tool-1:alpha.io',
        { selected: true, policy: 'follow_cookie', customDays: null },
      ],
      [
        'trigger:trg-1:tool-2:beta.io',
        { selected: false, policy: 'follow_cookie', customDays: null },
      ],
    ])
    mockReady = false
    const user = userEvent.setup()
    const { onOpenSettings, onSubmitted, rerender } = renderButton()

    await user.click(primary())
    expect(onOpenSettings).not.toHaveBeenCalled()
    expect(runFn).not.toHaveBeenCalled()

    // eligibility 查询命中缓存/返回 → 挂起的执行自动跑,且去勾行(tools-2)不发
    mockReady = true
    rerender()

    await waitFor(() => {
      expect(runFn).toHaveBeenCalledTimes(1)
    })
    expect(onOpenSettings).not.toHaveBeenCalled()
    const items = runFn.mock.calls[0]?.[0] as { tool_id: string }[]
    expect(items.map((item) => item.tool_id)).toEqual(['tool-1'])
    await waitFor(() => {
      expect(onSubmitted).toHaveBeenCalledWith(buildResult(), new Map())
    })
  })

  it('有设置但 eligibility 取数失败 → 点击直接回退开设置弹窗', async () => {
    mockSettings = new Map([
      [
        'service_api:app-1:tool-1:alpha.io',
        { selected: true, policy: 'follow_cookie', customDays: null },
      ],
    ])
    mockReady = false
    mockLoadFailed = true
    const user = userEvent.setup()
    const { onOpenSettings } = renderButton()

    await user.click(primary())

    expect(onOpenSettings).toHaveBeenCalledTimes(1)
    expect(runFn).not.toHaveBeenCalled()
  })

  it('等待 eligibility 期间取数失败 → 回退开设置弹窗,不再滞留挂起执行', async () => {
    mockSettings = new Map([
      [
        'service_api:app-1:tool-1:alpha.io',
        { selected: true, policy: 'follow_cookie', customDays: null },
      ],
    ])
    mockReady = false
    const user = userEvent.setup()
    const { onOpenSettings, rerender } = renderButton()

    await user.click(primary())
    expect(onOpenSettings).not.toHaveBeenCalled()

    mockLoadFailed = true
    rerender()

    await waitFor(() => {
      expect(onOpenSettings).toHaveBeenCalledTimes(1)
    })
    expect(runFn).not.toHaveBeenCalled()
  })

  it('有设置 + 就绪 → 直接按设置执行:去勾行不发,行级策略逐项映射', async () => {
    mockSettings = new Map([
      [
        'service_api:app-1:tool-1:alpha.io',
        { selected: true, policy: 'custom_days', customDays: 7 },
      ],
      [
        'trigger:trg-1:tool-2:beta.io',
        { selected: false, policy: 'follow_cookie', customDays: null },
      ],
    ])
    const user = userEvent.setup()
    const { onOpenSettings, onSubmitted } = renderButton()

    await user.click(primary())

    await waitFor(() => {
      expect(runFn).toHaveBeenCalledTimes(1)
    })
    expect(onOpenSettings).not.toHaveBeenCalled()
    expect(runFn).toHaveBeenCalledWith([
      {
        scope_type: 'service_api',
        scope_id: 'app-1',
        tool_id: 'tool-1',
        registered_domain: 'alpha.io',
        declaration_type: 'forward',
        user_expires_policy: 'custom_days',
        custom_days: 7,
      },
    ])
    await waitFor(() => {
      expect(onSubmitted).toHaveBeenCalledWith(buildResult(), new Map())
    })
  })

  it('设置里保存了 follow_cookie 但行当前可选性丢失 → 守卫收敛为 custom_days 后直达', async () => {
    mockRows = [row({ cookie_natural_ttl_seconds: null })]
    mockSettings = new Map([
      [
        'service_api:app-1:tool-1:alpha.io',
        { selected: true, policy: 'follow_cookie', customDays: null },
      ],
    ])
    const user = userEvent.setup()
    const { onOpenSettings } = renderButton()

    await user.click(primary())

    await waitFor(() => {
      expect(runFn).toHaveBeenCalledTimes(1)
    })
    expect(onOpenSettings).not.toHaveBeenCalled()
    expect(runFn).toHaveBeenCalledWith([
      expect.objectContaining({
        user_expires_policy: 'custom_days',
        custom_days: 30,
      }),
    ])
  })

  it('已保存设置全部去勾 → 不发请求,回退开设置弹窗', async () => {
    mockSettings = new Map([
      [
        'service_api:app-1:tool-1:alpha.io',
        { selected: false, policy: 'follow_cookie', customDays: null },
      ],
      [
        'trigger:trg-1:tool-2:beta.io',
        { selected: false, policy: 'follow_cookie', customDays: null },
      ],
    ])
    const user = userEvent.setup()
    const { onOpenSettings } = renderButton()

    await user.click(primary())

    expect(onOpenSettings).toHaveBeenCalledTimes(1)
    expect(runFn).not.toHaveBeenCalled()
  })

  it('执行整体失败 (runner 返回 null) → 不回传 onSubmitted', async () => {
    mockSettings = new Map([
      [
        'service_api:app-1:tool-1:alpha.io',
        { selected: true, policy: 'follow_cookie', customDays: null },
      ],
    ])
    runFn.mockReset().mockResolvedValue(null)
    const user = userEvent.setup()
    const { onSubmitted } = renderButton()

    await user.click(primary())

    await waitFor(() => {
      expect(runFn).toHaveBeenCalledTimes(1)
    })
    expect(onSubmitted).not.toHaveBeenCalled()
  })
})
