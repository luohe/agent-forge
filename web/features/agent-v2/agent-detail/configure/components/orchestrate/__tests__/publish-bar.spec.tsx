import type { AgentConfigSnapshotSummaryResponse } from '@dify/contracts/api/console/agent/types.gen'
import type { ComponentProps } from 'react'
import type { Mock } from 'vitest'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { createStore, Provider as JotaiProvider } from 'jotai'
import { defaultAgentSoulConfigFormState } from '@/features/agent-v2/agent-composer/form-state'
import {
  agentComposerDraftAtom,
  agentComposerSavedDraftAtom,
} from '@/features/agent-v2/agent-composer/store'
import { agentComposerPromptAtom } from '@/features/agent-v2/agent-composer/store-modules/prompt'
import { AgentConfigurePublishBar } from '../publish-bar'

type PublishHandler = NonNullable<ComponentProps<typeof AgentConfigurePublishBar>['onPublish']>
type PublishMock = Mock<PublishHandler>

const hotkeyRegistrations = vi.hoisted(
  () =>
    new Map<
      string,
      {
        callback: (event: { preventDefault: () => void }) => void
        options?: { enabled?: boolean; ignoreInputs?: boolean }
      }
    >(),
)

const mockFormatForDisplay = vi.hoisted(() => vi.fn((hotkey: string) => `display:${hotkey}`))
const mockFormatTimeFromNow = vi.hoisted(() => vi.fn(() => 'just now'))
const mockFormatTime = vi.hoisted(() => vi.fn((timestamp: number) => `formatted:${timestamp}`))
const restoreVersionMutation = vi.hoisted(() =>
  vi.fn(async (_input: unknown) => ({
    active_config_snapshot_id: 'snapshot-2',
    result: 'success',
  })),
)
const toastMock = vi.hoisted(() => ({
  error: vi.fn(),
  success: vi.fn(),
}))
const composerQuery = vi.hoisted(() => ({
  data: undefined as unknown,
  shouldFail: false,
}))

vi.mock('@langgenius/dify-ui/toast', () => ({
  toast: toastMock,
}))

vi.mock('@tanstack/react-hotkeys', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@tanstack/react-hotkeys')>()
  return {
    ...actual,
    formatForDisplay: mockFormatForDisplay,
    useHotkey: (
      hotkey: string,
      callback: (event: { preventDefault: () => void }) => void,
      options?: { enabled?: boolean; ignoreInputs?: boolean },
    ) => {
      hotkeyRegistrations.set(hotkey, { callback, options })
    },
  }
})

vi.mock('@/hooks/use-format-time-from-now', () => ({
  useFormatTimeFromNow: () => ({
    formatTimeFromNow: mockFormatTimeFromNow,
  }),
}))

vi.mock('@/hooks/use-timestamp', () => ({
  default: () => ({
    formatTime: mockFormatTime,
  }),
}))

vi.mock('@/service/client', () => ({
  consoleQuery: {
    agent: {
      byAgentId: {
        get: {
          queryKey: ({ input }: { input: { params: { agent_id: string } } }) => ['agent', input],
        },
        composer: {
          get: {
            queryKey: ({ input }: { input: { params: { agent_id: string } } }) => [
              'agent-composer',
              input,
            ],
            queryOptions: ({ input }: { input: { params: { agent_id: string } } }) => ({
              queryKey: ['agent-composer', input],
              queryFn: async () => {
                if (composerQuery.shouldFail) throw new Error('Composer query failed')

                return composerQuery.data
              },
            }),
          },
        },
        versions: {
          byVersionId: {
            restore: {
              post: {
                mutationOptions: () => ({ mutationFn: restoreVersionMutation }),
              },
            },
          },
          get: {
            key: () => ['agent-versions'],
          },
        },
      },
    },
  },
}))

const activeConfigSnapshot: AgentConfigSnapshotSummaryResponse = {
  id: 'snapshot-1',
  agent_id: 'agent-1',
  version: 1,
  created_at: 1710000000,
}

const savedDraftWithFile = {
  ...defaultAgentSoulConfigFormState,
  tools: [
    {
      id: 'cli-1',
      kind: 'cli',
      name: 'Run tests',
      installCommand: 'pnpm test',
    },
  ],
} satisfies typeof defaultAgentSoulConfigFormState

