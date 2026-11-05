import type { OlbApiKeyItem } from '@/service/olb-api-keys'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { RemoteApiKeysButton } from '../remote-api-keys-modal'

let mockData: OlbApiKeyItem[] = []
const mockDeleteAsync = vi.fn()
const mockCreateAsync = vi.fn()

vi.mock('@langgenius/dify-ui/toast', () => ({
  toast: {
    success: vi.fn(),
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
      data: mockData,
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

const TITLE_LABEL = 'agentV2.agentDetail.access.remoteApiKeys.title'
const CREATE_LABEL = 'agentV2.agentDetail.access.remoteApiKeys.create'

const olbKey = (overrides: Partial<OlbApiKeyItem> = {}): OlbApiKeyItem => ({
  id: 'key-1',
  token: 'olb-Ab3d…****',
  type: 'offline_login_binding',
  name: null,
  last_used_at: null,
  created_at: 1700000000,
  ...overrides,
})

const renderButton = (kind: 'service_api' | 'trigger' = 'service_api') =>
  render(
    <RemoteApiKeysButton appId="app-1" kind={kind} apiBaseUrl="https://api.dify.example.com/v1" />,
  )

// 弹窗懒挂载:点入口按钮前列表请求/内容都不存在,点击后才有管理弹窗 (v3.5 C5)。
const openModal = async () => {
  await userEvent.click(screen.getByRole('button', { name: TITLE_LABEL }))
  return screen.findByRole('dialog')
}

describe('RemoteApiKeysButton + 管理弹窗', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mockData = []
  })

  it('默认只渲染入口按钮,点击后打开弹窗并渲染 key 行与 1/2 计数', async () => {
    mockData = [olbKey({ name: 'ci-refresh' })]
    renderButton()
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()

    const dialog = await openModal()
    expect(within(dialog).getByText('ci-refresh')).toBeInTheDocument()
    // URL 里已内嵌 api_token.id 作为凭证,行内不再展示 mask 后的 token。
    expect(
      within(dialog).getByText(
        /https:\/\/api\.dify\.example\.com\/v1\/login-bindings\/key-1\/service-api/,
      ),
    ).toBeInTheDocument()
    expect(
      within(dialog).getByText('agentV2.agentDetail.access.remoteApiKeys.neverUsed'),
    ).toBeInTheDocument()
    expect(within(dialog).getByText('1/2')).toBeInTheDocument()
  })

  it('列表达上限 2 把时生成按钮 disabled(决策 10)', async () => {
    mockData = [olbKey({ id: 'k1' }), olbKey({ id: 'k2' })]
    renderButton()

    await openModal()
    expect(screen.getByRole('button', { name: CREATE_LABEL })).toBeDisabled()
  })

  it('点击「使用说明」打开用法 Popover:说明 + 可复制 curl 示例 + 注意事项', async () => {
    mockData = [olbKey({ name: 'ci-refresh' })]
    renderButton()

    await openModal()
    await userEvent.click(
      screen.getByRole('button', { name: 'agentV2.agentDetail.access.remoteApiKeys.usageTipAria' }),
    )

    expect(
      await screen.findByText('agentV2.agentDetail.access.remoteApiKeys.usageTipIntro'),
    ).toBeInTheDocument()
    // 示例 curl 直接内嵌列表中第一把 key 的真实 URL,而不只是占位符。
    const curlBlock = screen.getByText(
      /curl -X POST 'https:\/\/api\.dify\.example\.com\/v1\/login-bindings\/key-1\/service-api'/,
    )
    expect(curlBlock).toBeInTheDocument()
    expect(
      curlBlock.textContent,
    ).toContain('agentV2.agentDetail.access.remoteApiKeys.usageTipCookiePlaceholder')
    expect(
      screen.getByText('agentV2.agentDetail.access.remoteApiKeys.usageTipNotes'),
    ).toBeInTheDocument()
  })

  it('删除走确认弹窗,确认后调用 delete mutation', async () => {
    mockData = [olbKey()]
    mockDeleteAsync.mockResolvedValue(undefined)
    renderButton()

    await openModal()
    await userEvent.click(screen.getByRole('button', { name: 'common.operation.delete' }))
    expect(
      screen.getByText('agentV2.agentDetail.access.remoteApiKeys.deleteConfirmTitle'),
    ).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'common.operation.confirm' }))
    expect(mockDeleteAsync).toHaveBeenCalledWith({ appId: 'app-1', apiKeyId: 'key-1' })
  })

  it('生成:输入 name → create → 内嵌凭证的 URL + 按 kind 定制 curl 样例', async () => {
    mockCreateAsync.mockResolvedValue(olbKey({ id: 'created-1', token: 'olb-secret-full-token' }))
    renderButton('trigger')

    await openModal()
    await userEvent.click(screen.getByRole('button', { name: CREATE_LABEL }))
    // 列表弹窗与生成弹窗并存,按标题区分子弹窗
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
    // webhook 式 URL 凭证:创建响应的 id 成为 URL 上的凭证,原始 token 不再展示;
    // URL 同时出现在主显示区与 curl 样例中。
    expect(screen.queryByText(/olb-secret-full-token/)).not.toBeInTheDocument()
    expect(
      (await screen.findAllByText(/\/v1\/login-bindings\/created-1\/triggers/)).length,
    ).toBeGreaterThanOrEqual(2)
    expect(
      screen.getByText('agentV2.agentDetail.access.remoteApiKeys.onceOnlyTip'),
    ).toBeInTheDocument()
  })
})
