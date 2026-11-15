import type { LogicalNodeView } from '../models'
import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { render } from '@/test/console/render'
import { NodeCardActions } from './node-card-actions'

const { offlineMutate, onlineMutate, deploymentOffMutate, deploymentOnMutate, toastError } = vi.hoisted(() => ({
  offlineMutate: vi.fn(),
  onlineMutate: vi.fn(),
  deploymentOffMutate: vi.fn(),
  deploymentOnMutate: vi.fn(),
  toastError: vi.fn(),
}))

vi.mock('../hooks/use-node-mutations', () => ({
  useOfflineAgentNode: () => ({ mutate: offlineMutate, isPending: false }),
  useOnlineAgentNode: () => ({ mutate: onlineMutate, isPending: false }),
  useDeploymentOffAgentNode: () => ({ mutate: deploymentOffMutate, isPending: false }),
  useDeploymentOnAgentNode: () => ({ mutate: deploymentOnMutate, isPending: false }),
}))

// 换机向导在 migrate-wizard.spec.tsx 独立覆盖，这里用桩隔离动作矩阵断言
vi.mock('./migrate-wizard', () => ({
  MigrateWizard: () => <div data-testid="migrate-wizard" />,
}))

vi.mock('@langgenius/dify-ui/toast', () => ({
  toast: { error: toastError },
}))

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

describe('NodeCardActions 动作矩阵', () => {
  it('未绑定节点不渲染任何运行时按钮', () => {
    const { container } = render(<NodeCardActions node={createNode({ physical_node_id: null, internal_url: null })} />)

    expect(screen.queryByRole('button')).not.toBeInTheDocument()
    expect(container).toBeEmptyDOMElement()
  })

  it('在线（未停用投放）渲染「下线 / 停用投放 / 换机」', () => {
    render(<NodeCardActions node={createNode()} />)

    expect(screen.getByRole('button', { name: 'agentNodes.actions.offline' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'agentNodes.actions.deploymentOff' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'agentNodes.actions.migrate' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'agentNodes.actions.online' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'agentNodes.actions.deploymentOn' })).not.toBeInTheDocument()
  })

  it('在线（已停用投放）渲染「下线 / 恢复投放 / 换机」', () => {
    render(<NodeCardActions node={createNode({ deployment_enabled: false })} />)

    expect(screen.getByRole('button', { name: 'agentNodes.actions.offline' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'agentNodes.actions.deploymentOn' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'agentNodes.actions.migrate' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'agentNodes.actions.deploymentOff' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'agentNodes.actions.online' })).not.toBeInTheDocument()
  })

  it('下线节点渲染「上线 / 换机」', () => {
    render(<NodeCardActions node={createNode({ service_state: 'offline' })} />)

    expect(screen.getByRole('button', { name: 'agentNodes.actions.online' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'agentNodes.actions.migrate' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'agentNodes.actions.offline' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'agentNodes.actions.deploymentOff' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'agentNodes.actions.deploymentOn' })).not.toBeInTheDocument()
  })

  it.each([
    ['心跳丢失', { heartbeat_alive: false }],
    ['物理节点上报 offline', { status: 'offline' as const }],
  ])('心跳异常节点（%s）渲染「下线 / 换机」', (_label, overrides) => {
    render(<NodeCardActions node={createNode(overrides)} />)

    expect(screen.getByRole('button', { name: 'agentNodes.actions.offline' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'agentNodes.actions.migrate' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'agentNodes.actions.online' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'agentNodes.actions.deploymentOff' })).not.toBeInTheDocument()
  })
})

