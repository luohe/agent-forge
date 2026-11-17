import type { LogicalNodeView, NodeAppItem, PhysicalNodeView } from '../models'
import type {
  BackupSnapshotListResponse,
  NodeBackupResultItem,
  RestoreWorkspaceBackupResponse,
} from '@/service/agent-workspace-backup'
import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { render } from '@/test/console/render'
import { MigrateWizard } from './migrate-wizard'

const {
  mockApps,
  mockAppsError,
  mockPool,
  mockSnapshots,
  mockSnapshotsError,
  unbindMutate,
  bindMutate,
  backupNodeMutate,
  backupNodePending,
  restoreMutate,
  useNodeAppsMock,
} = vi.hoisted(() => {
  const mockAppsState = { current: null as NodeAppItem[] | null }
  return {
    mockApps: mockAppsState,
    mockAppsError: { current: false },
    mockPool: { current: [] as PhysicalNodeView[] },
    // key = `${appId}:${role}`
    mockSnapshots: { current: {} as Record<string, BackupSnapshotListResponse | undefined> },
    mockSnapshotsError: { current: false },
    unbindMutate: vi.fn(),
    bindMutate: vi.fn(),
    backupNodeMutate: vi.fn(),
    backupNodePending: { current: false },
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

vi.mock('../hooks/use-physical-node-pool', () => ({
  usePhysicalNodePool: () => ({ data: { physical_nodes: mockPool.current }, isPending: false }),
}))

vi.mock('../hooks/use-node-mutations', () => ({
  useUnbindAgentNode: () => ({ mutate: unbindMutate, isPending: false }),
  useBindAgentNode: () => ({ mutate: bindMutate, isPending: false }),
}))

// 备份/恢复 hooks 走桩；错误解析保留真实实现（parseWorkspaceBackupError 文本断言依赖真实 code 映射链）。
vi.mock('@/service/agent-workspace-backup', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/service/agent-workspace-backup')>()
  return {
    ...actual,
    useBackupNode: () => ({ mutate: backupNodeMutate, isPending: backupNodePending.current }),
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
  app_count: 1,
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

const APPS: NodeAppItem[] = [
  { app_id: 'app-01', name: '应用 A' },
  { app_id: 'app-02', name: null },
]

const ALL_OK_RESULTS: NodeBackupResultItem[] = APPS.flatMap((app) =>
  (['preview', 'published'] as const).map((runtime_role) => ({
    app_id: app.app_id,
    runtime_role,
    snapshot_key: `agent-workspace-backup/node-prod-01/${app.app_id}/${runtime_role}/20261115-083000.tar.zst`,
    size_bytes: 1024,
    time: '2026-11-15T08:30:00Z',
  })),
)

const SNAPSHOT_KEY_01_PREVIEW =
  'agent-workspace-backup/node-prod-01/app-01/preview/20261115-083000.tar.zst'

/** 第 4 步快照列表桩：app-01/preview 有一份快照，app-02/preview 未启用，其余为空。 */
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

const backupSucceeds = () => {
  backupNodeMutate.mockImplementation(
    (
      _nodeId: string,
      options?: { onSuccess?: (data: { results: NodeBackupResultItem[] }) => void },
    ) => {
      options?.onSuccess?.({ results: ALL_OK_RESULTS })
    },
  )
}

const renderWizard = () => {
  const onClose = vi.fn()
  render(<MigrateWizard open node={createNode()} onClose={onClose} />)
  return { onClose }
}

const getStepItem = (label: string) => screen.getByText(label).closest('li')

/** 第 1 步 → 第 2 步：备份全部成功后点「继续」（backupNodeMutate 需先配成功）。 */
const advanceToStep2 = async (user: ReturnType<typeof userEvent.setup>) => {
  await user.click(screen.getByRole('button', { name: 'agentNodes.migrate.backupAction' }))
  await user.click(screen.getByRole('button', { name: 'agentNodes.migrate.backupContinue' }))
}

/** 第 2 步 → 第 3 步：解绑成功。 */
const advanceToStep3 = async (user: ReturnType<typeof userEvent.setup>) => {
  await advanceToStep2(user)
  await user.click(screen.getByRole('button', { name: 'agentNodes.migrate.unbindAction' }))
}

/** 第 1~3 步 → 第 4 步：备份 + 解绑 + 绑定都成功。 */
const advanceToStep4 = async (user: ReturnType<typeof userEvent.setup>) => {
  await advanceToStep3(user)
  await user.click(screen.getByRole('radio', { name: /p-10-0-0-15/ }))
  await user.click(screen.getByRole('button', { name: 'agentNodes.migrate.bindAction' }))
}

describe('MigrateWizard 步骤指示器与第 1 步（备份）', () => {
  beforeEach(() => {
    mockApps.current = APPS
    mockAppsError.current = false
    mockPool.current = [createPhysicalNode()]
    unbindMutate.mockReset()
    bindMutate.mockReset()
    backupNodeMutate.mockReset()
    backupNodePending.current = false
    useNodeAppsMock.mockClear()
  })

  it('渲染四步指示器，当前停留在第 1 步；步骤以序号/文字区分而非颜色', () => {
    renderWizard()

    expect(getStepItem('agentNodes.migrate.stepBackup')).toHaveAttribute('aria-current', 'step')
    expect(getStepItem('agentNodes.migrate.stepUnbind')).not.toHaveAttribute('aria-current')
    expect(getStepItem('agentNodes.migrate.stepBind')).not.toHaveAttribute('aria-current')
    expect(getStepItem('agentNodes.migrate.stepRestore')).not.toHaveAttribute('aria-current')
    // 非颜色区分：四个步骤序号文本
    expect(screen.getByText('1')).toBeInTheDocument()
    expect(screen.getByText('2')).toBeInTheDocument()
    expect(screen.getByText('3')).toBeInTheDocument()
    expect(screen.getByText('4')).toBeInTheDocument()
  })

  it('拉取名下应用并展示；备份前「继续」禁用，attachments 提示恒在', () => {
    renderWizard()

    expect(useNodeAppsMock).toHaveBeenCalledWith('node-prod-01')
    expect(screen.getByText('应用 A')).toBeInTheDocument()
    expect(screen.getByText('app-01')).toBeInTheDocument()
    // name 为 null 时回退展示 app_id
    expect(screen.getByText('app-02')).toBeInTheDocument()
    expect(screen.getByText('agentNodes.migrate.backupHint')).toBeInTheDocument()
    expect(screen.getByText('agentNodes.migrate.attachmentsNote')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'agentNodes.migrate.backupContinue' })).toBeDisabled()
  })

  it('备份全部成功后展示逐 app×role 汇总，「继续」进入第 2 步', async () => {
    const user = userEvent.setup()
    backupSucceeds()
    renderWizard()

    await user.click(screen.getByRole('button', { name: 'agentNodes.migrate.backupAction' }))
    expect(backupNodeMutate).toHaveBeenCalledWith(
      'node-prod-01',
      expect.objectContaining({ onSuccess: expect.any(Function), onError: expect.any(Function) }),
    )
    // 2 apps × 2 roles = 4 行成功汇总
    expect(screen.getAllByText('agentNodes.backup.resultSuccess')).toHaveLength(4)

    const continueButton = screen.getByRole('button', { name: 'agentNodes.migrate.backupContinue' })
    expect(continueButton).toBeEnabled()
    await user.click(continueButton)
    expect(getStepItem('agentNodes.migrate.stepUnbind')).toHaveAttribute('aria-current', 'step')
    expect(
      screen.getByRole('button', { name: 'agentNodes.migrate.unbindAction' }),
    ).toBeInTheDocument()
  })

  it('任一 app×role 备份失败（含在途）停在第 1 步，可重试至全部成功', async () => {
    const user = userEvent.setup()
    backupNodeMutate.mockImplementation(
      (
        _nodeId: string,
        options?: { onSuccess?: (data: { results: NodeBackupResultItem[] }) => void },
      ) => {
        options?.onSuccess?.({
          results: [
            {
              app_id: 'app-01',
              runtime_role: 'preview',
              snapshot_key: `agent-workspace-backup/node-prod-01/app-01/preview/20261115-083000.tar.zst`,
              size_bytes: 1024,
              time: '2026-11-15T08:30:00Z',
            },
            {
              app_id: 'app-01',
              runtime_role: 'published',
              error_code: 'backup_in_progress',
              error_message: 'in flight',
            },
            {
              app_id: 'app-02',
              runtime_role: 'preview',
              error_code: 'backup_io_error',
              error_message: 'io',
            },
            {
              app_id: 'app-02',
              runtime_role: 'published',
              snapshot_key: `agent-workspace-backup/node-prod-01/app-02/published/20261115-083000.tar.zst`,
              size_bytes: 2048,
              time: '2026-11-15T08:30:00Z',
            },
          ],
        })
      },
    )
    renderWizard()

    await user.click(screen.getByRole('button', { name: 'agentNodes.migrate.backupAction' }))

    expect(screen.getByText('agentNodes.backup.resultInProgress')).toBeInTheDocument()
    expect(screen.getByText('agentNodes.backup.resultFailed')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'agentNodes.migrate.backupContinue' })).toBeDisabled()
    expect(getStepItem('agentNodes.migrate.stepBackup')).toHaveAttribute('aria-current', 'step')

    // 重试：第二次全部成功后可继续
    backupSucceeds()
    await user.click(screen.getByRole('button', { name: 'agentNodes.migrate.backupAction' }))
    expect(backupNodeMutate).toHaveBeenCalledTimes(2)
    expect(screen.getByRole('button', { name: 'agentNodes.migrate.backupContinue' })).toBeEnabled()
  })

  it('备份编排请求整体失败：内联错误且不推进，可重试', async () => {
    const user = userEvent.setup()
    backupNodeMutate.mockImplementation(
      (_nodeId: string, options?: { onError?: (error: unknown) => void }) => {
        options?.onError?.(new Error('boom'))
      },
    )
    renderWizard()

    await user.click(screen.getByRole('button', { name: 'agentNodes.migrate.backupAction' }))

    await waitFor(() => {
      expect(screen.getByRole('alert')).toHaveTextContent('agentNodes.backup.failed')
    })
    expect(getStepItem('agentNodes.migrate.stepBackup')).toHaveAttribute('aria-current', 'step')

    backupSucceeds()
    await user.click(screen.getByRole('button', { name: 'agentNodes.migrate.backupAction' }))
    expect(backupNodeMutate).toHaveBeenCalledTimes(2)
    expect(screen.getByRole('button', { name: 'agentNodes.migrate.backupContinue' })).toBeEnabled()
  })

  it('名下无应用：备份动作禁用，可直接继续进入第 2 步', async () => {
    const user = userEvent.setup()
    mockApps.current = []
    renderWizard()

    expect(screen.getByText('agentNodes.migrate.appsEmpty')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'agentNodes.migrate.backupAction' })).toBeDisabled()
    await user.click(screen.getByRole('button', { name: 'agentNodes.migrate.backupContinue' }))
    expect(getStepItem('agentNodes.migrate.stepUnbind')).toHaveAttribute('aria-current', 'step')
  })

  it('名下应用加载失败：呈现错误提示，备份与继续均禁用，不误判为「无应用」', () => {
    mockAppsError.current = true
    mockApps.current = []
    renderWizard()

    expect(screen.getByText('agentNodes.migrate.appsError')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'agentNodes.migrate.backupAction' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'agentNodes.migrate.backupContinue' })).toBeDisabled()
  })

  it('备份在途（isPending）时「继续」禁用，即使名下无应用可直接推进', () => {
    mockApps.current = []
    backupNodePending.current = true
    renderWizard()

    // 无应用时 canAdvanceFromBackup 为真；isPending 期间仍须锁住「继续」，防中途跳步。
    expect(screen.getByRole('button', { name: 'agentNodes.migrate.backupContinue' })).toBeDisabled()
  })

  it('逐项备份失败渲染结构化错误（backup_not_enabled）与原文回退（error_message）', async () => {
    const user = userEvent.setup()
    backupNodeMutate.mockImplementation(
      (
        _nodeId: string,
        options?: { onSuccess?: (data: { results: NodeBackupResultItem[] }) => void },
      ) => {
        options?.onSuccess?.({
          results: [
            {
              app_id: 'app-01',
              runtime_role: 'preview',
              error_code: 'backup_not_enabled',
              error_message: 'raw not enabled',
            },
            {
              app_id: 'app-01',
              runtime_role: 'published',
              error_code: 'node_backup_failed',
              error_message: 'node unreachable: timeout',
            },
          ],
        })
      },
    )
    renderWizard()

    await user.click(screen.getByRole('button', { name: 'agentNodes.migrate.backupAction' }))

    // 已知码映射到结构化文案，原文 error_message 不再冗余展示
    expect(screen.getByText('agentNodes.backup.errorNotEnabled')).toBeInTheDocument()
    expect(screen.queryByText('raw not enabled')).not.toBeInTheDocument()
    // 未知码回退 error_message 原文
    expect(screen.getByText('node unreachable: timeout')).toBeInTheDocument()
  })
})

