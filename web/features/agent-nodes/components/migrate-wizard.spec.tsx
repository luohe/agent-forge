import type { LogicalNodeView, NodeAppItem, PhysicalNodeView } from '../models'
import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { render } from '@/test/console/render'
import { MigrateWizard } from './migrate-wizard'

const { mockApps, mockPool, offlineMutate, bindMutate, useNodeAppsMock } = vi.hoisted(() => {
  const mockAppsState = { current: null as NodeAppItem[] | null }
  return {
    mockApps: mockAppsState,
    mockPool: { current: [] as PhysicalNodeView[] },
    offlineMutate: vi.fn(),
    bindMutate: vi.fn(),
    useNodeAppsMock: vi.fn((_nodeId: string | undefined) => ({
      data: mockAppsState.current ? { apps: mockAppsState.current } : undefined,
      isPending: false,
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
  useOfflineAgentNode: () => ({ mutate: offlineMutate, isPending: false }),
  useBindAgentNode: () => ({ mutate: bindMutate, isPending: false }),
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

const renderWizard = () => {
  const onClose = vi.fn()
  render(<MigrateWizard open node={createNode()} onClose={onClose} />)
  return { onClose }
}

const getStepItem = (label: string) => screen.getByText(label).closest('li')

/** 第 1 步 → 第 2 步：显式确认「备份未实现，继续」。 */
const advanceToStep2 = async (user: ReturnType<typeof userEvent.setup>) => {
  await user.click(screen.getByRole('button', { name: 'agentNodes.migrate.backupAcknowledge' }))
}

/** 第 2 步 → 第 3 步：下线成功。 */
const advanceToStep3 = async (user: ReturnType<typeof userEvent.setup>) => {
  await advanceToStep2(user)
  await user.click(screen.getByRole('button', { name: 'agentNodes.migrate.offlineAction' }))
}

/** 第 1~3 步 → 第 4 步：下线 + 绑定都成功。 */
const advanceToStep4 = async (user: ReturnType<typeof userEvent.setup>) => {
  await advanceToStep3(user)
  await user.click(screen.getByRole('radio', { name: /p-10-0-0-15/ }))
  await user.click(screen.getByRole('button', { name: 'agentNodes.migrate.bindAction' }))
}

describe('MigrateWizard 步骤指示器与第 1 步（备份占位）', () => {
  beforeEach(() => {
    mockApps.current = APPS
    mockPool.current = [createPhysicalNode()]
    offlineMutate.mockReset()
    bindMutate.mockReset()
    useNodeAppsMock.mockClear()
  })

  it('渲染四步指示器，当前停留在第 1 步；步骤以序号/文字区分而非颜色', () => {
    renderWizard()

    expect(getStepItem('agentNodes.migrate.stepBackup')).toHaveAttribute('aria-current', 'step')
    expect(getStepItem('agentNodes.migrate.stepOffline')).not.toHaveAttribute('aria-current')
    expect(getStepItem('agentNodes.migrate.stepOnline')).not.toHaveAttribute('aria-current')
    expect(getStepItem('agentNodes.migrate.stepRestore')).not.toHaveAttribute('aria-current')
    // 非颜色区分：四个步骤序号文本
    expect(screen.getByText('1')).toBeInTheDocument()
    expect(screen.getByText('2')).toBeInTheDocument()
    expect(screen.getByText('3')).toBeInTheDocument()
    expect(screen.getByText('4')).toBeInTheDocument()
  })

  it('拉取名下应用并展示（name + app_id），备份动作禁用且带占位说明', () => {
    renderWizard()

    expect(useNodeAppsMock).toHaveBeenCalledWith('node-prod-01')
    expect(screen.getByText('应用 A')).toBeInTheDocument()
    expect(screen.getByText('app-01')).toBeInTheDocument()
    // name 为 null 时回退展示 app_id
    expect(screen.getByText('app-02')).toBeInTheDocument()
    expect(screen.getByText('agentNodes.migrate.backupPending')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'agentNodes.migrate.backupAction' })).toBeDisabled()
    expect(screen.getByText('agentNodes.migrate.attachmentsNote')).toBeInTheDocument()
  })

  it('名下无应用时展示空态', () => {
    mockApps.current = []
    renderWizard()

    expect(screen.getByText('agentNodes.migrate.appsEmpty')).toBeInTheDocument()
  })

  it('显式确认「备份未实现，继续」后进入第 2 步，第 1 步转为已完成', async () => {
    const user = userEvent.setup()
    renderWizard()

    await advanceToStep2(user)

    expect(getStepItem('agentNodes.migrate.stepOffline')).toHaveAttribute('aria-current', 'step')
    expect(getStepItem('agentNodes.migrate.stepBackup')).not.toHaveAttribute('aria-current')
    expect(screen.getByRole('button', { name: 'agentNodes.migrate.offlineAction' })).toBeInTheDocument()
  })
})

describe('MigrateWizard 第 2 步（下线）', () => {
  beforeEach(() => {
    mockApps.current = APPS
    mockPool.current = [createPhysicalNode()]
    offlineMutate.mockReset()
    bindMutate.mockReset()
  })

  it('下线成功后推进到第 3 步', async () => {
    const user = userEvent.setup()
    offlineMutate.mockImplementation((_nodeId: string, options?: { onSuccess?: () => void }) => {
      options?.onSuccess?.()
    })
    renderWizard()

    await advanceToStep3(user)

    expect(offlineMutate).toHaveBeenCalledWith(
      'node-prod-01',
      expect.objectContaining({ onSuccess: expect.any(Function), onError: expect.any(Function) }),
    )
    expect(getStepItem('agentNodes.migrate.stepOnline')).toHaveAttribute('aria-current', 'step')
    expect(screen.getByRole('button', { name: 'agentNodes.migrate.bindAction' })).toBeInTheDocument()
  })

  it('下线失败停在第 2 步：内联错误 + 可重试', async () => {
    const user = userEvent.setup()
    offlineMutate.mockImplementation((_nodeId: string, options?: { onError?: (error: unknown) => void }) => {
      options?.onError?.(new Error('boom'))
    })
    renderWizard()

    await advanceToStep2(user)
    await user.click(screen.getByRole('button', { name: 'agentNodes.migrate.offlineAction' }))

    await waitFor(() => {
      expect(screen.getByRole('alert')).toHaveTextContent('agentNodes.runtime.failedOffline')
    })
    expect(getStepItem('agentNodes.migrate.stepOffline')).toHaveAttribute('aria-current', 'step')

    // 可重试：改为成功后再次点击推进
    offlineMutate.mockImplementation((_nodeId: string, options?: { onSuccess?: () => void }) => {
      options?.onSuccess?.()
    })
    await user.click(screen.getByRole('button', { name: 'agentNodes.migrate.offlineAction' }))

    expect(offlineMutate).toHaveBeenCalledTimes(2)
    expect(getStepItem('agentNodes.migrate.stepOnline')).toHaveAttribute('aria-current', 'step')
  })
})

describe('MigrateWizard 第 3 步（绑定新节点上线）', () => {
  beforeEach(() => {
    mockApps.current = APPS
    mockPool.current = [createPhysicalNode()]
    offlineMutate.mockReset()
    offlineMutate.mockImplementation((_nodeId: string, options?: { onSuccess?: () => void }) => {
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
    bindMutate.mockImplementation((_args: unknown, options?: { onError?: (error: unknown) => void }) => {
      options?.onError?.({ json: async () => ({ code: 'binding_conflict', message: 'conflict' }) })
    })
    renderWizard()

    await advanceToStep3(user)
    await user.click(screen.getByRole('radio', { name: /p-10-0-0-15/ }))
    await user.click(screen.getByRole('button', { name: 'agentNodes.migrate.bindAction' }))

    await waitFor(() => {
      expect(screen.getByRole('alert')).toHaveTextContent('agentNodes.bind.errorConflict')
    })
    expect(getStepItem('agentNodes.migrate.stepOnline')).toHaveAttribute('aria-current', 'step')
    // 选择保留，可重试
    expect(screen.getByRole('radio', { name: /p-10-0-0-15/ })).toBeChecked()
  })
})

describe('MigrateWizard 第 4 步（恢复占位）', () => {
  beforeEach(() => {
    mockApps.current = APPS
    mockPool.current = [createPhysicalNode()]
    offlineMutate.mockReset()
    offlineMutate.mockImplementation((_nodeId: string, options?: { onSuccess?: () => void }) => {
      options?.onSuccess?.()
    })
    bindMutate.mockReset()
    bindMutate.mockImplementation((_args: unknown, options?: { onSuccess?: () => void }) => {
      options?.onSuccess?.()
    })
    useNodeAppsMock.mockClear()
  })

  it('展示名下应用、恢复占位说明与禁用动作，attachments 提示恒在', async () => {
    const user = userEvent.setup()
    const { onClose } = renderWizard()

    await advanceToStep4(user)

    expect(useNodeAppsMock).toHaveBeenCalledWith('node-prod-01')
    expect(screen.getByText('应用 A')).toBeInTheDocument()
    expect(screen.getByText('app-02')).toBeInTheDocument()
    expect(screen.getByText('agentNodes.migrate.restorePending')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'agentNodes.migrate.restoreAction' })).toBeDisabled()
    expect(screen.getByText('agentNodes.migrate.attachmentsNote')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'agentNodes.migrate.finish' }))
    expect(onClose).toHaveBeenCalledTimes(1)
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
