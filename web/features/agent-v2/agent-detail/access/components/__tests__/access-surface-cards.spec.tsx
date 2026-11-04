import type { AgentAppDetailResponse } from '@dify/contracts/api/console/agent/types.gen'
import type React from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { seedSystemFeatures } from '@/test/console/query-data'
import { render } from '@/test/console/render'
import { ServiceApiAccessCard } from '../service-api-access-card'
import { WebAppAccessCard } from '../web-app-access-card'

const mocks = vi.hoisted(() => ({
  apiKeysQueryFn: vi.fn(),
  siteEnableMutation: vi.fn(),
  siteMutation: vi.fn(),
  siteAccessTokenResetMutation: vi.fn(),
  apiEnableMutation: vi.fn(),
  createApiKeyMutation: vi.fn(),
  deleteApiKeyMutation: vi.fn(),
  accessControlRender: vi.fn(),
}))

vi.mock('@/app/components/app/app-access-control', () => ({
  default: ({ app }: { app: { id: string; access_mode: string } }) => {
    mocks.accessControlRender(app)
    return <div role="dialog" aria-label="access-control" />
  },
}))

vi.mock('@/context/i18n', () => ({
  useDocLink: () => (path: string) => `https://docs.example.test${path}`,
}))

vi.mock('@langgenius/dify-ui/toast', () => ({
  toast: {
    error: vi.fn(),
    success: vi.fn(),
  },
}))

vi.mock('@/hooks/use-timestamp', () => ({
  default: () => ({
    formatTime: (value: number) => `formatted-${value}`,
  }),
}))

vi.mock('@/service/olb-api-keys', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/service/olb-api-keys')>()
  return {
    ...actual,
    useOlbApiKeys: () => ({
      data: [],
      isPending: false,
      isError: false,
      isSuccess: true,
      refetch: vi.fn(),
    }),
    useCreateOlbApiKey: () => ({ mutateAsync: vi.fn(), isPending: false }),
    useDeleteOlbApiKey: () => ({ mutateAsync: vi.fn(), isPending: false }),
  }
})

vi.mock('@/app/components/base/chat/embedded-chatbot/theme/theme-context', () => ({
  useThemeContext: () => ({
    buildTheme: vi.fn(),
    theme: {
      primaryColor: '#1C64F2',
    },
  }),
}))

vi.mock('@/context/account-state', async () => {
  const { createAccountStateModuleMock } = await import('@/test/console/state-fixture')
  return createAccountStateModuleMock(() => ({
    userProfile: { id: 'user-1' },
    currentWorkspace: { id: 'workspace-1' },
    workspacePermissionKeys: ['app.acl.edit'],
    langGeniusVersionInfo: {
      current_env: 'PRODUCTION',
      current_version: '',
      latest_version: '',
      version: '',
      release_date: '',
      release_notes: '',
      can_auto_update: false,
    },
  }))
})
vi.mock('@/context/workspace-state', async () => {
  const { createWorkspaceStateModuleMock } = await import('@/test/console/state-fixture')
  return createWorkspaceStateModuleMock(() => ({
    userProfile: { id: 'user-1' },
    currentWorkspace: { id: 'workspace-1' },
    workspacePermissionKeys: ['app.acl.edit'],
    langGeniusVersionInfo: {
      current_env: 'PRODUCTION',
      current_version: '',
      latest_version: '',
      version: '',
      release_date: '',
      release_notes: '',
      can_auto_update: false,
    },
  }))
})
vi.mock('@/context/permission-state', async () => {
  const { createPermissionStateModuleMock } = await import('@/test/console/state-fixture')
  return createPermissionStateModuleMock(() => ({
    userProfile: { id: 'user-1' },
    currentWorkspace: { id: 'workspace-1' },
    workspacePermissionKeys: ['app.acl.edit'],
    langGeniusVersionInfo: {
      current_env: 'PRODUCTION',
      current_version: '',
      latest_version: '',
      version: '',
      release_date: '',
      release_notes: '',
      can_auto_update: false,
    },
  }))
})
vi.mock('@/context/version-state', async () => {
  const { createVersionStateModuleMock } = await import('@/test/console/state-fixture')
  return createVersionStateModuleMock(() => ({
    userProfile: { id: 'user-1' },
    currentWorkspace: { id: 'workspace-1' },
    workspacePermissionKeys: ['app.acl.edit'],
    langGeniusVersionInfo: {
      current_env: 'PRODUCTION',
      current_version: '',
      latest_version: '',
      version: '',
      release_date: '',
      release_notes: '',
      can_auto_update: false,
    },
  }))
})

