import type { LogicalNodeView } from '../models'
import type { NodeBackupResultItem } from '@/service/agent-workspace-backup'
import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { render } from '@/test/console/render'
import { LogicalNodeCard } from './logical-node-card'

const { backupNodeMutate, backupPending, backupProgress, toastError } = vi.hoisted(() => ({
  backupNodeMutate: vi.fn(),
  backupPending: { current: false },
  backupProgress: {
    current: undefined as
      | {
          run: { done_count: number; total_count: number; phase: string } | null
          items: []
        }
      | undefined,
  },
  toastError: vi.fn(),
}))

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
vi.mock('./restore-workspace-panel', () => ({
  RestoreWorkspacePanel: () => null,
}))

// agent-workspace-backup：一键备份走 service 层 mutation（react-query），打桩隔离。
vi.mock('@/service/agent-workspace-backup', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/service/agent-workspace-backup')>()
  return {
    ...actual,
    useBackupNode: () => ({ mutate: backupNodeMutate, isPending: backupPending.current }),
    useBackupProgress: () => ({ data: backupProgress.current }),
  }
})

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

const renderCard = (
  node: LogicalNodeView,
  handlers: Partial<Parameters<typeof LogicalNodeCard>[0]> = {},
) => {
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
  it('未绑定节点渲染「绑定真实节点 / 编辑 / 删除」，不渲染「解绑 / 备份全部应用 / 恢复」', () => {
    renderCard(createNode({ physical_node_id: null, internal_url: null }))

    expect(screen.getByRole('button', { name: 'agentNodes.actions.bind' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'agentNodes.actions.edit' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'agentNodes.actions.delete' })).toBeInTheDocument()
    expect(
      screen.queryByRole('button', { name: 'agentNodes.actions.unbind' }),
    ).not.toBeInTheDocument()
    expect(
      screen.queryByRole('button', { name: 'agentNodes.backup.cardAction' }),
    ).not.toBeInTheDocument()
    expect(
      screen.queryByRole('button', { name: 'agentNodes.actions.restore' }),
    ).not.toBeInTheDocument()
    // 换机指引入口只对已绑定节点渲染
    expect(
      screen.queryByRole('button', { name: 'agentNodes.migrate.title' }),
    ).not.toBeInTheDocument()
  })

  it.each(['online', 'offline', 'heartbeat-stale'] as const)(
    '已绑定节点（%s）渲染「编辑 / 解绑 / 恢复」，不渲染「绑定 / 删除」',
    (state) => {
      const node = createNode()
      if (state === 'offline') node.service_state = 'offline'
      if (state === 'heartbeat-stale') node.heartbeat_alive = false
      renderCard(node)

      expect(
        screen.queryByRole('button', { name: 'agentNodes.actions.bind' }),
      ).not.toBeInTheDocument()
      expect(screen.getByRole('button', { name: 'agentNodes.actions.edit' })).toBeInTheDocument()
      expect(
        screen.queryByRole('button', { name: 'agentNodes.actions.delete' }),
      ).not.toBeInTheDocument()
      expect(screen.getByRole('button', { name: 'agentNodes.actions.unbind' })).toBeInTheDocument()
      expect(screen.getByRole('button', { name: 'agentNodes.actions.restore' })).toBeInTheDocument()
      // 换机指引入口（非操作，头部轻量入口）
      expect(screen.getByRole('button', { name: 'agentNodes.migrate.title' })).toBeInTheDocument()
    },
  )

  it('解绑按钮：在线时置灰（附先下线提示），下线后可点', () => {
    const unbindName = 'agentNodes.actions.unbind'
    const restoreName = 'agentNodes.actions.restore'

    renderCard(createNode({ service_state: 'serving' }))
    const onlineUnbind = screen.getByRole('button', { name: unbindName })
    expect(onlineUnbind).toBeDisabled()
    expect(onlineUnbind).toHaveAttribute('title', 'agentNodes.actions.needsOffline')
    // 恢复同样下线前置
    const onlineRestore = screen.getByRole('button', { name: restoreName })
    expect(onlineRestore).toBeDisabled()
    expect(onlineRestore).toHaveAttribute('title', 'agentNodes.actions.needsOffline')

    renderCard(createNode({ service_state: 'offline' }))
    expect(screen.getAllByRole('button', { name: unbindName })[1]).toBeEnabled()
    expect(screen.getAllByRole('button', { name: restoreName })[1]).toBeEnabled()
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
    expect(screen.getByText('512.00 GB')).toBeInTheDocument()
  })

  it('未绑定节点只展示「无真实节点挂载」+ 应用数，不展示心跳/磁盘', () => {
    renderCard(
      createNode({
        physical_node_id: null,
        internal_url: null,
        disk_free_pct: null,
        disk_free_gb: null,
        app_count: 0,
      }),
    )
    expect(screen.getByText('agentNodes.legend.unbound')).toBeInTheDocument()
    expect(screen.getByText('agentNodes.card.metaApps')).toBeInTheDocument()
    expect(screen.queryByText('agentNodes.card.heartbeat')).not.toBeInTheDocument()
    expect(screen.queryByText('agentNodes.card.metaDisk')).not.toBeInTheDocument()
  })
})

