import type { LogicalNodeView, NodeAppItem } from '../models'
import type {
  BackupSnapshotListResponse,
  RestoreWorkspaceBackupResponse,
} from '@/service/agent-workspace-backup'
import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { render } from '@/test/console/render'
import { RestoreWorkspacePanel } from './restore-workspace-panel'

const {
  mockApps,
  mockAppsError,
  mockSnapshots,
  mockSnapshotsError,
  restoreMutate,
  useNodeAppsMock,
} = vi.hoisted(() => {
  const mockAppsState = { current: null as NodeAppItem[] | null }
  return {
    mockApps: mockAppsState,
    mockAppsError: { current: false },
    // key = `${appId}:${role}`
    mockSnapshots: { current: {} as Record<string, BackupSnapshotListResponse | undefined> },
    mockSnapshotsError: { current: false },
    restoreMutate: vi.fn(),
    useNodeAppsMock: vi.fn((_nodeId: string | undefined) => ({
      data: mockAppsState.current ? { apps: mockAppsState.current } : undefined,
      isPending: false,
      isError: mockAppsError.current,
    })),
  }
})

vi.mock('../hooks/use-node-apps', () => ({
  useNodeApps: useNodeAppsMock,
}))

// 恢复 hook 走桩；错误解析保留真实实现（parseWorkspaceBackupError 文本断言依赖真实 code 映射链）。
vi.mock('@/service/agent-workspace-backup', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/service/agent-workspace-backup')>()
  return {
    ...actual,
    useRestoreWorkspaceBackup: () => ({ mutate: restoreMutate, isPending: false }),
    useBackupSnapshots: (
      _nodeId: string | undefined,
      appId: string | undefined,
      role: string | undefined,
    ) => ({
      data: mockSnapshots.current[`${appId}:${role}`],
      isPending: false,
      isError: mockSnapshotsError.current,
    }),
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
  app_count: 2,
  ...overrides,
})

const APPS: NodeAppItem[] = [
  { app_id: 'app-01', name: '应用 A' },
  { app_id: 'app-02', name: null },
]

const SNAPSHOT_KEY_01_PREVIEW =
  'agent-workspace-backup/node-prod-01/app-01/preview/20261115-083000.tar.zst'

/** 快照列表桩：app-01/preview 有一份快照，app-02/preview 未启用，其余为空。 */
const setupSnapshots = () => {
  mockSnapshots.current = {
    'app-01:preview': {
      enabled: true,
      snapshots: [
        { snapshot_key: SNAPSHOT_KEY_01_PREVIEW, time: '2026-11-15T08:30:00Z', size_bytes: 1024 },
      ],
    },
    'app-01:published': { enabled: true, snapshots: [] },
    'app-02:preview': { enabled: false, snapshots: [] },
    'app-02:published': { enabled: true, snapshots: [] },
  }
}

const renderPanel = () => {
  const onClose = vi.fn()
  render(<RestoreWorkspacePanel open node={createNode()} onClose={onClose} />)
  return { onClose }
}