describe('MigrateWizard 第 2 步（解绑）', () => {
  beforeEach(() => {
    mockApps.current = APPS
    mockAppsError.current = false
    mockPool.current = [createPhysicalNode()]
    backupNodeMutate.mockReset()
    backupSucceeds()
    unbindMutate.mockReset()
    bindMutate.mockReset()
  })

  it('解绑成功后推进到第 3 步', async () => {
    const user = userEvent.setup()
    unbindMutate.mockImplementation((_nodeId: string, options?: { onSuccess?: () => void }) => {
      options?.onSuccess?.()
    })
    renderWizard()

    await advanceToStep3(user)

    expect(unbindMutate).toHaveBeenCalledWith(
      'node-prod-01',
      expect.objectContaining({ onSuccess: expect.any(Function), onError: expect.any(Function) }),
    )
    expect(getStepItem('agentNodes.migrate.stepBind')).toHaveAttribute('aria-current', 'step')
    expect(
      screen.getByRole('button', { name: 'agentNodes.migrate.bindAction' }),
    ).toBeInTheDocument()
  })

  it('解绑失败停在第 2 步：内联错误 + 可重试', async () => {
    const user = userEvent.setup()
    unbindMutate.mockImplementation(
      (_nodeId: string, options?: { onError?: (error: unknown) => void }) => {
        options?.onError?.(new Error('boom'))
      },
    )
    renderWizard()

    await advanceToStep2(user)
    await user.click(screen.getByRole('button', { name: 'agentNodes.migrate.unbindAction' }))

    await waitFor(() => {
      expect(screen.getByRole('alert')).toHaveTextContent('agentNodes.unbind.failed')
    })
    expect(getStepItem('agentNodes.migrate.stepUnbind')).toHaveAttribute('aria-current', 'step')

    // 可重试：改为成功后再次点击推进
    unbindMutate.mockImplementation((_nodeId: string, options?: { onSuccess?: () => void }) => {
      options?.onSuccess?.()
    })
    await user.click(screen.getByRole('button', { name: 'agentNodes.migrate.unbindAction' }))

    expect(unbindMutate).toHaveBeenCalledTimes(2)
    expect(getStepItem('agentNodes.migrate.stepBind')).toHaveAttribute('aria-current', 'step')
  })
})

