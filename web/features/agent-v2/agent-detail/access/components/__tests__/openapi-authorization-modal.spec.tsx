import type { TriggerLoginBindingEligibilityRow } from '@/app/components/app/overview/trigger-login-binding/types'
import type { OlbApiKeyItem } from '@/service/olb-api-keys'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { OpenApiAuthorizationButton } from '../openapi-authorization-modal'

let mockOlbKeys: OlbApiKeyItem[] = []
let mockTriggerEligible: (triggerId: string) => TriggerLoginBindingEligibilityRow[]
const mockDeleteAsync = vi.fn()
const mockCreateAsync = vi.fn()
const mockBulkAsync = vi.fn()

vi.mock('@langgenius/dify-ui/toast', () => ({
  toast: {
    success: vi.fn(),
    warning: vi.fn(),
    error: vi.fn(),
  },
}))

vi.mock('@/hooks/use-timestamp', () => ({
  default: () => ({
    formatTime: () => '2023-11-15 00:00:00',
  }),
}))

vi.mock('@/service/olb-api-keys', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/service/olb-api-keys')>()
  return {
    ...actual,
    useOlbApiKeys: () => ({
      data: mockOlbKeys,
      isPending: false,
      isError: false,
      isSuccess: true,
      refetch: vi.fn(),
    }),
    useDeleteOlbApiKey: () => ({
      mutateAsync: mockDeleteAsync,
      isPending: false,
    }),
    useCreateOlbApiKey: () => ({
      mutateAsync: mockCreateAsync,
      isPending: false,
    }),
  }
})

vi.mock('@/service/bulk-login-binding', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/service/bulk-login-binding')>()
  return {
    ...actual,
    useScopeBulkAuthorize: () => ({
      mutateAsync: mockBulkAsync,
      isPending: false,
    }),
  }
})

vi.mock('@/service/use-tools', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/service/use-tools')>()
  return {
    ...actual,
    useAppTriggers: () => ({
      data: {
        data: [
          {
            id: 'trigger-1',
            title: '测试001',
            trigger_type: 'trigger-schedule',
            status: 'enabled',
          },
          {
            id: 'trigger-2',
            title: '测试webhook',
            trigger_type: 'trigger-webhook',
            status: 'enabled',
          },
        ],
      },
      isPending: false,
      isError: false,
      refetch: vi.fn(),
    }),
  }
})

const eligibleRow = (
  overrides: Partial<TriggerLoginBindingEligibilityRow> = {},
): TriggerLoginBindingEligibilityRow => ({
  tool_id: 'tool-1',
  tool_title: 'APM监控数据查询',
  tool_index: 0,
  registered_domain: 'jd.com',
  declaration_type: 'forward',
  cookie_name: null,
  cookie_natural_ttl_seconds: null,
  cookie_natural_expires_at: null,
  current_binding: null,
  ...overrides,
})

vi.mock('@/service/trigger-login-bindings', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/service/trigger-login-bindings')>()
  return {
    ...actual,
    useTriggerLoginBindingEligibilityMany: (_appId: string, triggerIds: string[]) =>
      triggerIds.map((triggerId) => ({
        data: {
          data: mockTriggerEligible(triggerId),
          total: mockTriggerEligible(triggerId).length,
        },
        isPending: false,
      })),
  }
})

vi.mock('@/service/offline-login-bindings', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/service/offline-login-bindings')>()
  return {
    ...actual,
    useOfflineLoginBindingEligibility: () => ({
      data: {
        data: [eligibleRow({ tool_id: 'svc-tool-1', tool_title: 'Inventory API' })],
        total: 1,
      },
      isLoading: false,
      isError: false,
      error: null,
      refetch: vi.fn(),
    }),
    useRevokeOfflineLoginBinding: () => ({ mutateAsync: vi.fn(), isPending: false }),
    // EligibilityList 挂载即渲染 CaptureDialog,其中 mutation hooks 均需替身,
    // 否则真实 hook 会因缺少 QueryClientProvider 抛错。
    useConfirmOfflineLoginBinding: () => ({ mutateAsync: vi.fn(), isPending: false }),
    useConfirmRecaptureOfflineLoginBinding: () => ({ mutateAsync: vi.fn(), isPending: false }),
    usePreviewOfflineLoginBinding: () => ({ mutateAsync: vi.fn(), isPending: false }),
    usePreviewRecaptureOfflineLoginBinding: () => ({ mutateAsync: vi.fn(), isPending: false }),
  }
})

// 老 overview 的 per-trigger 两步授权面板有独立测试,这里用占位替身,
// 只验证「管理 →」把正确的 triggerId 装进去。
vi.mock('@/app/components/app/overview/trigger-login-binding', () => ({
  __esModule: true,
  default: ({ triggerId }: { appId: string; triggerId: string }) => (
    <div data-testid={`login-binding-panel-${triggerId}`} />
  ),
  LoginBindingPanel: ({ triggerId }: { appId: string; triggerId: string }) => (
    <div data-testid={`login-binding-panel-${triggerId}`} />
  ),
}))