vi.mock('@/service/client', () => ({
  consoleQuery: {
    systemFeatures: {
      get: {
        queryKey: () => ['system-features'],
        queryOptions: (options: Record<string, unknown> = {}) => ({
          queryKey: ['system-features'],
          ...options,
        }),
      },
    },
    apps: {
      byAppId: {
        apiEnable: {
          post: {
            mutationOptions: (options = {}) => ({
              mutationFn: mocks.apiEnableMutation,
              ...options,
            }),
          },
        },
        siteEnable: {
          post: {
            mutationOptions: (options = {}) => ({
              mutationFn: mocks.siteEnableMutation,
              ...options,
            }),
          },
        },
        site: {
          post: {
            mutationOptions: (options = {}) => ({
              mutationFn: mocks.siteMutation,
              ...options,
            }),
          },
          accessTokenReset: {
            post: {
              mutationOptions: (options = {}) => ({
                mutationFn: mocks.siteAccessTokenResetMutation,
                ...options,
              }),
            },
          },
        },
      },
      byResourceId: {
        apiKeys: {
          get: {
            queryOptions: ({ input }: { input: { params: { resource_id: string } } }) => ({
              queryKey: ['app-api-keys', input.params.resource_id],
              queryFn: () => mocks.apiKeysQueryFn(input),
            }),
          },
          post: {
            mutationOptions: (options = {}) => ({
              mutationFn: mocks.createApiKeyMutation,
              ...options,
            }),
          },
          byApiKeyId: {
            delete: {
              mutationOptions: (options = {}) => ({
                mutationFn: mocks.deleteApiKeyMutation,
                ...options,
              }),
            },
          },
        },
      },
    },
    agent: {
      byAgentId: {
        get: {
          queryKey: ({ input }: { input: { params: { agent_id: string } } }) => [
            'agent-detail',
            input.params.agent_id,
          ],
        },
      },
    },
  },
}))

function createAgent(overrides: Partial<AgentAppDetailResponse> = {}): AgentAppDetailResponse {
  return {
    active_config_has_model: true,
    active_config_is_published: true,
    created_at: 1781660000,
    description: 'Support Agent',
    role: 'analyst',
    scope: 'roster',
    source: 'agent_app',
    status: 'active',
    updated_at: 1781660000,
    enable_api: true,
    enable_site: true,
    icon_url: null,
    id: 'agent-1',
    mode: 'agent',
    name: 'Support Agent',
    app_id: 'app-1',
    backing_app_id: 'app-1',
    api_base_url: 'https://api.example.test/v1',
    access_mode: 'sso_verified',
    site: {
      access_token: 'site-token',
      app_base_url: 'https://chat.example.test',
      chat_color_theme_inverted: false,
      default_language: 'en-US',
      icon_url: null,
      show_workflow_steps: false,
      title: 'Support Agent',
      use_icon_as_answer_icon: false,
    } as NonNullable<AgentAppDetailResponse['site']> & {
      access_token: string
      app_base_url: string
    },
    ...overrides,
  }
}

function renderWithQueryClient(
  ui: React.ReactElement,
  { webAppAuthEnabled = true }: { webAppAuthEnabled?: boolean } = {},
) {
  const queryClient = createConsoleQueryClient(webAppAuthEnabled)

  render(<QueryClientProvider client={queryClient}>{ui}</QueryClientProvider>)

  return queryClient
}

function createConsoleQueryClient(webAppAuthEnabled = true) {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: {
        retry: false,
      },
      mutations: {
        retry: false,
      },
    },
  })
  seedSystemFeatures(queryClient, {
    webapp_auth: {
      enabled: webAppAuthEnabled,
    },
  })
  return queryClient
}

