import type { LogicalNodeView, PhysicalNodeView } from '../models'
import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { render } from '@/test/console/render'
import { BindNodeDialog } from './bind-node-dialog'

const { mockPool, mockLogicalNodes, bindMutate } = vi.hoisted(() => ({
  mockPool: { current: [] as PhysicalNodeView[] },
  mockLogicalNodes: { current: [] as LogicalNodeView[] },
  bindMutate: vi.fn(),
}))

vi.mock('../hooks/use-physical-node-pool', () => ({
  usePhysicalNodePool: () => ({ data: { physical_nodes: mockPool.current }, isPending: false }),
}))

vi.mock('../hooks/use-node-mgmt-list', () => ({
  useNodeMgmtList: () => ({ data: { nodes: mockLogicalNodes.current }, isPending: false }),
}))

vi.mock('../hooks/use-node-mutations', () => ({
  useBindAgentNode: () => ({ mutate: bindMutate, isPending: false }),
}))

const createLogicalNode = (overrides: Partial<LogicalNodeView> = {}): LogicalNodeView => ({
  node_id: 'node-prod-01',
  display_name: '生产集群 A',
  allowed_tenants: '',
  max_apps: null,
  deployment_enabled: true,
  service_state: 'serving',
  status: 'online',
  physical_node_id: null,
  internal_url: null,
  heartbeat_alive: true,
  disk_free_gb: null,
  disk_free_pct: null,
  app_count: 0,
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

const renderDialog = (node: LogicalNodeView | null = createLogicalNode(), preselectedPhysicalId: string | null = null) => {
  const onClose = vi.fn()
  render(
    <BindNodeDialog open node={node} preselectedPhysicalId={preselectedPhysicalId} onClose={onClose} />,
  )
  return { onClose }
}

describe('BindNodeDialog 空态', () => {
  beforeEach(() => {
    mockPool.current = []
    mockLogicalNodes.current = []
    bindMutate.mockClear()
  })

  it('资源池为空时展示空态文案，「确认绑定」置灰', () => {
    renderDialog()

    expect(screen.getByText('agentNodes.bind.emptyPhysical')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'agentNodes.bind.confirm' })).toBeDisabled()
    expect(screen.queryByRole('radio')).not.toBeInTheDocument()
  })
})

describe('BindNodeDialog 绑定流程', () => {
  beforeEach(() => {
    mockPool.current = [createPhysicalNode()]
    mockLogicalNodes.current = []
    bindMutate.mockClear()
  })

  it('选中真实节点后可确认，提交 nodeId 与 physical_node_id/internal_url', async () => {
    const user = userEvent.setup()
    const target = createLogicalNode()
    const { onClose } = renderDialog(target)

    const option = screen.getByRole('radio', { name: /p-10-0-0-15/ })
    await user.click(option)
    await user.click(screen.getByRole('button', { name: 'agentNodes.bind.confirm' }))

    expect(bindMutate).toHaveBeenCalledWith(
      {
        nodeId: 'node-prod-01',
        payload: { physical_node_id: 'p-10-0-0-15', internal_url: 'http://10.0.0.15:8100' },
      },
      expect.objectContaining({ onSuccess: expect.any(Function), onError: expect.any(Function) }),
    )
    expect(onClose).not.toHaveBeenCalled()
  })

  it('真实节点缺少 internal_url 时选项禁用并给出提示', () => {
    mockPool.current = [createPhysicalNode({ internal_url: null })]
    renderDialog()

    const option = screen.getByRole('radio', { name: /p-10-0-0-15/ })
    // base-ui RadioItem 用 aria-disabled 表达禁用（非原生 disabled 属性）
    expect(option).toHaveAttribute('aria-disabled', 'true')
    expect(screen.getByText('agentNodes.bind.internalUrlMissing')).toBeInTheDocument()
  })

  it('从资源池入口打开时预选该物理，并要求选择逻辑节点后才可确认', async () => {
    const user = userEvent.setup()
    mockLogicalNodes.current = [
      createLogicalNode({ node_id: 'node-a', display_name: '节点 A' }),
      createLogicalNode({ node_id: 'node-b', display_name: '节点 B' }),
    ]
    renderDialog(null, 'p-10-0-0-15')

    expect(screen.getByRole('radio', { name: /p-10-0-0-15/ })).toBeChecked()
    expect(screen.getByRole('button', { name: 'agentNodes.bind.confirm' })).toBeDisabled()

    await user.click(screen.getByRole('radio', { name: /节点 A/ }))
    await user.click(screen.getByRole('button', { name: 'agentNodes.bind.confirm' }))

    expect(bindMutate).toHaveBeenCalledWith(
      {
        nodeId: 'node-a',
        payload: { physical_node_id: 'p-10-0-0-15', internal_url: 'http://10.0.0.15:8100' },
      },
      expect.objectContaining({ onSuccess: expect.any(Function), onError: expect.any(Function) }),
    )
  })

  it('绑定冲突错误内联提示并保留选择', async () => {
    const user = userEvent.setup()
    renderDialog()

    bindMutate.mockImplementation((_args, options) => {
      options?.onError?.({ json: async () => ({ code: 'binding_conflict', message: 'conflict' }) })
    })

    await user.click(screen.getByRole('radio', { name: /p-10-0-0-15/ }))
    await user.click(screen.getByRole('button', { name: 'agentNodes.bind.confirm' }))

    await waitFor(() => {
      expect(screen.getByText('agentNodes.bind.errorConflict')).toBeInTheDocument()
    })
    expect(screen.getByRole('radio', { name: /p-10-0-0-15/ })).toBeChecked()
  })
})