describe('MigrateWizard 第 3 步（绑定新节点）', () => {
  beforeEach(() => {
    mockApps.current = APPS
    mockAppsError.current = false
    mockPool.current = [createPhysicalNode()]
    backupNodeMutate.mockReset()
    backupSucceeds()
    unbindMutate.mockReset()
    unbindMutate.mockImplementation((_nodeId: string, options?: { onSuccess?: () => void }) => {
      options?.onSuccess?.()
    })
    bindMutate.mockReset()
  })

  it('选中真实节点后提交绑定，成功推进到第 4 步', async () => {
    const user = userEvent.setup()
    bindMutate.mockImplementation((_args: unknown, options?: { onSuccess?: () => void }) => {
      options?.onSuccess?.()
    })
    renderWizard()

    await advanceToStep3(user)
    // 未选择前确认按钮置灰
    expect(screen.getByRole('button', { name: 'agentNodes.migrate.bindAction' })).toBeDisabled()

    await user.click(screen.getByRole('radio', { name: /p-10-0-0-15/ }))
    await user.click(screen.getByRole('button', { name: 'agentNodes.migrate.bindAction' }))

    expect(bindMutate).toHaveBeenCalledWith(
      {
        nodeId: 'node-prod-01',
        payload: { physical_node_id: 'p-10-0-0-15', internal_url: 'http://10.0.0.15:8100' },
      },
      expect.objectContaining({ onSuccess: expect.any(Function), onError: expect.any(Function) }),
    )
    expect(getStepItem('agentNodes.migrate.stepRestore')).toHaveAttribute('aria-current', 'step')
  })

  it('绑定失败（binding_conflict）停在第 3 步并内联提示，可重试', async () => {
    const user = userEvent.setup()
    bindMutate.mockImplementation(
      (_args: unknown, options?: { onError?: (error: unknown) => void }) => {
        options?.onError?.({
          json: async () => ({ code: 'binding_conflict', message: 'conflict' }),
        })
      },
    )
    renderWizard()

    await advanceToStep3(user)
    await user.click(screen.getByRole('radio', { name: /p-10-0-0-15/ }))
    await user.click(screen.getByRole('button', { name: 'agentNodes.migrate.bindAction' }))

    await waitFor(() => {
      expect(screen.getByRole('alert')).toHaveTextContent('agentNodes.bind.errorConflict')
    })
    expect(getStepItem('agentNodes.migrate.stepBind')).toHaveAttribute('aria-current', 'step')
    // 选择保留，可重试
    expect(screen.getByRole('radio', { name: /p-10-0-0-15/ })).toBeChecked()
  })
})