describe('RestoreWorkspacePanel 恢复工作区面板', () => {
  beforeEach(() => {
    mockApps.current = APPS
    mockAppsError.current = false
    restoreMutate.mockReset()
    mockSnapshotsError.current = false
    setupSnapshots()
    useNodeAppsMock.mockClear()
  })

  it('按应用 tab 展开：默认应用列快照，切换 tab 显示另一应用的快照分支，attachments 提示恒在', async () => {
    const user = userEvent.setup()
    renderPanel()

    expect(useNodeAppsMock).toHaveBeenCalledWith('node-prod-01')
    expect(screen.getByText('agentNodes.restore.title')).toBeInTheDocument()
    // 两个应用 tab；默认激活 app-01(应用 A)
    expect(screen.getByRole('tab', { name: '应用 A' })).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'app-02' })).toBeInTheDocument()
    // 默认 tab 只有 app-01 的 preview + published 两个恢复区
    expect(screen.getAllByText('agentNodes.backup.rolePreview')).toHaveLength(1)
    expect(screen.getAllByText('agentNodes.backup.rolePublished')).toHaveLength(1)
    // app-01/preview 有一份快照：渲染单选项（时间 + 大小）
    expect(screen.getByRole('radio', { name: /2026-11-15T08:30:00Z/ })).toBeInTheDocument()
    expect(screen.getByText('1.00 KB')).toBeInTheDocument()
    // app-01/published 空快照；未启用备份(app-02)不在当前 tab
    expect(screen.getAllByText('agentNodes.backup.snapshotsEmpty')).toHaveLength(1)
    expect(screen.queryByText('agentNodes.backup.notEnabled')).not.toBeInTheDocument()
    expect(screen.getByText('agentNodes.migrate.attachmentsNote')).toBeInTheDocument()

    await user.click(screen.getByRole('tab', { name: 'app-02' }))
    // 切到 app-02：未启用备份( preview) + 空快照(published)
    expect(screen.getByText('agentNodes.backup.notEnabled')).toBeInTheDocument()
    expect(screen.getAllByText('agentNodes.backup.snapshotsEmpty')).toHaveLength(1)
    expect(screen.getAllByText('agentNodes.backup.rolePreview')).toHaveLength(1)
    expect(screen.getAllByText('agentNodes.backup.rolePublished')).toHaveLength(1)
    // 无可恢复快照时不渲染恢复按钮
    expect(
      screen.queryByRole('button', { name: 'agentNodes.migrate.restoreAction' }),
    ).not.toBeInTheDocument()
  })

  it('单选快照 → 二次确认 → 恢复成功后提示重开会话', async () => {
    const user = userEvent.setup()
    restoreMutate.mockImplementation(
      (
        _args: unknown,
        options?: { onSuccess?: (data: RestoreWorkspaceBackupResponse) => void },
      ) => {
        options?.onSuccess?.({ restored: true, repaired_files: ['claude/a.jsonl'] })
      },
    )
    renderPanel()

    const radio = screen.getByRole('radio', { name: /2026-11-15T08:30:00Z/ })
    const section = radio.closest('section')!
    const restoreButton = within(section).getByRole('button', {
      name: 'agentNodes.migrate.restoreAction',
    })
    // 未选快照前不可恢复
    expect(restoreButton).toBeDisabled()

    await user.click(radio)
    expect(restoreButton).toBeEnabled()
    await user.click(restoreButton)

    // 二次确认（覆盖 Workspace 与会话历史、不可逆），确认前不发起恢复
    const dialog = screen.getByRole('alertdialog')
    expect(within(dialog).getByText('agentNodes.backup.restoreConfirm.title')).toBeInTheDocument()
    expect(
      within(dialog).getByText('agentNodes.backup.restoreConfirm.description'),
    ).toBeInTheDocument()
    expect(restoreMutate).not.toHaveBeenCalled()

    await user.click(
      within(dialog).getByRole('button', { name: 'agentNodes.backup.restoreConfirm.confirm' }),
    )
    expect(restoreMutate).toHaveBeenCalledWith(
      {
        nodeId: 'node-prod-01',
        appId: 'app-01',
        role: 'preview',
        snapshotKey: SNAPSHOT_KEY_01_PREVIEW,
      },
      expect.objectContaining({ onSuccess: expect.any(Function), onError: expect.any(Function) }),
    )

    await waitFor(() => {
      expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
    })
    expect(within(section).getByText('agentNodes.backup.restoreSuccess')).toBeInTheDocument()
    // FR-5 截断修复文件数提示
    expect(within(section).getByText('agentNodes.backup.repairedFiles')).toBeInTheDocument()
  })

  it('恢复失败（container_running）：确认框内联结构化错误并保留确认框', async () => {
    const user = userEvent.setup()
    restoreMutate.mockImplementation(
      (_args: unknown, options?: { onError?: (error: unknown) => void }) => {
        options?.onError?.({
          json: async () => ({ code: 'container_running', message: 'running' }),
        })
      },
    )
    renderPanel()

    const radio = screen.getByRole('radio', { name: /2026-11-15T08:30:00Z/ })
    const section = radio.closest('section')!
    await user.click(radio)
    await user.click(
      within(section).getByRole('button', { name: 'agentNodes.migrate.restoreAction' }),
    )
    await user.click(
      within(screen.getByRole('alertdialog')).getByRole('button', {
        name: 'agentNodes.backup.restoreConfirm.confirm',
      }),
    )

    await waitFor(() => {
      expect(screen.getByRole('alert')).toHaveTextContent('agentNodes.backup.errorContainerRunning')
    })
    // 失败保留确认框，可重试
    expect(screen.getByRole('alertdialog')).toBeInTheDocument()
  })

  it('快照请求失败时不渲染恢复按钮，其余步骤不受影响', () => {
    // 所有分区无数据（query error/未返回 data 时 fallback 与空态不渲染操作）
    mockSnapshots.current = {}
    renderPanel()

    expect(
      screen.queryByRole('button', { name: 'agentNodes.migrate.restoreAction' }),
    ).not.toBeInTheDocument()
  })

  it('快照列表加载失败（isError）：逐区渲染错误提示，不渲染恢复按钮', () => {
    mockSnapshots.current = {}
    mockSnapshotsError.current = true
    renderPanel()

    // 默认激活 tab 只渲染 app-01 的 preview + published 两个恢复区
    expect(screen.getAllByText('agentNodes.backup.snapshotsError')).toHaveLength(2)
    expect(
      screen.queryByRole('button', { name: 'agentNodes.migrate.restoreAction' }),
    ).not.toBeInTheDocument()
  })

  it('名下应用加载失败：呈现错误提示且不渲染恢复区', () => {
    mockApps.current = null
    mockAppsError.current = true
    renderPanel()

    expect(screen.getByText('agentNodes.migrate.appsError')).toBeInTheDocument()
  })

  it('名下无应用：呈现空态且不渲染恢复区', () => {
    mockApps.current = []
    renderPanel()

    expect(screen.getByText('agentNodes.migrate.appsEmpty')).toBeInTheDocument()
  })
})