function renderPublishBar({
  activeConfigIsPublished,
  activeConfigSnapshot,
  draftSavedAt,
  composerQueryAvailable = true,
  composerQueryFails = false,
  isPublishing,
  onPublish = vi.fn<PublishHandler>(),
  onExitVersions = vi.fn(),
  onVersionRestored = vi.fn(),
  prompt = '',
  selectedVersionSnapshot,
  setupStore,
}: {
  activeConfigIsPublished?: boolean
  activeConfigSnapshot?: AgentConfigSnapshotSummaryResponse | null
  draftSavedAt?: number
  composerQueryAvailable?: boolean
  composerQueryFails?: boolean
  isPublishing?: boolean
  onPublish?: PublishMock
  onExitVersions?: Mock<() => void>
  onVersionRestored?: Mock<() => void | Promise<void>>
  prompt?: string
  selectedVersionSnapshot?: AgentConfigSnapshotSummaryResponse | null
  setupStore?: (store: ReturnType<typeof createStore>) => void
} = {}) {
  composerQuery.shouldFail = composerQueryFails
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
      mutations: { retry: false },
    },
  })
  const store = createStore()
  store.set(agentComposerPromptAtom, prompt)
  setupStore?.(store)
  const composerQueryKey = ['agent-composer', { params: { agent_id: 'agent-1' } }]
  const composerState = {
    active_config_is_published: activeConfigIsPublished ?? false,
    active_config_snapshot: activeConfigSnapshot,
    agent: {
      id: 'agent-1',
      name: 'Iris',
    },
    agent_soul: {
      schema_version: 1,
    },
    draft: draftSavedAt
      ? {
          agent_id: 'agent-1',
          draft_type: 'draft',
          id: 'draft-1',
          updated_at: draftSavedAt / 1000,
        }
      : null,
    save_options: ['save_to_current_version'],
    variant: 'agent_app',
  }
  composerQuery.data = composerState
  if (composerQueryAvailable) {
    queryClient.setQueryData(composerQueryKey, composerState)
  }

  const renderPublishBarTree = (nextProps?: { isPublishing?: boolean }) => (
    <QueryClientProvider client={queryClient}>
      <JotaiProvider store={store}>
        <AgentConfigurePublishBar
          agentId="agent-1"
          isPublishing={nextProps?.isPublishing ?? isPublishing}
          selectedVersionSnapshot={selectedVersionSnapshot}
          onPublish={onPublish}
          onExitVersions={onExitVersions}
          onOpenVersions={vi.fn()}
          onVersionRestored={onVersionRestored}
        />
      </JotaiProvider>
    </QueryClientProvider>
  )
  const view = render(renderPublishBarTree())

  return {
    ...view,
    queryClient,
    onExitVersions,
    onPublish,
    onVersionRestored,
    rerenderPublishBar: renderPublishBarTree,
  }
}