describe('MigrateWizard 第 4 步（快照恢复）', () => {
  beforeEach(() => {
    mockApps.current = APPS
    mockAppsError.current = false
    mockPool.current = [createPhysicalNode()]
    backupNodeMutate.mockReset()
    backupSucceeds()
    unbindMutate.mockReset()
    unbindMutate.mockImplementation((_nodeId: string, options?: { onSuccess?: () => void }) => {
      options?.onSuccess?.()
    })
    bindMutate.mockReset()
    bindMutate.mockImplementation((_args: unknown, options?: { onSuccess?: () => void }) => {
      options?.onSuccess?.()
    })
    restoreMutate.mockReset()
    mockSnapshotsError.current = false
    setupSnapshots()
    useNodeAppsMock.mockClear()
  })

  it('逐个 app×role 列快照：可选列表、空快照与「未启用备份」分支并存，attachments 提示恒在', async () => {
    const user = userEvent.setup()
    renderWizard()

    await advanceToStep4(user)

    expect(useNodeAppsMock).toHaveBeenCalledWith('node-prod-01')
    expect(screen.getByText('agentNodes.migrate.restoreHint')).toBeInTheDocument()
    // 2 apps × 2 roles = 4 个恢复区；两 role 标签各出现 2 次
    expect(screen.getAllByText('agentNodes.backup.rolePreview')).toHaveLength(2)
    expect(screen.getAllByText('agentNodes.backup.rolePublished')).toHaveLength(2)
    // app-01/preview 有一份快照：渲染单选项（时间 + 大小）
    expect(screen.getByRole('radio', { name: /2026-11-15T08:30:00Z/ })).toBeInTheDocument()
    expect(screen.getByText('1.00 KB')).toBeInTheDocument()
    // 空快照两区 + 未启用备份一区（enabled=false 呈现文案而非错误）
    expect(screen.getAllByText('agentNodes.backup.snapshotsEmpty')).toHaveLength(2)
    expect(screen.getByText('agentNodes.backup.notEnabled')).toBeInTheDocument()
    expect(screen.getByText('agentNodes.migrate.attachmentsNote')).toBeInTheDocument()
    // 无可恢复快照的三个区不渲染恢复按钮
    expect(
      screen.getAllByRole('button', { name: 'agentNodes.migrate.restoreAction' }),
    ).toHaveLength(1)
  })

  it('单选快照 → 二次确认 → 恢复成功后提示重开会话，「完成」关闭向导', async () => {
    const user = userEvent.setup()
    restoreMutate.mockImplementation(
      (
        _args: unknown,
        options?: { onSuccess?: (data: RestoreWorkspaceBackupResponse) => void },
      ) => {
        options?.onSuccess?.({ restored: true, repaired_files: ['claude/a.jsonl'] })
      },
    )
    const { onClose } = renderWizard()

    await advanceToStep4(user)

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

    await user.click(screen.getByRole('button', { name: 'agentNodes.migrate.finish' }))
    expect(onClose).toHaveBeenCalledTimes(1)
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
    renderWizard()

    await advanceToStep4(user)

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

  it('快照请求失败时不渲染恢复按钮，其余步骤不受影响', async () => {
    const user = userEvent.setup()
    // 所有分区无数据（query error/未返回 data 时 fallback 与空态不渲染操作）
    mockSnapshots.current = {}
    renderWizard()

    await advanceToStep4(user)

    expect(
      screen.queryByRole('button', { name: 'agentNodes.migrate.restoreAction' }),
    ).not.toBeInTheDocument()
  })

  it('快照列表加载失败（isError）：逐区渲染错误提示，不渲染恢复按钮', async () => {
    const user = userEvent.setup()
    mockSnapshots.current = {}
    mockSnapshotsError.current = true
    renderWizard()

    await advanceToStep4(user)

    // 2 apps × 2 roles = 4 个恢复区，各自呈现错误文案
    expect(screen.getAllByText('agentNodes.backup.snapshotsError')).toHaveLength(4)
    expect(
      screen.queryByRole('button', { name: 'agentNodes.migrate.restoreAction' }),
    ).not.toBeInTheDocument()
  })
})

describe('MigrateWizard 取消', () => {
  it('第 1 步点击取消关闭向导', async () => {
    const user = userEvent.setup()
    mockApps.current = APPS
    const { onClose } = renderWizard()

    await user.click(screen.getByRole('button', { name: 'common.operation.cancel' }))
    expect(onClose).toHaveBeenCalledTimes(1)
  })
})
