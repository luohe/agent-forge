import type { ReactNode } from 'react'
import type { OnSend } from '@/app/components/base/chat/types'
import type { SpeechToTextTarget } from '@/app/components/base/voice-input/types'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createStore, Provider as JotaiProvider } from 'jotai'
import { agentComposerModelAtom } from '@/features/agent-v2/agent-composer/store-modules/model'
import { agentComposerPromptAtom } from '@/features/agent-v2/agent-composer/store-modules/prompt'
import { seedRegisteredConsoleStateFixture } from '@/test/console/state-fixture'
import { AgentPreviewChatSession } from '../chat-session'

const sendMock = vi.hoisted(() => vi.fn())

vi.mock('@/context/account-state', async () => {
  const { createAccountStateModuleMock } = await import('@/test/console/state-fixture')
  return createAccountStateModuleMock(() => ({
    userProfile: { avatar_url: '', name: 'User' },
  }))
})

vi.mock('@/context/system-features-state', async () => {
  const { createSystemFeaturesStateModuleMock } = await import('@/test/console/state-fixture')
  return createSystemFeaturesStateModuleMock(() => ({ deploymentEdition: 'CLOUD' }))
})

// The readiness gate flows through ChatInputArea's `disabled` prop and the
// footer notice. The real primitive hides those behind pointer-events styling,
// so expose them as observable DOM to assert the gate without CSS coupling.
vi.mock('@/app/components/base/chat/chat/chat-input-area', () => ({
  default: function MockChatInputArea({
    disabled,
    footerNotice,
    onSend,
  }: {
    disabled?: boolean
    footerNotice?: ReactNode
    onSend?: OnSend
    speechToTextTarget?: SpeechToTextTarget
  }) {
    return (
      <div role="group" aria-label="chat input">
        <button type="button" disabled={disabled} onClick={() => onSend?.('hello')}>
          send
        </button>
        {footerNotice}
      </div>
    )
  },
}))

vi.mock('../chat-conversation', () => ({
  AgentPreviewChatConversation: () => <div data-testid="chat-conversation" />,
}))

function renderSession({
  provider,
  model,
  prompt,
}: {
  provider?: string
  model?: string
  prompt: string
}) {
  const store = createStore()
  seedRegisteredConsoleStateFixture(store)
  if (provider && model) store.set(agentComposerModelAtom, { provider, model })
  store.set(agentComposerPromptAtom, prompt)
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  })

  return render(
    <QueryClientProvider client={queryClient}>
      <JotaiProvider store={store}>
        <AgentPreviewChatSession
          conversationSessionKey="current-session"
          agentId="agent-1"
          agentSoulConfig={
            provider && model
              ? { model: { model_provider: provider, model, plugin_id: provider } }
              : { prompt: { system_prompt: prompt } }
          }
          clearChatList={false}
          initialChatTree={[]}
          inputPlaceholder="Message agent"
          renderEmptyState={() => null}
          sendMessage={sendMock}
          onClearChatListChange={vi.fn()}
          onCurrentSessionConversationIdChange={vi.fn()}
        />
      </JotaiProvider>
    </QueryClientProvider>,
  )
}

describe('AgentPreviewChatSession runtime readiness', () => {
  beforeEach(() => {
    sendMock.mockClear()
  })

  it('disables send and names the missing model when the runtime is not ready', () => {
    renderSession({ prompt: 'You are helpful.' })

    expect(screen.getByRole('button', { name: 'send' })).toBeDisabled()
    expect(
      screen.getByText('agentV2.agentDetail.configure.preview.notReady.missingModel'),
    ).toBeInTheDocument()
  })

  it('names the missing prompt when a model is selected but no instruction exists', () => {
    renderSession({ provider: 'openai', model: 'gpt-4', prompt: '' })

    expect(screen.getByRole('button', { name: 'send' })).toBeDisabled()
    expect(
      screen.getByText('agentV2.agentDetail.configure.preview.notReady.missingPrompt'),
    ).toBeInTheDocument()
  })

  it('enables send once a model and prompt are configured', async () => {
    const user = userEvent.setup()
    renderSession({ provider: 'openai', model: 'gpt-4', prompt: 'You are helpful.' })

    const sendButton = screen.getByRole('button', { name: 'send' })
    expect(sendButton).toBeEnabled()
    expect(
      screen.queryByText('agentV2.agentDetail.configure.preview.notReady.missingModel'),
    ).not.toBeInTheDocument()

    await user.click(sendButton)
    // The gate is open, so the send reaches the conversation controller.
  })
})