describe('Agent access surface cards', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  describe('Web app access', () => {
    it('should render the backend web app URL and toggle site status through the backing app id', async () => {
      const user = userEvent.setup()
      mocks.siteEnableMutation.mockResolvedValueOnce({ enable_site: false })

      renderWithQueryClient(
        <WebAppAccessCard agent={createAgent()} agentId="agent-1" isLoading={false} />,
      )

      expect(screen.getByText('https://chat.example.test/agent/site-token')).toBeInTheDocument()
      expect(
        screen.getByRole('link', { name: 'agentV2.agentDetail.access.webApp.actions.launch' }),
      ).toHaveAttribute('href', 'https://chat.example.test/agent/site-token')
      expect(screen.getByText('agentV2.agentDetail.access.webApp.ssoEnabled')).toBeInTheDocument()

      await user.click(
        screen.getByRole('switch', {
          name: 'agentV2.agentDetail.access.toggleSurface:{"name":"agentV2.agentDetail.access.webApp.title"}',
        }),
      )

      await waitFor(() => {
        expect(mocks.siteEnableMutation.mock.calls[0]?.[0]).toEqual({
          params: {
            app_id: 'app-1',
          },
          body: {
            enable_site: false,
          },
        })
      })
    })

    it('should open the embedded dialog with the Agent web app route', async () => {
      const user = userEvent.setup()

      renderWithQueryClient(
        <WebAppAccessCard agent={createAgent()} agentId="agent-1" isLoading={false} />,
      )

      await user.click(
        screen.getByRole('button', { name: 'agentV2.agentDetail.access.webApp.actions.embedded' }),
      )

      const dialog = await screen.findByRole('dialog', {
        name: 'appOverview.overview.appInfo.embedded.title',
      })
      await waitFor(() => {
        expect(dialog).toHaveTextContent('https://chat.example.test/agent/site-token')
      })

      await user.click(
        within(dialog).getByRole('button', {
          name: 'appOverview.overview.appInfo.embedded.scripts',
        }),
      )

      await waitFor(() => {
        expect(dialog).toHaveTextContent("routeSegment: 'agent'")
      })
    })

    it('should close the embedded dialog from the close button', async () => {
      const user = userEvent.setup()

      renderWithQueryClient(
        <WebAppAccessCard agent={createAgent()} agentId="agent-1" isLoading={false} />,
      )

      await user.click(
        screen.getByRole('button', { name: 'agentV2.agentDetail.access.webApp.actions.embedded' }),
      )
      const dialog = await screen.findByRole('dialog', {
        name: 'appOverview.overview.appInfo.embedded.title',
      })

      await user.click(within(dialog).getByRole('button', { name: 'Close' }))

      await waitFor(() => {
        expect(
          screen.queryByRole('dialog', { name: 'appOverview.overview.appInfo.embedded.title' }),
        ).not.toBeInTheDocument()
      })
    })

    // Skipped while the brand-settings button is hidden (agent-webapp-site-branding):
    // the run page does not render site branding yet. Restore with the button.
    it.skip('should save settings through the backing app id and update the agent detail cache', async () => {
      const user = userEvent.setup()
      const agent = createAgent({
        site: {
          ...createAgent().site!,
          icon_url: 'https://files.example.test/old-icon.png',
        },
      })
      mocks.siteMutation.mockResolvedValueOnce({
        app_id: 'app-1',
        code: 'new-site-token',
        copyright: '',
        custom_disclaimer: '',
        customize_domain: null,
        customize_token_strategy: 'allow',
        default_language: 'en-US',
        description: 'Updated web description.',
        icon: '🤖',
        icon_background: '#FFEAD5',
        privacy_policy: '',
        prompt_public: false,
        show_workflow_steps: false,
        title: 'Support Portal',
        use_icon_as_answer_icon: true,
      })

      const queryClient = renderWithQueryClient(
        <WebAppAccessCard agent={agent} agentId="agent-1" isLoading={false} />,
      )
      queryClient.setQueryData(['agent-detail', 'agent-1'], agent)
      const invalidateSpy = vi.spyOn(queryClient, 'invalidateQueries')

      await user.click(
        screen.getByRole('button', { name: 'agentV2.agentDetail.access.webApp.actions.settings' }),
      )
      const dialog = await screen.findByRole('dialog', {
        name: 'appOverview.overview.appInfo.settings.title',
      })

      await user.clear(within(dialog).getByPlaceholderText('app.appNamePlaceholder'))
      await user.type(
        within(dialog).getByPlaceholderText('app.appNamePlaceholder'),
        'Support Portal',
      )
      await user.clear(
        within(dialog).getByRole('textbox', {
          name: 'appOverview.overview.appInfo.settings.webDesc',
        }),
      )
      await user.type(
        within(dialog).getByRole('textbox', {
          name: 'appOverview.overview.appInfo.settings.webDesc',
        }),
        'Updated web description.',
      )
      await user.clear(within(dialog).getByPlaceholderText('E.g #A020F0'))
      await user.type(within(dialog).getByPlaceholderText('E.g #A020F0'), '#123456')
      await user.click(within(dialog).getByRole('button', { name: 'common.operation.save' }))

      await waitFor(() => {
        expect(mocks.siteMutation.mock.calls[0]?.[0]).toEqual({
          params: {
            app_id: 'app-1',
          },
          body: expect.objectContaining({
            title: 'Support Portal',
            description: 'Updated web description.',
            chat_color_theme: '#123456',
          }),
        })
      })
      expect(mocks.siteMutation.mock.calls[0]?.[0].body).not.toHaveProperty('enable_sso')
      expect(
        queryClient.getQueryData<AgentAppDetailResponse>(['agent-detail', 'agent-1']),
      ).toMatchObject({
        site: {
          access_token: 'new-site-token',
          chat_color_theme: '#123456',
          description: 'Updated web description.',
          icon_url: null,
          title: 'Support Portal',
        },
      })
      expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ['agent-detail', 'agent-1'] })
    })

    // Skipped while the brand-settings button is hidden (agent-webapp-site-branding).
    it.skip('should fall back to the Agent icon tuple when WebApp site icon data is missing', async () => {
      const user = userEvent.setup()
      const agent = createAgent({
        icon: 'agent-image-file-id',
        icon_background: null,
        icon_type: 'image',
        icon_url: 'https://files.example.test/agent-icon.png',
        site: {
          ...createAgent().site!,
          icon: null,
          icon_background: null,
          icon_type: null,
          icon_url: null,
        },
      })
      mocks.siteMutation.mockResolvedValueOnce({
        app_id: 'app-1',
        code: 'site-token',
        copyright: '',
        custom_disclaimer: '',
        customize_domain: null,
        customize_token_strategy: 'allow',
        default_language: 'en-US',
        description: 'Support Agent',
        icon: 'agent-image-file-id',
        icon_background: null,
        privacy_policy: '',
        prompt_public: false,
        show_workflow_steps: false,
        title: 'Support Agent',
        use_icon_as_answer_icon: false,
      })

      renderWithQueryClient(<WebAppAccessCard agent={agent} agentId="agent-1" isLoading={false} />)

      await user.click(
        screen.getByRole('button', { name: 'agentV2.agentDetail.access.webApp.actions.settings' }),
      )
      const dialog = await screen.findByRole('dialog', {
        name: 'appOverview.overview.appInfo.settings.title',
      })
      expect(within(dialog).getByAltText('app icon')).toHaveAttribute(
        'src',
        'https://files.example.test/agent-icon.png',
      )

      await user.click(within(dialog).getByRole('button', { name: 'common.operation.save' }))

      await waitFor(() => {
        expect(mocks.siteMutation.mock.calls[0]?.[0].body).toEqual(
          expect.objectContaining({
            icon: 'agent-image-file-id',
            icon_background: undefined,
            icon_type: 'image',
          }),
        )
      })
    })

    it('should keep embedded disabled until the backing app id and web app token are available', () => {
      renderWithQueryClient(
        <WebAppAccessCard
          agent={createAgent({
            app_id: null,
            site: {
              ...createAgent().site!,
              access_token: null,
              code: null,
            },
          })}
          agentId="agent-1"
          isLoading={false}
        />,
      )

      expect(
        screen.getByRole('button', { name: 'agentV2.agentDetail.access.webApp.actions.embedded' }),
      ).toBeDisabled()
    })

    // Skipped while the brand-settings button is hidden (agent-webapp-site-branding).
    it.skip('should keep settings disabled until the backing app id and site data are available', () => {
      const agentWithoutApp = createAgent({
        app_id: null,
      })
      const agentWithoutSite = createAgent({
        site: null,
      })
      const queryClient = createConsoleQueryClient()
      const { rerender } = render(
        <QueryClientProvider client={queryClient}>
          <WebAppAccessCard agent={agentWithoutApp} agentId="agent-1" isLoading={false} />
        </QueryClientProvider>,
      )

      expect(
        screen.getByRole('button', { name: 'agentV2.agentDetail.access.webApp.actions.settings' }),
      ).toBeDisabled()

      rerender(
        <QueryClientProvider client={queryClient}>
          <WebAppAccessCard agent={agentWithoutSite} agentId="agent-1" isLoading={false} />
        </QueryClientProvider>,
      )

      expect(
        screen.getByRole('button', { name: 'agentV2.agentDetail.access.webApp.actions.settings' }),
      ).toBeDisabled()
    })
  })

  describe('Service API access', () => {
    it('should render the chat messages endpoint and toggle API status through the backing app id', async () => {
      const user = userEvent.setup()
      mocks.apiKeysQueryFn.mockResolvedValueOnce({ data: [] })
      mocks.apiEnableMutation.mockResolvedValueOnce({
        api_base_url: 'https://api.example.test/v1',
        enable_api: false,
      })
      const agent = createAgent()
      const queryClient = renderWithQueryClient(
        <ServiceApiAccessCard agent={agent} agentId="agent-1" isLoading={false} />,
      )
      queryClient.setQueryData(['agent-detail', 'agent-1'], agent)

      expect(screen.getByText('https://api.example.test/v1/chat-messages')).toBeInTheDocument()
      await user.click(
        screen.getByRole('switch', {
          name: 'agentV2.agentDetail.access.toggleSurface:{"name":"agentV2.agentDetail.access.serviceApi.title"}',
        }),
      )

      await waitFor(() => {
        expect(mocks.apiEnableMutation).toHaveBeenCalledWith(
          {
            params: { app_id: 'app-1' },
            body: { enable_api: false },
          },
          expect.anything(),
        )
      })
      expect(
        queryClient.getQueryData<AgentAppDetailResponse>(['agent-detail', 'agent-1']),
      ).toMatchObject({ enable_api: false })
    })

    it('should load and create App API keys with the backing app id', async () => {
      const user = userEvent.setup()
      mocks.apiKeysQueryFn.mockResolvedValue({
        data: [
          {
            id: 'key-1',
            token: 'app-secret-key-12345678901234567890',
            type: 'app',
            created_at: 1781660000,
            last_used_at: null,
          },
        ],
      })
      mocks.createApiKeyMutation.mockResolvedValueOnce({
        id: 'key-2',
        token: 'app-new-secret-key',
        type: 'app',
        created_at: 1781660001,
        last_used_at: null,
      })

      renderWithQueryClient(
        <ServiceApiAccessCard agent={createAgent()} agentId="agent-1" isLoading={false} />,
      )

      await waitFor(() => {
        expect(mocks.apiKeysQueryFn).toHaveBeenCalledWith({ params: { resource_id: 'app-1' } })
      })
      await user.click(
        screen.getByRole('button', {
          name: /agentV2\.agentDetail\.access\.serviceApi\.actions\.apiKey/,
        }),
      )
      const dialog = await screen.findByRole('dialog', { name: 'appApi.apiKeyModal.apiSecretKey' })
      expect(within(dialog).getByText('app...12345678901234567890')).toBeInTheDocument()

      await user.click(
        within(dialog).getByRole('button', { name: 'appApi.apiKeyModal.createNewSecretKey' }),
      )

      await waitFor(() => {
        expect(mocks.createApiKeyMutation).toHaveBeenCalledWith(
          {
            params: { resource_id: 'app-1' },
          },
          expect.anything(),
        )
      })
      expect(await screen.findByText('app-new-secret-key')).toBeInTheDocument()
    })

    it('should delete an App API key with the backing app id', async () => {
      const user = userEvent.setup()
      mocks.apiKeysQueryFn.mockResolvedValue({
        data: [
          {
            id: 'key-1',
            token: 'app-secret-key-12345678901234567890',
            type: 'app',
            created_at: 1781660000,
            last_used_at: null,
          },
        ],
      })
      mocks.deleteApiKeyMutation.mockResolvedValueOnce(undefined)

      renderWithQueryClient(
        <ServiceApiAccessCard agent={createAgent()} agentId="agent-1" isLoading={false} />,
      )
      await user.click(
        await screen.findByRole('button', {
          name: /agentV2\.agentDetail\.access\.serviceApi\.actions\.apiKey/,
        }),
      )
      const dialog = await screen.findByRole('dialog', { name: 'appApi.apiKeyModal.apiSecretKey' })
      await user.click(within(dialog).getByRole('button', { name: 'common.operation.delete' }))
      const confirmation = await screen.findByRole('alertdialog')
      await user.click(
        within(confirmation).getByRole('button', { name: 'common.operation.confirm' }),
      )

      await waitFor(() => {
        expect(mocks.deleteApiKeyMutation).toHaveBeenCalledWith(
          {
            params: {
              resource_id: 'app-1',
              api_key_id: 'key-1',
            },
          },
          expect.anything(),
        )
      })
    })
  })

  describe('Web app access control', () => {
    const accessControlAgent = () =>
      createAgent({
        access_mode: 'private',
        maintainer: 'user-1',
        permission_keys: ['app.acl.release_and_version'],
      })

    const accessControlButtonName = 'agentV2.agentDetail.access.webApp.actions.accessControl'

    it('should render the access control button when webapp auth is enabled and user can manage', () => {
      renderWithQueryClient(
        <WebAppAccessCard agent={accessControlAgent()} agentId="agent-1" isLoading={false} />,
      )

      expect(screen.getByRole('button', { name: accessControlButtonName })).toBeInTheDocument()
    })

    it('should hide the access control button when webapp auth is disabled', () => {
      renderWithQueryClient(
        <WebAppAccessCard agent={accessControlAgent()} agentId="agent-1" isLoading={false} />,
        { webAppAuthEnabled: false },
      )

      expect(
        screen.queryByRole('button', { name: accessControlButtonName }),
      ).not.toBeInTheDocument()
    })

    it('should hide the access control button when the user cannot manage access control', () => {
      renderWithQueryClient(
        <WebAppAccessCard
          agent={createAgent({ access_mode: 'private', permission_keys: [] })}
          agentId="agent-1"
          isLoading={false}
        />,
      )

      expect(
        screen.queryByRole('button', { name: accessControlButtonName }),
      ).not.toBeInTheDocument()
    })

    it.each([null, 'future-access-mode'])(
      'should hide the access control button when the access mode is %s',
      (accessMode) => {
        renderWithQueryClient(
          <WebAppAccessCard
            agent={createAgent({
              access_mode: accessMode,
              maintainer: 'user-1',
              permission_keys: ['app.acl.release_and_version'],
            })}
            agentId="agent-1"
            isLoading={false}
          />,
        )

        expect(
          screen.queryByRole('button', { name: accessControlButtonName }),
        ).not.toBeInTheDocument()
      },
    )

    it('should open the access control dialog wired with the backing app id', async () => {
      const user = userEvent.setup()

      renderWithQueryClient(
        <WebAppAccessCard
          agent={createAgent({
            access_mode: 'private',
            app_id: 'source-app-1',
            backing_app_id: 'backing-app-1',
            maintainer: 'user-1',
            permission_keys: ['app.acl.release_and_version'],
          })}
          agentId="agent-1"
          isLoading={false}
        />,
      )

      await user.click(screen.getByRole('button', { name: accessControlButtonName }))

      expect(screen.getByRole('dialog', { name: 'access-control' })).toBeInTheDocument()
      expect(mocks.accessControlRender).toHaveBeenCalledWith({
        id: 'backing-app-1',
        access_mode: 'private',
      })
    })
  })
})
