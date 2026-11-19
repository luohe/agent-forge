import type { LogicalNodeView, PhysicalNodeView } from '../models'
import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { render } from '@/test/console/render'
import { NodeManagementPage } from './node-management-page'

const { mockNodes, mockPool, createMutate, updateMutate, deleteMutate, bindMutate, unbindMutate } =
  vi.hoisted(() => ({
    mockNodes: { current: [] as LogicalNodeView[] },
    mockPool: { current: [] as PhysicalNodeView[] },
    createMutate: vi.fn(),
    updateMutate: vi.fn(),
    deleteMutate: vi.fn(),
    bindMutate: vi.fn(),
    unbindMutate: vi.fn(),
  }))

vi.mock('../hooks/use-node-mgmt-list', () => ({
  useNodeMgmtList: () => ({ data: { nodes: mockNodes.current }, isPending: false }),
}))

vi.mock('../hooks/use-physical-node-pool', () => ({
  usePhysicalNodePool: () => ({ data: { physical_nodes: mockPool.current }, isPending: false }),
}))

vi.mock('../hooks/use-node-mutations', () => ({
  useCreateAgentNode: () => ({ mutate: createMutate, isPending: false }),
  useUpdateAgentNode: () => ({ mutate: updateMutate, isPending: false }),
  useDeleteAgentNode: () => ({ mutate: deleteMutate, isPending: false }),
  useBindAgentNode: () => ({ mutate: bindMutate, isPending: false }),
  useUnbindAgentNode: () => ({ mutate: unbindMutate, isPending: false }),
  // D3 附加：NodeCardActions 的运行时动作 hooks（仅补充桩，不改变既有断言）
  useOfflineAgentNode: () => ({ mutate: vi.fn(), isPending: false }),
  useOnlineAgentNode: () => ({ mutate: vi.fn(), isPending: false }),
  useDeploymentOffAgentNode: () => ({ mutate: vi.fn(), isPending: false }),
  useDeploymentOnAgentNode: () => ({ mutate: vi.fn(), isPending: false }),
}))

// D3 附加：换机向导在页面测试中不打开，树内不实例化
vi.mock('./migrate-wizard', () => ({
  MigrateWizard: () => null,
}))

// 物理池「清空应用内容」的 service mutation + 组件里的 useQueryClient（都依赖 provider），统统打桩
vi.mock('@/service/agent-node-mgmt', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/service/agent-node-mgmt')>()
  return {
    ...actual,
    useWipePhysicalNode: () => ({ mutate: vi.fn(), isPending: false }),
  }
})

vi.mock('@tanstack/react-query', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@tanstack/react-query')>()
  return {
    ...actual,
    useQueryClient: () => ({ invalidateQueries: vi.fn(), clear: vi.fn(), getQueryData: vi.fn(), setQueryData: vi.fn() }),
  }
})

// agent-workspace-backup 附加：节点卡「备份全部应用」的 service mutation（react-query），打桩隔离
vi.mock('@/service/agent-workspace-backup', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/service/agent-workspace-backup')>()
  return {
    ...actual,
    useBackupNode: () => ({ mutate: vi.fn(), isPending: false }),
    useBackupProgress: () => ({ data: undefined }),
    useRestoreWorkspaceBackup: () => ({ mutate: vi.fn(), isPending: false }),
    useBackupSnapshots: () => ({ data: undefined, isPending: false }),
  }
})

const createNode = (overrides: Partial<LogicalNodeView> = {}): LogicalNodeView => ({
  node_id: 'node-prod-01',
  display_name: '生产集群 A',
  allowed_tenants: '',
  max_apps: null,
  deployment_enabled: true,
  service_state: 'serving',
  status: 'online',
  physical_node_id: 'p-10-0-0-11',
  internal_url: 'http://10.0.0.11:8100',
  heartbeat_alive: true,
  disk_free_gb: 512,
  disk_free_pct: 62,
  app_count: 12,
  ...overrides,
})

const createPhysicalNode = (overrides: Partial<PhysicalNodeView> = {}): PhysicalNodeView => ({
  physical_node_id: 'p-10-0-0-15',
  internal_url: 'http://10.0.0.15:8100',
  heartbeat_alive: true,
  disk_free_gb: 900,
  disk_free_pct: 88,
  cpu_pct: 12,
  mem_pct: 30,
  ...overrides,
})

