import type { OlbApiKeyItem } from '@/service/olb-api-keys'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { RemoteApiKeysSection } from '../remote-api-keys-section'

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

const renderSection = (kind: 'service_api' | 'trigger' = 'service_api') =>
  render(
    <RemoteApiKeysSection appId="app-1" kind={kind} apiBaseUrl="https://api.dify.example.com/" />,
  )

describe('RemoteApiKeysSection', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mockData = []
  })

  it('渲染 key 行(name / mask / 从未使用)与 1/2 计数', () => {
    mockData = [olbKey({ name: 'ci-refresh' })]
    renderSection()

    expect(screen.getByText('ci-refresh')).toBeInTheDocument()
    expect(screen.getByText('olb-Ab3d…****')).toBeInTheDocument()
    expect(
      screen.getByText('agentV2.agentDetail.access.remoteApiKeys.neverUsed'),
    ).toBeInTheDocument()
    expect(screen.getByText('1/2')).toBeInTheDocument()
  })

  it('列表达上限 2 把时生成按钮 disabled(决策 10)', () => {
    mockData = [olbKey({ id: 'k1' }), olbKey({ id: 'k2' })]
    renderSection()

    expect(screen.getByRole('button', { name: CREATE_LABEL })).toBeDisabled()
  })

  it('删除走确认弹窗,确认后调用 delete mutation', async () => {
    mockData = [olbKey()]
    mockDeleteAsync.mockResolvedValue(undefined)
    renderSection()

    await userEvent.click(screen.getByRole('button', { name: 'common.operation.delete' }))
    expect(
      screen.getByText('agentV2.agentDetail.access.remoteApiKeys.deleteConfirmTitle'),
    ).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'common.operation.confirm' }))
    expect(mockDeleteAsync).toHaveBeenCalledWith({ appId: 'app-1', apiKeyId: 'key-1' })
  })

  it('生成:输入 name → create → 一次性 token + 按 kind 定制 curl 样例', async () => {
    mockCreateAsync.mockResolvedValue(olbKey({ token: 'olb-secret-full-token' }))
    renderSection('trigger')

    await userEvent.click(screen.getByRole('button', { name: CREATE_LABEL }))
    const dialog = await screen.findByRole('dialog')
    expect(
      within(dialog).getByText('agentV2.agentDetail.access.remoteApiKeys.generateTitle'),
    ).toBeInTheDocument()

    await userEvent.type(
      within(dialog).getByPlaceholderText(
        'agentV2.agentDetail.access.remoteApiKeys.namePlaceholder',
      ),
      'ci-refresh',
    )
    await userEvent.click(within(dialog).getByRole('button', { name: CREATE_LABEL }))

    expect(mockCreateAsync).toHaveBeenCalledWith({ appId: 'app-1', name: 'ci-refresh' })
    expect((await screen.findAllByText(/olb-secret-full-token/)).length).toBeGreaterThan(0)
    expect(
      screen.getByText(
        /https:\/\/api\.dify\.example\.com\/v1\/login-bindings\/manage\/triggers\/bulk-authorize/,
      ),
    ).toBeInTheDocument()
    expect(
      screen.getByText('agentV2.agentDetail.access.remoteApiKeys.onceOnlyTip'),
    ).toBeInTheDocument()
  })
})