describe('AgentConfigurePublishBar', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    hotkeyRegistrations.clear()
    restoreVersionMutation.mockResolvedValue({
      active_config_snapshot_id: 'snapshot-2',
      result: 'success',
    })
    composerQuery.data = undefined
    composerQuery.shouldFail = false
    vi.spyOn(console, 'log').mockImplementation(() => {})
  })

  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('should render draft state with a formatted publish shortcut', () => {
    renderPublishBar()

    expect(screen.getByText('agentV2.agentDetail.configure.publishBar.draft')).toBeInTheDocument()
    expect(screen.getByText('agentV2.agentDetail.configure.publishBar.saved')).toBeInTheDocument()
    expect(
      screen.getByRole('button', { name: /agentV2\.agentDetail\.publish/ }),
    ).toBeInTheDocument()
    expect(screen.getByText('display:Mod')).toBeInTheDocument()
    expect(screen.getByText('display:Shift')).toBeInTheDocument()
    expect(screen.getByText('display:P')).toBeInTheDocument()
    expect(mockFormatForDisplay).toHaveBeenCalledWith('Mod')
    expect(hotkeyRegistrations.get('Mod+Shift+P')?.options).toEqual(
      expect.objectContaining({ enabled: true, ignoreInputs: false }),
    )
  })

  it('should allow publish request when knowledge retrieval validation fails', async () => {
    const { onPublish } = renderPublishBar({
      setupStore: (store) => {
        store.set(agentComposerDraftAtom, {
          ...defaultAgentSoulConfigFormState,
          knowledgeRetrievals: [
            {
              id: 'retrieval-1',
              name: 'Docs Search',
              datasetRefs: [],
            },
          ],
        })
      },
    })

    expect(
      screen.getByRole('button', {
        name: /agentV2\.agentDetail\.configure\.publishBar\.publishUpdate/,
      }),
    ).toBeEnabled()
    expect(
      screen.queryByText(
        'common.errorMsg.fieldRequired:{"field":"agentV2.agentDetail.configure.knowledgeRetrieval.dialog.knowledge.label"}',
      ),
    ).not.toBeInTheDocument()
    expect(hotkeyRegistrations.get('Mod+Shift+P')?.options).toEqual(
      expect.objectContaining({ enabled: true, ignoreInputs: false }),
    )

    fireEvent.click(
      screen.getByRole('button', {
        name: /agentV2\.agentDetail\.configure\.publishBar\.publishUpdate/,
      }),
    )

    await waitFor(() => {
      expect(onPublish).toHaveBeenCalledTimes(1)
    })
  })

  it('should restore the selected version from view-only mode', async () => {
    const selectedVersionSnapshot = {
      ...activeConfigSnapshot,
      id: 'snapshot-2',
      version: 2,
      version_note: 'Stable version',
      created_by: 'Alice',
    }

    const onVersionRestored = vi.fn().mockResolvedValue(undefined)
    const { onExitVersions } = renderPublishBar({
      onVersionRestored,
      selectedVersionSnapshot,
    })

    expect(screen.getByText('Stable version')).toBeInTheDocument()
    expect(screen.getByText('agentV2.agentDetail.versionHistory.viewOnly')).toBeInTheDocument()
    expect(screen.getByText('formatted:1710000000 · Alice')).toBeInTheDocument()
    fireEvent.click(
      screen.getByRole('button', { name: 'agentV2.agentDetail.versionHistory.restore' }),
    )

    await waitFor(() => {
      expect(restoreVersionMutation).toHaveBeenCalled()
    })
    expect(restoreVersionMutation.mock.calls[0]?.[0]).toEqual({
      params: {
        agent_id: 'agent-1',
        version_id: 'snapshot-2',
      },
    })
    await waitFor(() => expect(onVersionRestored).toHaveBeenCalled())
    expect(onVersionRestored.mock.invocationCallOrder[0]).toBeLessThan(
      onExitVersions.mock.invocationCallOrder[0]!,
    )
    expect(toastMock.success).toHaveBeenCalledWith('common.api.actionSuccess')
  })

  it('should render saved time from the latest draft save timestamp', () => {
    renderPublishBar({ draftSavedAt: 1710000100000 })

    expect(
      screen.getByText(/agentV2\.agentDetail\.configure\.publishBar\.savedAt/),
    ).toBeInTheDocument()
    expect(mockFormatTimeFromNow).toHaveBeenCalledWith(1710000100000)
  })

  it('should render published state from the active snapshot and disable publish logic', () => {
    const { onPublish } = renderPublishBar({
      activeConfigIsPublished: true,
      activeConfigSnapshot,
    })

    expect(
      screen.getByText('agentV2.agentDetail.configure.publishBar.upToDate'),
    ).toBeInTheDocument()
    expect(
      screen.getByText(/agentV2\.agentDetail\.configure\.publishBar\.publishedAt/),
    ).toBeInTheDocument()
    expect(
      screen.getByRole('button', { name: 'agentV2.agentDetail.configure.publishBar.published' }),
    ).toBeDisabled()
    expect(screen.queryByText('display:Mod')).not.toBeInTheDocument()
    expect(mockFormatTimeFromNow).toHaveBeenCalledWith(1710000000 * 1000)
    expect(hotkeyRegistrations.get('Mod+Shift+P')?.options).toEqual(
      expect.objectContaining({ enabled: false, ignoreInputs: false }),
    )

    fireEvent.click(
      screen.getByRole('button', { name: 'agentV2.agentDetail.configure.publishBar.published' }),
    )

    expect(onPublish).not.toHaveBeenCalled()
  })

  it('should fail closed while the Composer Query is unavailable', async () => {
    renderPublishBar({
      composerQueryAvailable: false,
      composerQueryFails: true,
    })

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /agentV2\.agentDetail\.publish/ })).toBeDisabled()
    })
    expect(screen.getByRole('button', { name: /agentV2\.agentDetail\.publish/ })).toBeDisabled()
    expect(hotkeyRegistrations.get('Mod+Shift+P')?.options).toEqual(
      expect.objectContaining({ enabled: false, ignoreInputs: false }),
    )
  })

  it('should fail closed when refreshing cached Composer state fails', async () => {
    renderPublishBar({
      activeConfigIsPublished: false,
      activeConfigSnapshot,
      composerQueryFails: true,
    })

    await waitFor(() => {
      expect(
        screen.getByRole('button', {
          name: /agentV2\.agentDetail\.configure\.publishBar\.publishUpdate/,
        }),
      ).toBeDisabled()
    })
    expect(hotkeyRegistrations.get('Mod+Shift+P')?.options).toEqual(
      expect.objectContaining({ enabled: false, ignoreInputs: false }),
    )
  })

  it('should show unpublished state from local draft changes even when active config is published', () => {
    renderPublishBar({
      activeConfigIsPublished: true,
      activeConfigSnapshot: null,
      prompt: 'Updated system prompt',
    })

    expect(
      screen.getByText('agentV2.agentDetail.configure.publishBar.unpublishedChanges'),
    ).toBeInTheDocument()
    expect(
      screen.getByRole('button', {
        name: /agentV2\.agentDetail\.configure\.publishBar\.publishUpdate/,
      }),
    ).toBeInTheDocument()
    expect(hotkeyRegistrations.get('Mod+Shift+P')?.options).toEqual(
      expect.objectContaining({ enabled: true, ignoreInputs: false }),
    )
  })

  it('should initialize unpublished state when active config is not published', async () => {
    const { onPublish } = renderPublishBar({
      activeConfigIsPublished: false,
      activeConfigSnapshot,
    })

    expect(
      screen.getByText('agentV2.agentDetail.configure.publishBar.unpublishedChanges'),
    ).toBeInTheDocument()
    expect(screen.getByText('agentV2.agentDetail.configure.publishBar.saved')).toBeInTheDocument()
    expect(
      screen.getByRole('button', {
        name: /agentV2\.agentDetail\.configure\.publishBar\.publishUpdate/,
      }),
    ).toBeInTheDocument()
    expect(hotkeyRegistrations.get('Mod+Shift+P')?.options).toEqual(
      expect.objectContaining({ enabled: true, ignoreInputs: false }),
    )

    fireEvent.click(
      screen.getByRole('button', {
        name: /agentV2\.agentDetail\.configure\.publishBar\.publishUpdate/,
      }),
    )

    await waitFor(() => {
      expect(onPublish).toHaveBeenCalledTimes(1)
    })
  })

  it('should publish the current draft payload from the unpublished changes state', async () => {
    const { onPublish } = renderPublishBar({
      activeConfigSnapshot,
      prompt: 'Updated system prompt',
    })

    expect(
      screen.getByText('agentV2.agentDetail.configure.publishBar.unpublishedChanges'),
    ).toBeInTheDocument()

    fireEvent.click(
      screen.getByRole('button', {
        name: /agentV2\.agentDetail\.configure\.publishBar\.publishUpdate/,
      }),
    )

    await waitFor(() => {
      expect(onPublish).toHaveBeenCalledTimes(1)
    })
  })

  it('should publish directly from the publish shortcut', async () => {
    const { onPublish } = renderPublishBar({
      activeConfigSnapshot,
      prompt: 'Updated system prompt',
    })
    const publishShortcut = hotkeyRegistrations.get('Mod+Shift+P')

    await act(async () => {
      await publishShortcut?.callback({ preventDefault: vi.fn() })
    })

    expect(onPublish).toHaveBeenCalledTimes(1)
  })
})