describe('NodeManagementPage 汇总瓷片与图例', () => {
  beforeEach(() => {
    mockNodes.current = []
    mockPool.current = []
  })

  it('按有效状态统计四枚瓷片：总数 / 在线·绑定 / 下线 / 未绑定资源', () => {
    mockNodes.current = [
      createNode({ node_id: 'n-online' }),
      createNode({ node_id: 'n-offline', service_state: 'offline' }),
      createNode({ node_id: 'n-unbound', physical_node_id: null, internal_url: null }),
    ]
    mockPool.current = [createPhysicalNode(), createPhysicalNode({ physical_node_id: 'p-2' })]

    render(<NodeManagementPage />)

    const totalTile = screen.getByText('agentNodes.summary.total').parentElement!
    expect(within(totalTile).getByText('3')).toBeInTheDocument()

    const onlineTile = screen.getByText('agentNodes.summary.onlineBound').parentElement!
    expect(within(onlineTile).getByText('1')).toBeInTheDocument()

    const offlineTile = screen.getByText('agentNodes.summary.offline').parentElement!
    expect(within(offlineTile).getByText('1')).toBeInTheDocument()

    const poolTile = screen.getByText('agentNodes.summary.unboundResources').parentElement!
    expect(within(poolTile).getByText('2')).toBeInTheDocument()
  })

  it('图例展示四种状态文字标签', () => {
    render(<NodeManagementPage />)

    const legend = screen.getByTestId('node-mgmt-legend')
    expect(within(legend).getByText('agentNodes.status.online')).toBeInTheDocument()
    expect(within(legend).getByText('agentNodes.status.offline')).toBeInTheDocument()
    expect(within(legend).getByText('agentNodes.status.unbound')).toBeInTheDocument()
    expect(within(legend).getByText('agentNodes.status.deploymentDisabled')).toBeInTheDocument()
  })
})

describe('NodeManagementPage 结构动作流', () => {
  beforeEach(() => {
    mockPool.current = []
    unbindMutate.mockClear()
  })

  it('已绑定节点点「解绑」弹二次确认，确认后调用 unbind mutation', async () => {
    const user = userEvent.setup()
    // A 方案: 解绑按钮只在节点下线后可点, 这里造一台已下线的节点
    const node = createNode({ service_state: 'offline' })
    mockNodes.current = [node]

    render(<NodeManagementPage />)
    await user.click(screen.getByRole('button', { name: 'agentNodes.actions.unbind' }))

    const dialog = await screen.findByRole('alertdialog')
    expect(within(dialog).getByText('agentNodes.unbind.title')).toBeInTheDocument()
    expect(within(dialog).getByText('agentNodes.unbind.description')).toBeInTheDocument()

    await user.click(within(dialog).getByRole('button', { name: 'agentNodes.unbind.confirm' }))
    expect(unbindMutate).toHaveBeenCalledWith(
      'node-prod-01',
      expect.objectContaining({ onSuccess: expect.any(Function), onError: expect.any(Function) }),
    )
  })

  it('未绑定节点点「删除」弹二次确认，确认后调用 delete mutation', async () => {
    const user = userEvent.setup()
    mockNodes.current = [createNode({ physical_node_id: null, internal_url: null })]
    deleteMutate.mockClear()

    render(<NodeManagementPage />)
    await user.click(screen.getByRole('button', { name: 'agentNodes.actions.delete' }))

    const dialog = await screen.findByRole('alertdialog')
    expect(within(dialog).getByText('agentNodes.delete.title')).toBeInTheDocument()

    await user.click(within(dialog).getByRole('button', { name: 'agentNodes.delete.confirm' }))
    expect(deleteMutate).toHaveBeenCalledWith(
      'node-prod-01',
      expect.objectContaining({ onSuccess: expect.any(Function), onError: expect.any(Function) }),
    )
  })

  it('资源池卡片点「绑定到…」打开绑定对话框', async () => {
    const user = userEvent.setup()
    mockNodes.current = []
    mockPool.current = [createPhysicalNode()]

    render(<NodeManagementPage />)
    await user.click(screen.getByRole('button', { name: 'agentNodes.pool.bindTo' }))

    const dialog = await screen.findByRole('dialog')
    expect(
      within(dialog).getByRole('heading', { name: 'agentNodes.bind.title' }),
    ).toBeInTheDocument()
  })

  it('点「新建逻辑节点」打开新建对话框', async () => {
    const user = userEvent.setup()
    mockNodes.current = []
    mockPool.current = []

    render(<NodeManagementPage />)
    await user.click(screen.getByRole('button', { name: 'agentNodes.page.create' }))

    const dialog = await screen.findByRole('dialog')
    expect(
      within(dialog).getByRole('heading', { name: 'agentNodes.create.title' }),
    ).toBeInTheDocument()
  })
})
