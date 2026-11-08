import type { PropsWithChildren } from 'react'
import type { WebAppAccessMember } from '@dify/contracts/api/console/apps/types.gen'
import { QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { AccessMode } from '@/models/access-control'
import { createTestQueryClient } from '@/test/query-client'
import { WebAppAccessControlDialog } from '../web-app-access-control-dialog'

const accessControlState = vi.hoisted(() => ({
  members: [] as WebAppAccessMember[],
  candidates: [] as WebAppAccessMember[],
}))

vi.mock('@/service/client', () => ({
  consoleQuery: {
    apps: {
      byAppId: {
        webappAccessControl: {
          get: {
            queryOptions: () => ({
              queryKey: ['webapp-access-control'],
              queryFn: async () => ({ members: accessControlState.members }),
              staleTime: 0,
              gcTime: 0,
              refetchOnMount: 'always' as const,
            }),
          },
          candidates: {
            get: {
              queryOptions: ({ input }: { input: { query?: { keyword?: string } } }) => ({
                queryKey: ['webapp-access-control-candidates', input.query?.keyword ?? ''],
                queryFn: async () => ({ members: accessControlState.candidates }),
                enabled: true,
                staleTime: 0,
                gcTime: 0,
              }),
            },
          },
        },
      },
    },
  },
}))

const memberAlice: WebAppAccessMember = {
  id: 'account-1',
  name: 'Alice',
  email: 'alice@example.com',
  avatar: null,
}
const memberBob: WebAppAccessMember = {
  id: 'account-2',
  name: 'Bob',
  email: 'bob@example.com',
  avatar: null,
}

function renderDialog(
  overrides: Partial<Parameters<typeof WebAppAccessControlDialog>[0]> = {},
) {
  const client = createTestQueryClient()
  const wrapper = ({ children }: PropsWithChildren) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  )
  return render(
    <WebAppAccessControlDialog open appId="app-1" onClose={vi.fn()} onSubmit={vi.fn()} {...overrides} />,
    { wrapper },
  )
}

describe('WebAppAccessControlDialog', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    accessControlState.members = []
    accessControlState.candidates = []
  })

  it('renders the current access mode and sso switch from the site settings', () => {
    renderDialog({ initialMode: AccessMode.ORGANIZATION, initialSsoEnabled: true })

    expect(
      screen.getByRole('radio', {
        name: 'app.accessControlDialog.accessItems.organization',
      }),
    ).toHaveAttribute('data-checked')
    expect(
      screen.getByRole('switch', { name: 'agentV2.agentDetail.access.webApp.ssoEnabled' }),
    ).toBeChecked()
  })

  it('falls back to public access for an unknown stored mode', () => {
    renderDialog({ initialMode: 'retired_mode' })

    expect(
      screen.getByRole('radio', { name: 'app.accessControlDialog.accessItems.anyone' }),
    ).toHaveAttribute('data-checked')
  })

  it('blocks confirming a private mode with an empty whitelist', () => {
    renderDialog({ initialMode: AccessMode.SPECIFIC_GROUPS_MEMBERS })

    const confirmButton = screen.getByRole('button', { name: 'common.operation.confirm' })
    expect(confirmButton).toBeDisabled()
  })

  it('submits the selected mode, sso flag, and loaded whitelist members', async () => {
    const user = userEvent.setup()
    const onSubmit = vi.fn()
    accessControlState.members = [memberAlice]
    renderDialog({ initialMode: AccessMode.SPECIFIC_GROUPS_MEMBERS, onSubmit })

    expect(await screen.findByText('Alice')).toBeInTheDocument()

    const ssoSwitch = screen.getByRole('switch', {
      name: 'agentV2.agentDetail.access.webApp.ssoEnabled',
    })
    await user.click(ssoSwitch)

    const confirmButton = screen.getByRole('button', { name: 'common.operation.confirm' })
    expect(confirmButton).toBeEnabled()
    await user.click(confirmButton)

    expect(onSubmit).toHaveBeenCalledWith(
      AccessMode.SPECIFIC_GROUPS_MEMBERS,
      true,
      [memberAlice],
    )
  })

  it('adds a candidate member via the search combobox', async () => {
    const user = userEvent.setup()
    const onSubmit = vi.fn()
    accessControlState.candidates = [memberAlice, memberBob]
    renderDialog({ initialMode: AccessMode.SPECIFIC_GROUPS_MEMBERS, onSubmit })

    await user.click(screen.getByRole('combobox', { name: 'common.operation.add' }))
    await user.click(await screen.findByText('Bob'))

    expect(await screen.findByRole('button', { name: 'common.operation.remove' })).toBeInTheDocument()
    expect(screen.getByText('Bob', { selector: 'p' })).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'common.operation.confirm' }))
    expect(onSubmit).toHaveBeenCalledWith(
      AccessMode.SPECIFIC_GROUPS_MEMBERS,
      false,
      [memberBob],
    )
  })

  it('removes a selected member through its chip', async () => {
    const user = userEvent.setup()
    accessControlState.members = [memberAlice]
    renderDialog({ initialMode: AccessMode.SPECIFIC_GROUPS_MEMBERS })

    expect(await screen.findByText('Alice')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'common.operation.remove' }))

    await waitFor(() => {
      expect(screen.queryByText('Alice')).not.toBeInTheDocument()
    })
    expect(screen.getByText('app.accessControlDialog.noGroupsOrMembers')).toBeInTheDocument()
  })

  it('submits a cleared member list when the mode is not private', async () => {
    const user = userEvent.setup()
    const onSubmit = vi.fn()
    accessControlState.members = [memberAlice]
    renderDialog({ initialMode: AccessMode.PUBLIC, onSubmit })

    await user.click(screen.getByRole('button', { name: 'common.operation.confirm' }))

    // 白名单数据保留在服务端;非 private 模式不落任何白名单变更。
    expect(onSubmit).toHaveBeenCalledWith(AccessMode.PUBLIC, false, [])
  })
})
