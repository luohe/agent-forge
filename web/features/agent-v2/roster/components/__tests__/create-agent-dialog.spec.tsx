import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { CreateAgentDialog } from '../create-agent-dialog'

const mutationMock = vi.hoisted(() => ({
  isPending: false,
  mutate: vi.fn(),
}))

const agentNodesMock = vi.hoisted(() => ({
  useAgentNodeList: vi.fn(),
}))

const selectableNode = {
  node_id: 'node-a',
  display_name: 'Node A',
  online: true,
  heartbeat_alive: true,
  remaining_slots: 5,
  disk_free_gb: 80,
}

const toastMock = vi.hoisted(() => ({
  error: vi.fn(),
  success: vi.fn(),
}))

const routerPushMock = vi.hoisted(() => vi.fn())

const trackCreateAppMock = vi.hoisted(() => vi.fn())

vi.mock('@tanstack/react-query', () => ({
  useMutation: () => ({
    isPending: mutationMock.isPending,
    mutate: mutationMock.mutate,
  }),
}))

vi.mock('@/service/agent-nodes', () => ({
  isAgentNodeSelectable: (
    node: {
      online: boolean
      heartbeat_alive: boolean
      remaining_slots?: number | null
      disk_free_gb?: number | null
    },
    diskMinFreeGb: number,
  ) =>
    node.online &&
    node.heartbeat_alive &&
    (node.disk_free_gb ?? Number.POSITIVE_INFINITY) >= diskMinFreeGb &&
    node.remaining_slots !== 0,
  useAgentNodeList: (enabled: boolean) => agentNodesMock.useAgentNodeList(enabled),
}))

vi.mock('@langgenius/dify-ui/toast', () => ({
  toast: toastMock,
}))

vi.mock('@/next/navigation', () => ({
  useRouter: () => ({
    push: routerPushMock,
  }),
}))

vi.mock('@/utils/create-app-tracking', () => ({
  trackCreateApp: trackCreateAppMock,
}))

vi.mock('@/service/client', () => ({
  consoleQuery: {
    agent: {
      post: {
        mutationOptions: vi.fn(() => ({})),
      },
    },
  },
}))

