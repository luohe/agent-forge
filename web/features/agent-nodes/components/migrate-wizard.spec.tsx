import type { LogicalNodeView } from '../models'
import type { BackupLatestResponse } from '@/service/agent-workspace-backup'
import { screen } from '@testing-library/react'
import { render } from '@/test/console/render'
import { MigrateWizard } from './migrate-wizard'

const { latestState } = vi.hoisted(() => ({
  latestState: { current: { data: undefined as BackupLatestResponse | undefined, isPending: false } },
}))

// 检查表只依赖 useBackupLatest；打桩隔离服务端。
vi.mock('@/service/agent-workspace-backup', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/service/agent-workspace-backup')>()
  return {
    ...actual,
    useBackupLatest: () => latestState.current,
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

const renderWizard = (node: LogicalNodeView) => {
  return render(<MigrateWizard open node={node} onClose={vi.fn()} />)
}

const setLatest = (data: BackupLatestResponse | undefined, isPending = false) => {
  latestState.current = { data, isPending }
}

describe('MigrateWizard 换机指引清单（只读四步）', () => {
  beforeEach(() => {
    setLatest(undefined)
  })

  it('渲染四步标题与指引入口文案：备份 → 下线 → 解绑 → 绑定+恢复', () => {
    renderWizard(createNode())

    expect(screen.getByText('agentNodes.migrate.stepBackup')).toBeInTheDocument()
    expect(screen.getByText('agentNodes.migrate.stepOffline')).toBeInTheDocument()
    expect(screen.getByText('agentNodes.migrate.stepUnbind')).toBeInTheDocument()
    expect(screen.getByText('agentNodes.migrate.stepBindRestore')).toBeInTheDocument()
    expect(screen.getByText('agentNodes.migrate.guideBackup')).toBeInTheDocument()
    expect(screen.getByText('agentNodes.migrate.guideOffline')).toBeInTheDocument()
    expect(screen.getByText('agentNodes.migrate.guideUnbind')).toBeInTheDocument()
    expect(screen.getByText('agentNodes.migrate.guideBindRestore')).toBeInTheDocument()
  })

  it('清单只读：不渲染任何执行动作按钮，仅保留关闭', () => {
    renderWizard(createNode())

    expect(
      screen.queryByRole('button', { name: 'agentNodes.migrate.backupAction' }),
    ).not.toBeInTheDocument()
    expect(
      screen.queryByRole('button', { name: 'agentNodes.migrate.unbindAction' }),
    ).not.toBeInTheDocument()
    expect(
      screen.queryByRole('button', { name: 'agentNodes.migrate.bindAction' }),
    ).not.toBeInTheDocument()
    expect(
      screen.queryByRole('button', { name: 'agentNodes.migrate.restoreAction' }),
    ).not.toBeInTheDocument()
    expect(
      screen.getByRole('button', { name: 'agentNodes.migrate.finish' }),
    ).toBeInTheDocument()
  })

  it('备份步状态：账本最近快照 → 显示「最近备份 …」；无账本行 → 「尚未备份」', () => {
    setLatest({ enabled: true, latest: { time: '2026-11-18T01:48:00Z', count: 12 } })
    renderWizard(createNode())
    // 插值文案在测试 i18n 下渲染为 key:{参数} 形态，用正则匹配 key 前缀
    expect(screen.getByText(/agentNodes\.migrate\.statusBackupDone/)).toBeInTheDocument()

    setLatest({ enabled: false, latest: null })
    renderWizard(createNode())
    expect(screen.getByText('agentNodes.migrate.statusBackupPending')).toBeInTheDocument()
  })

  it('备份查询在途时备份步显示加载文案', () => {
    setLatest(undefined, true)
    renderWizard(createNode())
    expect(screen.getByText('agentNodes.migrate.latestLoading')).toBeInTheDocument()
  })

  it('下线步状态：已下线 → 「已下线」；在线 → 「在线服务中」；已解绑 → 「已脱离旧机」', () => {
    renderWizard(createNode({ service_state: 'offline' }))
    expect(screen.getByText('agentNodes.migrate.statusOfflineDone')).toBeInTheDocument()

    renderWizard(createNode())
    expect(screen.getByText('agentNodes.migrate.statusOfflinePending')).toBeInTheDocument()

    renderWizard(createNode({ physical_node_id: null, internal_url: null }))
    expect(screen.getByText('agentNodes.migrate.statusOfflineSkipped')).toBeInTheDocument()
  })

  it('解绑步与绑定+恢复步状态随 physical_node_id 翻转', () => {
    renderWizard(createNode())
    // 已绑定：解绑步待办（已绑定 {physical}）、绑定+恢复步完成（✓）
    expect(screen.getByText(/agentNodes\.migrate\.statusUnbindPending/)).toBeInTheDocument()
    expect(screen.getByText(/agentNodes\.migrate\.statusBindRestoreDone/)).toBeInTheDocument()

    renderWizard(createNode({ physical_node_id: null, internal_url: null }))
    // 已解绑：解绑步完成（✓）、绑定+恢复步待办（未绑定）
    expect(screen.getByText('agentNodes.migrate.statusUnbindDone')).toBeInTheDocument()
    expect(screen.getByText('agentNodes.migrate.statusBindRestorePending')).toBeInTheDocument()
  })

  it('展示节点名称与逻辑 id，attachments 提示恒在', () => {
    renderWizard(createNode({ display_name: '生产集群 A' }))
    // display_name 与「 · 」+ node_id 同处一个描述节点，精确匹配会落空——用正则匹配片段
    expect(screen.getByText(/生产集群 A/)).toBeInTheDocument()
    expect(screen.getByText(/node-prod-01/)).toBeInTheDocument()
    expect(screen.getByText('agentNodes.migrate.attachmentsNote')).toBeInTheDocument()
  })
})
