import type { ComponentProps } from 'react'
import type { Mock } from 'vitest'
import type { AgentSoulConfigFormState } from '@/features/agent-v2/agent-composer/form-state'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createStore, Provider as JotaiProvider } from 'jotai'
import { defaultAgentSoulConfigFormState } from '@/features/agent-v2/agent-composer/form-state'
import {
  agentComposerDraftAtom,
  agentComposerSavedDraftAtom,
} from '@/features/agent-v2/agent-composer/store'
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
const composerQuery = vi.hoisted(() => ({
  data: undefined as unknown,
  shouldFail: false,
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

vi.mock('@/service/client', () => ({
  consoleQuery: {
    agent: {
      byAgentId: {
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
      },
    },
  },
}))

function renderPublishBar({
  activeConfigIsPublished,
  activeSnapshotCreatedAt,
  draftSavedAt,
  composerQueryFails = false,
  isPublishing,
  onPublish = vi.fn<PublishHandler>(),
  hasLocalChanges = false,
}: {
  activeConfigIsPublished?: boolean
  activeSnapshotCreatedAt?: number
  draftSavedAt?: number
  composerQueryFails?: boolean
  isPublishing?: boolean
  onPublish?: PublishMock
  hasLocalChanges?: boolean
} = {}) {
  composerQuery.shouldFail = composerQueryFails
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
      mutations: { retry: false },
    },
  })
  const draft: AgentSoulConfigFormState = hasLocalChanges
    ? { ...defaultAgentSoulConfigFormState, prompt: 'Unsaved prompt tweak' }
    : defaultAgentSoulConfigFormState
  const store = createStore()
  store.set(agentComposerSavedDraftAtom, defaultAgentSoulConfigFormState)
  store.set(agentComposerDraftAtom, draft)
  composerQuery.data = {
    active_config_is_published: activeConfigIsPublished ?? false,
    active_config_snapshot:
      activeSnapshotCreatedAt === undefined ? null : { created_at: activeSnapshotCreatedAt },
    agent_soul: {
      schema_version: 1,
    },
    draft: draftSavedAt ? { id: 'draft-1', updated_at: draftSavedAt / 1000 } : null,
    runtime_ready: true,
  }

  const view = render(
    <QueryClientProvider client={queryClient}>
      <JotaiProvider store={store}>
        <AgentConfigurePublishBar
          agentId="agent-1"
          isPublishing={isPublishing}
          onPublish={onPublish}
        />
      </JotaiProvider>
    </QueryClientProvider>,
  )

  return {
    ...view,
    onPublish,
  }
}

describe('AgentConfigurePublishBar', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    hotkeyRegistrations.clear()
    composerQuery.data = undefined
    composerQuery.shouldFail = false
  })

  it('shows the draft state with a saved time meta', async () => {
    renderPublishBar({ draftSavedAt: 1_700_000_000_000 })

    expect(
      await screen.findByRole('status', {
        name: 'agentV2.agentDetail.configure.publishBar.draft. agentV2.agentDetail.configure.publishBar.savedAt:{"time":"just now"}',
      }),
    ).toBeInTheDocument()
    expect(
      screen.getByRole('button', { name: /agentV2\.agentDetail\.publish/ }),
    ).toBeInTheDocument()
  })

  it('shows the published state with the snapshot publish time and disables publishing', async () => {
    renderPublishBar({
      activeConfigIsPublished: true,
      activeSnapshotCreatedAt: 1_700_000_000,
    })

    expect(
      await screen.findByRole('status', {
        name: 'agentV2.agentDetail.configure.publishBar.upToDate. agentV2.agentDetail.configure.publishBar.publishedAt:{"time":"just now"}',
      }),
    ).toBeInTheDocument()
    expect(
      screen.getByRole('button', {
        name: /agentV2\.agentDetail\.configure\.publishBar\.published/,
      }),
    ).toBeDisabled()
  })

  it('shows unpublished changes when the composer draft is dirty', async () => {
    renderPublishBar({
      activeConfigIsPublished: true,
      activeSnapshotCreatedAt: 1_700_000_000,
      hasLocalChanges: true,
    })

    expect(
      await screen.findByRole('status', {
        name: 'agentV2.agentDetail.configure.publishBar.unpublishedChanges. agentV2.agentDetail.configure.publishBar.saved',
      }),
    ).toBeInTheDocument()
    const publishUpdateButton = screen.getByRole('button', {
      name: /agentV2\.agentDetail\.configure\.publishBar\.publishUpdate/,
    })
    await waitFor(() => {
      expect(publishUpdateButton).toBeEnabled()
    })
  })

  it('shows the publishing state while a publish is in flight', async () => {
    renderPublishBar({ isPublishing: true })

    const publishingButton = await screen.findByRole('button', {
      name: /agentV2\.agentDetail\.configure\.publishBar\.publishing/,
    })
    // Loading buttons stay focusable, so they render aria-disabled instead of a native disabled attribute.
    await waitFor(() => {
      expect(publishingButton).toHaveAttribute('aria-disabled', 'true')
    })
  })

  it('publishes on click when publishing is available', async () => {
    const user = userEvent.setup()
    const onPublish = vi.fn<PublishHandler>()
    renderPublishBar({ onPublish })

    await user.click(
      await screen.findByRole('button', {
        name: /agentV2\.agentDetail\.publish/,
      }),
    )

    expect(onPublish).toHaveBeenCalledTimes(1)
  })

  it('triggers publish from the hotkey only when publishing is available', async () => {
    const onPublish = vi.fn<PublishHandler>()
    renderPublishBar({
      activeConfigIsPublished: true,
      activeSnapshotCreatedAt: 1_700_000_000,
      onPublish,
    })

    await waitFor(() => {
      expect(hotkeyRegistrations.get('Mod+Shift+P')?.options?.enabled).toBe(false)
    })
  })

  it('keeps the publish action disabled when the composer query fails', async () => {
    renderPublishBar({ composerQueryFails: true })

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /agentV2\.agentDetail\.publish/ })).toBeDisabled()
    })
  })
})