describe('CreateAgentDialog', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mutationMock.isPending = false
    agentNodesMock.useAgentNodeList.mockReturnValue({
      data: { nodes: [selectableNode], disk_min_free_gb: 5 },
      isPending: false,
    })
  })

  it('submits agent app fields and default icon fields when creating an agent', async () => {
    const user = userEvent.setup()
    render(<CreateAgentDialog />)

    await user.click(screen.getByRole('button', { name: /agentV2\.roster\.createAgent/ }))

    const dialog = await screen.findByRole('dialog', { name: 'agentV2.roster.createDialog.title' })
    await user.type(
      within(dialog).getByRole('textbox', { name: 'agentV2.roster.createForm.nameLabel' }),
      ' Research Agent ',
    )
    await user.type(
      within(dialog).getByRole('textbox', { name: /agentV2\.roster\.createForm\.roleLabel/ }),
      ' Research Assistant ',
    )
    await user.type(
      within(dialog).getByPlaceholderText('agentV2.roster.createForm.descriptionPlaceholder'),
      ' Find and summarize market materials. ',
    )
    await user.click(within(dialog).getByRole('button', { name: 'common.operation.create' }))

    expect(mutationMock.mutate).toHaveBeenCalledWith(
      {
        body: {
          name: 'Research Agent',
          description: 'Find and summarize market materials.',
          role: 'Research Assistant',
          node_id: 'node-a',
          icon_type: 'emoji',
          icon: '🧸',
          icon_background: '#F5F3FF',
        },
      },
      expect.objectContaining({
        onSuccess: expect.any(Function),
      }),
    )
    const mutationOptions = mutationMock.mutate.mock.calls[0]?.[1]
    expect(mutationOptions).not.toHaveProperty('onError')
  })

  it('auto-selects the first selectable node instead of an unavailable one', async () => {
    agentNodesMock.useAgentNodeList.mockReturnValue({
      data: {
        nodes: [
          { ...selectableNode, node_id: 'node-off', online: false, heartbeat_alive: false },
          { ...selectableNode, node_id: 'node-b', display_name: 'Node B' },
          { ...selectableNode, node_id: 'node-c', display_name: 'Node C' },
        ],
        disk_min_free_gb: 5,
      },
      isPending: false,
    })
    const user = userEvent.setup()
    render(<CreateAgentDialog />)

    await user.click(screen.getByRole('button', { name: /agentV2\.roster\.createAgent/ }))

    const dialog = await screen.findByRole('dialog', { name: 'agentV2.roster.createDialog.title' })
    await user.type(
      within(dialog).getByRole('textbox', { name: 'agentV2.roster.createForm.nameLabel' }),
      'Research Agent',
    )
    await user.click(within(dialog).getByRole('button', { name: 'common.operation.create' }))

    expect(mutationMock.mutate).toHaveBeenCalledWith(
      expect.objectContaining({
        body: expect.objectContaining({ node_id: 'node-b' }),
      }),
      expect.anything(),
    )
  })

  it('disables creation while no selectable node exists', async () => {
    agentNodesMock.useAgentNodeList.mockReturnValue({
      data: {
        nodes: [{ ...selectableNode, online: false, heartbeat_alive: false }],
        disk_min_free_gb: 5,
      },
      isPending: false,
    })
    const user = userEvent.setup()
    render(<CreateAgentDialog />)

    await user.click(screen.getByRole('button', { name: /agentV2\.roster\.createAgent/ }))

    const dialog = await screen.findByRole('dialog', { name: 'agentV2.roster.createDialog.title' })
    // No selectable node: the selector shows the empty hint and creation stays blocked.
    expect(within(dialog).getByText('agentV2.roster.createForm.nodeEmpty')).toBeInTheDocument()
    const createButton = within(dialog).getByRole('button', { name: 'common.operation.create' })
    expect(createButton).toBeDisabled()
    expect(mutationMock.mutate).not.toHaveBeenCalled()
  })

  it('navigates to the new agent configure page after creating an agent', async () => {
    const user = userEvent.setup()
    render(<CreateAgentDialog />)

    await user.click(screen.getByRole('button', { name: /agentV2\.roster\.createAgent/ }))

    const dialog = await screen.findByRole('dialog', { name: 'agentV2.roster.createDialog.title' })
    await user.type(
      within(dialog).getByRole('textbox', { name: 'agentV2.roster.createForm.nameLabel' }),
      'Research Agent',
    )
    await user.click(within(dialog).getByRole('button', { name: 'common.operation.create' }))

    const mutationOptions = mutationMock.mutate.mock.calls[0]?.[1]
    await act(async () => {
      mutationOptions.onSuccess({ id: 'agent-1' })
    })

    expect(toastMock.success).toHaveBeenCalledWith('agentV2.roster.createSuccess')
    expect(trackCreateAppMock).toHaveBeenCalledWith({
      source: 'studio_blank',
      appMode: 'agent-v2',
    })
    expect(routerPushMock).toHaveBeenCalledWith('/agents/agent-1/configure')
  })

  it('shows a field error when creating with an empty name', async () => {
    const user = userEvent.setup()
    render(<CreateAgentDialog />)

    await user.click(screen.getByRole('button', { name: /agentV2\.roster\.createAgent/ }))

    const dialog = await screen.findByRole('dialog', { name: 'agentV2.roster.createDialog.title' })
    await user.type(
      within(dialog).getByRole('textbox', { name: /agentV2\.roster\.createForm\.roleLabel/ }),
      'Research Assistant',
    )
    await user.click(within(dialog).getByRole('button', { name: 'common.operation.create' }))

    expect(
      await within(dialog).findByText('agentV2.roster.createForm.nameRequired'),
    ).toBeInTheDocument()
    expect(toastMock.error).not.toHaveBeenCalled()
    expect(mutationMock.mutate).not.toHaveBeenCalled()
  })

  it('marks role and description as optional', async () => {
    const user = userEvent.setup()
    render(<CreateAgentDialog />)

    await user.click(screen.getByRole('button', { name: /agentV2\.roster\.createAgent/ }))

    const dialog = await screen.findByRole('dialog', { name: 'agentV2.roster.createDialog.title' })

    expect(
      within(dialog).getByRole('textbox', {
        name: /agentV2\.roster\.createForm\.roleLabel.*common\.label\.optional/,
      }),
    ).not.toBeRequired()
    expect(
      within(dialog).getByRole('textbox', {
        name: /agentV2\.roster\.createForm\.descriptionLabel.*common\.label\.optional/,
      }),
    ).not.toBeRequired()
  })

  it('submits an empty role when role is left blank', async () => {
    const user = userEvent.setup()
    render(<CreateAgentDialog />)

    await user.click(screen.getByRole('button', { name: /agentV2\.roster\.createAgent/ }))

    const dialog = await screen.findByRole('dialog', { name: 'agentV2.roster.createDialog.title' })
    await user.type(
      within(dialog).getByRole('textbox', { name: 'agentV2.roster.createForm.nameLabel' }),
      'Research Agent',
    )
    await user.click(within(dialog).getByRole('button', { name: 'common.operation.create' }))

    expect(mutationMock.mutate).toHaveBeenCalledWith(
      {
        body: {
          name: 'Research Agent',
          description: '',
          role: '',
          node_id: 'node-a',
          icon_type: 'emoji',
          icon: '🧸',
          icon_background: '#F5F3FF',
        },
      },
      expect.objectContaining({
        onSuccess: expect.any(Function),
      }),
    )
  })

  it('keeps the form open when the backdrop is clicked', async () => {
    const user = userEvent.setup()
    render(<CreateAgentDialog />)

    await user.click(screen.getByRole('button', { name: /agentV2\.roster\.createAgent/ }))

    const dialog = await screen.findByRole('dialog', { name: 'agentV2.roster.createDialog.title' })
    const backdrop = document.body.querySelector('.bg-background-overlay') as HTMLElement
    await user.click(backdrop)

    expect(dialog).toBeInTheDocument()

    await user.click(within(dialog).getByRole('button', { name: 'common.operation.cancel' }))
    await waitFor(() => {
      expect(
        screen.queryByRole('dialog', { name: 'agentV2.roster.createDialog.title' }),
      ).not.toBeInTheDocument()
    })
  })
})
