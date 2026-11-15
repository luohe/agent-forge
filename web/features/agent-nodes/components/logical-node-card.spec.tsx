import type { LogicalNodeView } from '../models'
import { screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { render } from '@/test/console/render'
import { LogicalNodeCard } from './logical-node-card'

// D3：NodeCardActions 变真实后会调用运行时 mutation hooks（react-query 需要 Provider），
// 这里仅补充桩使其可渲染；本文件的断言语义（D2 已锁定）不变。
vi.mock('../hooks/use-node-mutations', () => ({
  useOfflineAgentNode: () => ({ mutate: vi.fn(), isPending: false }),
  useOnlineAgentNode: () => ({ mutate: vi.fn(), isPending: false }),
  useDeploymentOffAgentNode: () => ({ mutate: vi.fn(), isPending: false }),
  useDeploymentOnAgentNode: () => ({ mutate: vi.fn(), isPending: false }),
}))
vi.mock('./migrate-wizard', () => ({
  MigrateWizard: () => null,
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

const renderCard = (node: LogicalNodeView, handlers: Partial<Parameters<typeof LogicalNodeCard>[0]> = {}) => {
  const props = {
    node,
    onBind: vi.fn(),
    onDelete: vi.fn(),
    onEdit: vi.fn(),
    onUnbind: vi.fn(),
    ...handlers,
  }
  render(
    <ul>
      <LogicalNodeCard {...props} />
    </ul>,
  )
  return props
}

describe('LogicalNodeCard 动作矩阵', () => {
  it('未绑定节点渲染「绑定真实节点 / 编辑 / 删除」，不渲染「解绑」', () => {
    renderCard(createNode({ physical_node_id: null, internal_url: null }))

    expect(screen.getByRole('button', { name: 'agentNodes.actions.bind' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'agentNodes.actions.edit' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'agentNodes.actions.delete' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'agentNodes.actions.unbind' })).not.toBeInTheDocument()
  })

  it.each(['online', 'offline', 'heartbeat-stale'] as const)('已绑定节点（%s）渲染「编辑 / 解绑」，不渲染「绑定 / 删除」', (state) => {
    const node = createNode()
    if (state === 'offline') node.service_state = 'offline'
    if (state === 'heartbeat-stale') node.heartbeat_alive = false
    renderCard(node)

    expect(screen.queryByRole('button', { name: 'agentNodes.actions.bind' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'agentNodes.actions.edit' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'agentNodes.actions.delete' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'agentNodes.actions.unbind' })).toBeInTheDocument()
  })

  it('点击动作按钮调用对应回调并透传节点', async () => {
    const user = userEvent.setup()
    const node = createNode({ physical_node_id: null, internal_url: null })
    const props = renderCard(node)

    await user.click(screen.getByRole('button', { name: 'agentNodes.actions.bind' }))
    expect(props.onBind).toHaveBeenCalledWith(node)

    await user.click(screen.getByRole('button', { name: 'agentNodes.actions.edit' }))
    expect(props.onEdit).toHaveBeenCalledWith(node)

    await user.click(screen.getByRole('button', { name: 'agentNodes.actions.delete' }))
    expect(props.onDelete).toHaveBeenCalledWith(node)
  })
})

describe('LogicalNodeCard 徽标可访问性（文字 + 状态）', () => {
  it('未绑定节点渲染「未绑定」文字徽标', () => {
    renderCard(createNode({ physical_node_id: null, internal_url: null }))
    expect(screen.getByText('agentNodes.status.unbound')).toBeInTheDocument()
  })

  it('在线节点渲染「在线」文字徽标', () => {
    renderCard(createNode())
    expect(screen.getByText('agentNodes.status.online')).toBeInTheDocument()
  })

  it('下线节点渲染「下线」文字徽标', () => {
    renderCard(createNode({ service_state: 'offline' }))
    expect(screen.getByText('agentNodes.status.offline')).toBeInTheDocument()
  })

  it('心跳丢失节点渲染「心跳异常」文字徽标', () => {
    renderCard(createNode({ heartbeat_alive: false }))
    expect(screen.getByText('agentNodes.status.heartbeatStale')).toBeInTheDocument()
  })

  it('已停用投放是在线徽标之外的追加徽标，不替换主徽标', () => {
    renderCard(createNode({ deployment_enabled: false }))
    expect(screen.getByText('agentNodes.status.online')).toBeInTheDocument()
    expect(screen.getByText('agentNodes.status.deploymentDisabled')).toBeInTheDocument()
  })

  it('非在线态不渲染「已停用投放」追加徽标', () => {
    renderCard(createNode({ service_state: 'offline', deployment_enabled: false }))
    expect(screen.queryByText('agentNodes.status.deploymentDisabled')).not.toBeInTheDocument()
  })
})

describe('LogicalNodeCard 元信息', () => {
  it('已绑定节点展示绑定物理节点、内部地址、心跳、应用数、磁盘', () => {
    renderCard(createNode())
    expect(screen.getByText('p-10-0-0-11')).toBeInTheDocument()
    expect(screen.getByText('http://10.0.0.11:8100')).toBeInTheDocument()
    expect(screen.getByText('agentNodes.card.heartbeatNormal')).toBeInTheDocument()
    expect(screen.getByText('12')).toBeInTheDocument()
    expect(screen.getByText('62%')).toBeInTheDocument()
  })

  it('未绑定节点展示「未绑定」占位', () => {
    renderCard(createNode({ physical_node_id: null, internal_url: null, disk_free_pct: null, disk_free_gb: null, app_count: 0 }))
    expect(screen.getByText('agentNodes.card.notBound')).toBeInTheDocument()
  })
})