describe('NodeCardActions 下线二次确认', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('点击「下线」弹出二次确认，确认后以 node_id 提交', async () => {
    const user = userEvent.setup()
    render(<NodeCardActions node={createNode()} />)

    await user.click(screen.getByRole('button', { name: 'agentNodes.actions.offline' }))
    const dialog = screen.getByRole('alertdialog')
    expect(within(dialog).getByText('agentNodes.offlineConfirm.title')).toBeInTheDocument()
    expect(within(dialog).getByText('agentNodes.offlineConfirm.description')).toBeInTheDocument()

    await user.click(within(dialog).getByRole('button', { name: 'agentNodes.offlineConfirm.confirm' }))
    expect(offlineMutate).toHaveBeenCalledWith(
      'node-prod-01',
      expect.objectContaining({ onSuccess: expect.any(Function), onError: expect.any(Function) }),
    )
  })

  it('下线成功后关闭确认框', async () => {
    const user = userEvent.setup()
    offlineMutate.mockImplementation((_nodeId: string, options?: { onSuccess?: () => void }) => {
      options?.onSuccess?.()
    })
    render(<NodeCardActions node={createNode()} />)

    await user.click(screen.getByRole('button', { name: 'agentNodes.actions.offline' }))
    await user.click(screen.getByRole('button', { name: 'agentNodes.offlineConfirm.confirm' }))

    await waitFor(() => {
      expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
    })
  })

  it('下线失败时内联提示结构化错误（node_not_bound）并保留确认框', async () => {
    const user = userEvent.setup()
    offlineMutate.mockImplementation((_nodeId: string, options?: { onError?: (error: unknown) => void }) => {
      options?.onError?.({ json: async () => ({ code: 'node_not_bound', message: 'not bound' }) })
    })
    render(<NodeCardActions node={createNode()} />)

    await user.click(screen.getByRole('button', { name: 'agentNodes.actions.offline' }))
    await user.click(screen.getByRole('button', { name: 'agentNodes.offlineConfirm.confirm' }))

    await waitFor(() => {
      expect(screen.getByText('agentNodes.runtime.errorNotBound')).toBeInTheDocument()
    })
    expect(screen.getByRole('alertdialog')).toBeInTheDocument()
  })

  it('非结构化错误内联回通用提示', async () => {
    const user = userEvent.setup()
    offlineMutate.mockImplementation((_nodeId: string, options?: { onError?: (error: unknown) => void }) => {
      options?.onError?.(new Error('boom'))
    })
    render(<NodeCardActions node={createNode()} />)

    await user.click(screen.getByRole('button', { name: 'agentNodes.actions.offline' }))
    await user.click(screen.getByRole('button', { name: 'agentNodes.offlineConfirm.confirm' }))

    await waitFor(() => {
      expect(screen.getByText('agentNodes.runtime.failedOffline')).toBeInTheDocument()
    })
  })
})

describe('NodeCardActions 直接动作（无二次确认）', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it.each([
    ['下线节点的「上线」', { service_state: 'offline' as const }, 'agentNodes.actions.online', () => onlineMutate],
    ['在线节点的「停用投放」', {}, 'agentNodes.actions.deploymentOff', () => deploymentOffMutate],
    ['已停用投放节点的「恢复投放」', { deployment_enabled: false }, 'agentNodes.actions.deploymentOn', () => deploymentOnMutate],
  ])('%s直接以 node_id 提交', async (_label, overrides, name, getMutate) => {
    const user = userEvent.setup()
    render(<NodeCardActions node={createNode(overrides)} />)

    await user.click(screen.getByRole('button', { name }))

    // 无二次确认：不应出现 alertdialog
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
    expect(getMutate()).toHaveBeenCalledWith(
      'node-prod-01',
      expect.objectContaining({ onError: expect.any(Function) }),
    )
  })

  it('直接动作失败时非结构化错误回通用 toast', async () => {
    const user = userEvent.setup()
    onlineMutate.mockImplementation((_nodeId: string, options?: { onError?: (error: unknown) => void }) => {
      options?.onError?.(new Error('boom'))
    })
    render(<NodeCardActions node={createNode({ service_state: 'offline' })} />)

    await user.click(screen.getByRole('button', { name: 'agentNodes.actions.online' }))

    await waitFor(() => {
      expect(toastError).toHaveBeenCalledWith('agentNodes.runtime.failedOnline')
    })
  })

  it('直接动作失败时结构化 node_not_bound 以结构化文案 toast', async () => {
    const user = userEvent.setup()
    deploymentOffMutate.mockImplementation((_nodeId: string, options?: { onError?: (error: unknown) => void }) => {
      options?.onError?.({ json: async () => ({ code: 'node_not_bound' }) })
    })
    render(<NodeCardActions node={createNode()} />)

    await user.click(screen.getByRole('button', { name: 'agentNodes.actions.deploymentOff' }))

    await waitFor(() => {
      expect(toastError).toHaveBeenCalledWith('agentNodes.runtime.errorNotBound')
    })
  })
})

describe('NodeCardActions 换机入口', () => {
  it('点击「换机」打开换机向导并透传节点', async () => {
    const user = userEvent.setup()
    render(<NodeCardActions node={createNode()} />)

    expect(screen.queryByTestId('migrate-wizard')).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'agentNodes.actions.migrate' }))
    expect(screen.getByTestId('migrate-wizard')).toBeInTheDocument()
  })
})