const ENTRY_BUTTON = 'agentV2.agentDetail.access.openapiAuthorization.title'
const TAB_BY_ENTRY = 'agentV2.agentDetail.access.openapiAuthorization.tab.byEntry'
const TAB_BULK = 'agentV2.agentDetail.access.openapiAuthorization.tab.bulkAuthorize'
const TAB_KEYS = 'agentV2.agentDetail.access.openapiAuthorization.tab.remoteCredentials'
const MANAGE_LABEL = 'agentV2.agentDetail.access.openapiAuthorization.byEntry.manage'
const PER_TRIGGER_TITLE = 'agentV2.agentDetail.access.openapiAuthorization.perTrigger.title'
const USAGE_TIP_ARIA = 'agentV2.agentDetail.access.remoteApiKeys.usageTipAria'
const CREATE_LABEL = 'agentV2.agentDetail.access.remoteApiKeys.create'
const DELETE_CONFIRM_TITLE = 'agentV2.agentDetail.access.remoteApiKeys.deleteConfirmTitle'

const olbKey = (overrides: Partial<OlbApiKeyItem> = {}): OlbApiKeyItem => ({
  id: 'key-1',
  token: 'olb-Ab3d…****',
  type: 'offline_login_binding',
  name: null,
  last_used_at: null,
  created_at: 1700000000,
  ...overrides,
})

const renderEntry = (kind: 'service_api' | 'trigger' = 'trigger') =>
  render(
    <OpenApiAuthorizationButton
      appId="app-1"
      kind={kind}
      apiBaseUrl="https://api.dify.example.com/v1"
    />,
  )

const openModal = async () => {
  await userEvent.click(screen.getByRole('button', { name: ENTRY_BUTTON }))
  return screen.findByRole('dialog')
}