describe('LogicalNodeCard 备份全部应用（FR-7）', () => {
  beforeEach(() => {
    backupNodeMutate.mockReset()
    backupPending.current = false
    backupProgress.current = undefined
    toastError.mockReset()
  })

  it.each(['online', 'offline', 'heartbeat-stale'] as const)(
    '已绑定节点（%s）渲染「备份全部应用」按钮',
    (state) => {
      const node = createNode()
      if (state === 'offline') node.service_state = 'offline'
      if (state === 'heartbeat-stale') node.heartbeat_alive = false
      renderCard(node)

      expect(
        screen.getByRole('button', { name: 'agentNodes.backup.cardAction' }),
      ).toBeInTheDocument()
    },
  )

  it('点击「备份全部应用」以 node_id 提交编排 mutation', async () => {
    const user = userEvent.setup()
    renderCard(createNode())

    await user.click(screen.getByRole('button', { name: 'agentNodes.backup.cardAction' }))

    expect(backupNodeMutate).toHaveBeenCalledWith(
      'node-prod-01',
      expect.objectContaining({ onSuccess: expect.any(Function), onError: expect.any(Function) }),
    )
  })

  it('备份进行中按钮禁用（loading 渲染为 aria-disabled + data-disabled）', () => {
    backupPending.current = true
    renderCard(createNode())

    expect(screen.getByRole('button', { name: 'agentNodes.backup.cardAction' })).toHaveAttribute(
      'aria-disabled',
      'true',
    )
  })

  it('进度条仍显示备份进行中时，按钮保持禁用且点击不会再次提交', async () => {
    backupPending.current = false
    backupProgress.current = {
      run: { done_count: 1, total_count: 4, phase: 'backup' },
      items: [],
    }
    const user = userEvent.setup()
    renderCard(createNode())

    expect(screen.getByText('agentNodes.backup.running')).toBeInTheDocument()
    const button = screen.getByRole('button', { name: 'agentNodes.backup.cardAction' })
    expect(button).toHaveAttribute('aria-disabled', 'true')
    await user.click(button)
    expect(backupNodeMutate).not.toHaveBeenCalled()
  })

  it('成功后展示逐 app×role 汇总（成功/在途/失败）', async () => {
    const user = userEvent.setup()
    const results: NodeBackupResultItem[] = [
      {
        app_id: 'app-01',
        runtime_role: 'preview',
        snapshot_key: 'agent-workspace-backup/node-prod-01/app-01/preview/20261115-083000.tar.zst',
        size_bytes: 1024,
        time: '2026-11-15T08:30:00Z',
      },
      { app_id: 'app-01', runtime_role: 'published', error_code: 'backup_in_progress' },
      { app_id: 'app-02', runtime_role: 'preview', error_code: 'backup_io_error' },
    ]
    backupNodeMutate.mockImplementation(
      (
        _nodeId: string,
        options?: { onSuccess?: (data: { results: NodeBackupResultItem[] }) => void },
      ) => {
        options?.onSuccess?.({ results })
      },
    )
    renderCard(createNode())

    await user.click(screen.getByRole('button', { name: 'agentNodes.backup.cardAction' }))

    expect(screen.getByText('agentNodes.backup.resultsTitle')).toBeInTheDocument()
    expect(screen.getAllByText('app-01')).toHaveLength(2)
    expect(screen.getByText('app-02')).toBeInTheDocument()
    expect(screen.getByText('agentNodes.backup.resultSuccess')).toBeInTheDocument()
    expect(screen.getByText('agentNodes.backup.resultInProgress')).toBeInTheDocument()
    expect(screen.getByText('agentNodes.backup.resultFailed')).toBeInTheDocument()
    expect(screen.getAllByText('agentNodes.backup.rolePreview')).toHaveLength(2)
    expect(screen.getByText('agentNodes.backup.rolePublished')).toBeInTheDocument()
    expect(screen.getByText('1.00 KB')).toBeInTheDocument()
  })

  it('空结果（节点名下无应用）展示明确提示', async () => {
    const user = userEvent.setup()
    backupNodeMutate.mockImplementation(
      (
        _nodeId: string,
        options?: { onSuccess?: (data: { results: NodeBackupResultItem[] }) => void },
      ) => {
        options?.onSuccess?.({ results: [] })
      },
    )
    renderCard(createNode())

    await user.click(screen.getByRole('button', { name: 'agentNodes.backup.cardAction' }))

    expect(screen.getByText('agentNodes.backup.resultEmpty')).toBeInTheDocument()
  })

  it('编排请求失败时以 toast 提示，不展示结果区', async () => {
    const user = userEvent.setup()
    backupNodeMutate.mockImplementation(
      (_nodeId: string, options?: { onError?: (error: unknown) => void }) => {
        options?.onError?.(new Error('boom'))
      },
    )
    renderCard(createNode())

    await user.click(screen.getByRole('button', { name: 'agentNodes.backup.cardAction' }))

    await waitFor(() => {
      expect(toastError).toHaveBeenCalledWith('agentNodes.backup.failed')
    })
    expect(screen.queryByText('agentNodes.backup.resultsTitle')).not.toBeInTheDocument()
  })

  it('备份未启用（backup_not_enabled）时 toast 提示结构化文案', async () => {
    const user = userEvent.setup()
    backupNodeMutate.mockImplementation(
      (_nodeId: string, options?: { onError?: (error: unknown) => void }) => {
        options?.onError?.({ json: async () => ({ code: 'backup_not_enabled' }) })
      },
    )
    renderCard(createNode())

    await user.click(screen.getByRole('button', { name: 'agentNodes.backup.cardAction' }))

    await waitFor(() => {
      expect(toastError).toHaveBeenCalledWith('agentNodes.backup.errorNotEnabled')
    })
  })
})