describe('OpenApiAuthorizationModal — trigger scope', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mockOlbKeys = []
    const now = Math.floor(Date.now() / 1000)
    // 计数口径 = 徽标口径:只有 active 且未过期的 binding 计入「已授权」
    const usableBinding = {
      id: 'b-usable',
      status: 'active',
      effective_expires_at: now + 86_400,
    } as never
    const revokedBinding = {
      id: 'b-revoked',
      status: 'revoked',
      effective_expires_at: now + 86_400,
    } as never
    mockTriggerEligible = (triggerId) =>
      triggerId === 'trigger-1'
        ? [
            eligibleRow({ current_binding: usableBinding }),
            eligibleRow({ tool_id: 'tool-2', current_binding: revokedBinding }),
          ]
        : [eligibleRow(), eligibleRow({ tool_id: 'tool-2' })]
  })

  it('2 个 Tab:默认「按入口管理」,按触发器列出授权进度(已撤销不计入)', async () => {
    renderEntry()
    const dialog = await openModal()

    // 2 Tabs:一键授权收进 by-entry 标题行,不再独立成 Tab
    expect(within(dialog).getByRole('tab', { name: TAB_BY_ENTRY })).toBeInTheDocument()
    expect(within(dialog).queryByRole('tab', { name: TAB_BULK })).not.toBeInTheDocument()
    expect(within(dialog).getByRole('tab', { name: TAB_KEYS })).toBeInTheDocument()

    // 默认 tab:触发器列表 + 每行 1/2(含一条 revoked 不计入)、0/2 授权计数
    expect(within(dialog).getByText('测试001')).toBeInTheDocument()
    expect(within(dialog).getByText('测试webhook')).toBeInTheDocument()
    expect(within(dialog).getByText(/authorized":1,"total":2/)).toBeInTheDocument()
    expect(within(dialog).getByText(/authorized":0,"total":2/)).toBeInTheDocument()
  })

  it('「管理 →」打开 per-trigger 二级授权弹窗并装入对应 LoginBindingPanel', async () => {
    renderEntry()
    await openModal()

    await userEvent.click(screen.getAllByRole('button', { name: MANAGE_LABEL })[0]!)

    // 二级弹窗打开后 base-ui 会把外层 dialog 标记为 aria-hidden (inert),
    // 弹窗计数不可靠;直接等二级标题和对应 triggerId 的占位面板出现。
    expect(await screen.findByText(new RegExp(`${PER_TRIGGER_TITLE}.*测试001`))).toBeInTheDocument()
    expect(await screen.findByTestId('login-binding-panel-trigger-1')).toBeInTheDocument()
  })

  it('by-entry 标题行右侧一键授权按钮:点击调 scope mutation (kind=trigger)', async () => {
    mockBulkAsync.mockResolvedValue({
      summary: { total_rows: 2, succeeded: 2, failed: 0, duration_ms: 1 },
      succeeded: [],
      failed: [],
    })
    renderEntry()
    const dialog = await openModal()

    // 默认「按入口管理」Tab 内,标题行右侧即一键授权按钮
    await userEvent.click(
      within(dialog).getByRole('button', {
        name: 'agentV2.agentDetail.access.scopeBulkAuthorize.label',
      }),
    )
    expect(mockBulkAsync).toHaveBeenCalledWith({ appId: 'app-1', kind: 'trigger' })
  })

  it('切到「远程授权凭证」Tab:key 行渲染 + 1/2 计数 + 用法 Popover', async () => {
    mockOlbKeys = [olbKey({ name: 'ci-refresh' })]
    renderEntry()
    await openModal()

    await userEvent.click(screen.getByRole('tab', { name: TAB_KEYS }))

    expect(await screen.findByText('ci-refresh')).toBeInTheDocument()
    expect(
      screen.getByText(/https:\/\/api\.dify\.example\.com\/v1\/login-bindings\/key-1\/triggers/),
    ).toBeInTheDocument()
    expect(screen.getByText('1/2')).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: USAGE_TIP_ARIA }))
    expect(
      await screen.findByText('agentV2.agentDetail.access.remoteApiKeys.usageTipIntro'),
    ).toBeInTheDocument()
  })

  it('删除走确认弹窗,确认后调 delete mutation', async () => {
    mockOlbKeys = [olbKey()]
    mockDeleteAsync.mockResolvedValue(undefined)
    renderEntry()
    await openModal()

    await userEvent.click(screen.getByRole('tab', { name: TAB_KEYS }))
    await userEvent.click(screen.getByRole('button', { name: 'common.operation.delete' }))

    // 确认弹窗出现后再点确认(先断言标题,确认后弹窗即关闭)
    expect(await screen.findByText(DELETE_CONFIRM_TITLE)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'common.operation.confirm' }))

    await waitFor(() => {
      expect(mockDeleteAsync).toHaveBeenCalledWith({ appId: 'app-1', apiKeyId: 'key-1' })
    })
  })

  it('生成:输入 name → create → 内嵌凭证 URL + 按 kind 定制 curl 样例', async () => {
    mockCreateAsync.mockResolvedValue(olbKey({ id: 'created-1', token: 'olb-secret-full-token' }))
    renderEntry()
    await openModal()

    await userEvent.click(screen.getByRole('tab', { name: TAB_KEYS }))
    await userEvent.click(screen.getByRole('button', { name: CREATE_LABEL }))

    const generateTitle = 'agentV2.agentDetail.access.remoteApiKeys.generateTitle'
    const dialogs = await screen.findAllByRole('dialog')
    const generateDialog = dialogs.find((d) => within(d).queryByText(generateTitle))
    expect(generateDialog).toBeTruthy()

    await userEvent.type(
      within(generateDialog!).getByPlaceholderText(
        'agentV2.agentDetail.access.remoteApiKeys.namePlaceholder',
      ),
      'ci-refresh',
    )
    await userEvent.click(within(generateDialog!).getByRole('button', { name: CREATE_LABEL }))

    expect(mockCreateAsync).toHaveBeenCalledWith({ appId: 'app-1', name: 'ci-refresh' })
    expect(screen.queryByText(/olb-secret-full-token/)).not.toBeInTheDocument()
    expect(
      (await screen.findAllByText(/\/v1\/login-bindings\/created-1\/triggers/)).length,
    ).toBeGreaterThanOrEqual(2)
    expect(
      screen.getByText('agentV2.agentDetail.access.remoteApiKeys.onceOnlyTip'),
    ).toBeInTheDocument()
  })
})

describe('OpenApiAuthorizationModal — service_api scope', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mockOlbKeys = []
    mockTriggerEligible = () => []
  })

  it('2 个 Tab,按入口管理内嵌 Service API eligibility 列表 + 一键授权按钮', async () => {
    renderEntry('service_api')
    const dialog = await openModal()

    expect(within(dialog).getByRole('tab', { name: TAB_BY_ENTRY })).toBeInTheDocument()
    expect(within(dialog).queryByRole('tab', { name: TAB_BULK })).not.toBeInTheDocument()
    expect(within(dialog).getByRole('tab', { name: TAB_KEYS })).toBeInTheDocument()

    // byEntry 顶部「开始一键授权」(1 行 scope 不分 Tab)
    expect(
      within(dialog).getByRole('button', {
        name: 'agentV2.agentDetail.access.scopeBulkAuthorize.label',
      }),
    ).toBeInTheDocument()
    expect(within(dialog).getByTestId('eligibility-list')).toBeInTheDocument()
    expect(within(dialog).getByText(/Inventory API/)).toBeInTheDocument()
  })
})
