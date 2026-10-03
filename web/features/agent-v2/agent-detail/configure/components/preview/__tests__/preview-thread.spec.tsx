import type { AppendMessage } from '@assistant-ui/react'
import type { PreviewChatMessage } from '../hooks/use-agent-session'
import type { PreviewThreadProps } from '../preview-thread'
import { AssistantRuntimeProvider, useExternalStoreRuntime } from '@assistant-ui/react'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { toThreadMessageLike } from '../preview-message-converter'
import { PreviewThread } from '../preview-thread'

// base/markdown loads its renderer via dynamic(ssr:false) — async in tests. Mock
// it to a synchronous div so assertions about assistant text stay deterministic
// and we can assert the content actually reaches the Markdown renderer.
vi.mock('@/app/components/base/markdown', () => ({
  Markdown: ({ content }: { content: string }) => (
    <div data-testid="preview-markdown" data-content={String(content)}>
      {String(content)}
    </div>
  ),
}))

// Tool pane copy uses copy-to-clipboard + toast; stub both so the copy action
// is observable without touching the real clipboard or toast portal. vi.mock is
// hoisted above imports, so the shared mock must be created via vi.hoisted.
const { copyMock } = vi.hoisted(() => ({ copyMock: vi.fn() }))
vi.mock('copy-to-clipboard', () => ({ default: (text: string) => copyMock(text) }))
vi.mock('@langgenius/dify-ui/toast', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))

// Mount PreviewThread against a read-only ExternalStoreRuntime seeded with a
// fixed message list, so we assert what the tool-call parts render — the same
// runtime wiring the preview panel uses, minus the live SSE hook.
function ThreadHarness({
  messages,
  isRunning = false,
  onNew = async () => {},
  onCancel = async () => {},
  threadProps,
}: {
  messages: PreviewChatMessage[]
  isRunning?: boolean
  onNew?: Parameters<typeof useExternalStoreRuntime>[0]['onNew']
  onCancel?: Parameters<typeof useExternalStoreRuntime>[0]['onCancel']
  threadProps?: PreviewThreadProps
}) {
  const runtime = useExternalStoreRuntime({
    messages,
    isRunning,
    onNew,
    onCancel,
    convertMessage: toThreadMessageLike,
  })
  return (
    <AssistantRuntimeProvider runtime={runtime}>
      <PreviewThread {...threadProps} />
    </AssistantRuntimeProvider>
  )
}

describe('PreviewThread task list rendering', () => {
  it('renders one aggregate task list with progress and status semantics', () => {
    render(
      <ThreadHarness
        messages={[
          {
            id: 'a1',
            role: 'assistant',
            content: '',
            taskList: [
              {
                id: '1',
                subject: 'Completed task',
                status: 'completed',
                blocks: [],
                blockedBy: [],
              },
              {
                id: '2',
                subject: 'Pending task',
                activeForm: 'Working on task',
                status: 'in_progress',
                owner: 'frontend',
                blocks: [],
                blockedBy: ['1'],
              },
            ],
          },
        ]}
      />,
    )

    const list = screen.getByRole('region', {
      name: 'agentV2.agentDetail.configure.preview.taskList.title',
    })
    expect(list).toHaveTextContent(
      'agentV2.agentDetail.configure.preview.taskList.summary:{"completed":1,"total":2,"active":1,"pending":0}',
    )
    expect(list).toHaveTextContent('Completed task')
    expect(list).toHaveTextContent('Working on task')
    expect(list).toHaveTextContent(
      '@frontend · agentV2.agentDetail.configure.preview.taskList.blockedBy:{"ids":"1"}',
    )
  })

  it('keeps the task list before messages that arrive after its anchor', () => {
    render(
      <ThreadHarness
        messages={[
          {
            id: 'a1',
            role: 'assistant',
            content: '',
            taskList: [
              { id: '1', subject: 'Anchored task', status: 'pending', blocks: [], blockedBy: [] },
            ],
          },
          { id: 'u2', role: 'user', content: 'later user message' },
          { id: 'a2', role: 'assistant', content: 'later assistant message' },
        ]}
      />,
    )

    const taskList = screen.getByRole('region', {
      name: 'agentV2.agentDetail.configure.preview.taskList.title',
    })
    const laterUserMessage = screen.getByText('later user message')
    expect(
      taskList.compareDocumentPosition(laterUserMessage) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy()
  })
})

describe('PreviewThread tool-call rendering', () => {
  it('renders a running tool call with its name and no result', () => {
    render(
      <ThreadHarness
        messages={[
          {
            id: 'a1',
            role: 'assistant',
            content: '',
            toolInvocations: [
              { toolUseId: 'tu-1', name: 'Read', args: { file_path: '/x' }, status: 'running' },
            ],
          },
        ]}
      />,
    )
    expect(screen.getByText('Read')).toBeInTheDocument()
  })

  it('renders a completed tool call alongside the answer text', () => {
    render(
      <ThreadHarness
        messages={[
          {
            id: 'a1',
            role: 'assistant',
            content: 'here you go',
            toolInvocations: [
              {
                toolUseId: 'tu-1',
                name: 'Read',
                args: { file_path: '/x' },
                result: 'file body',
                isError: false,
                status: 'done',
              },
            ],
          },
        ]}
      />,
    )
    expect(screen.getByText('Read')).toBeInTheDocument()
    expect(screen.getByText('here you go')).toBeInTheDocument()
  })

  it('marks an errored tool call so a failure is visibly distinct', () => {
    render(
      <ThreadHarness
        messages={[
          {
            id: 'a1',
            role: 'assistant',
            content: '',
            toolInvocations: [
              {
                toolUseId: 'tu-9',
                name: 'Bash',
                args: {},
                result: 'boom',
                isError: true,
                status: 'error',
              },
            ],
          },
        ]}
      />,
    )
    const tool = screen.getByTestId('preview-tool-call')
    expect(tool).toHaveAttribute('data-error', 'true')
    expect(tool).toHaveTextContent('Bash')
  })
})

describe('PreviewThread tool-call IN/OUT panes', () => {
  beforeEach(() => copyMock.mockClear())

  it('renders Read as a compact one-line node without IN/OUT panes', () => {
    render(
      <ThreadHarness
        messages={[
          {
            id: 'a1',
            role: 'assistant',
            content: '',
            toolInvocations: [
              { toolUseId: 'tu-1', name: 'Read', args: { file_path: '/x' }, status: 'running' },
            ],
          },
        ]}
      />,
    )
    expect(screen.getByText('/x')).toBeInTheDocument()
    expect(screen.queryByText('IN')).not.toBeInTheDocument()
    expect(screen.queryByText('OUT')).not.toBeInTheDocument()
  })

  it('shows the error output when a Read call fails', () => {
    render(
      <ThreadHarness
        messages={[
          {
            id: 'a1',
            role: 'assistant',
            content: '',
            toolInvocations: [
              {
                toolUseId: 'tu-read-error',
                name: 'Read',
                args: { file_path: '/missing' },
                result: 'ENOENT: file not found',
                isError: true,
                status: 'error',
              },
            ],
          },
        ]}
      />,
    )
    expect(screen.getByText('OUT')).toBeInTheDocument()
    expect(screen.getByText('ENOENT: file not found')).toBeInTheDocument()
  })

  it('renders IN and OUT panes for a detailed tool once it completes', () => {
    render(
      <ThreadHarness
        messages={[
          {
            id: 'a1',
            role: 'assistant',
            content: '',
            toolInvocations: [
              {
                toolUseId: 'tu-1',
                name: 'Bash',
                args: { command: 'cat /x' },
                result: 'file body',
                isError: false,
                status: 'done',
              },
            ],
          },
        ]}
      />,
    )
    expect(screen.getByText('IN')).toBeInTheDocument()
    expect(screen.getByText('OUT')).toBeInTheDocument()
    expect(screen.getByText('file body')).toBeInTheDocument()
  })

  it('formats structured IN values as indented JSON', () => {
    render(
      <ThreadHarness
        messages={[
          {
            id: 'a1',
            role: 'assistant',
            content: '',
            toolInvocations: [
              {
                toolUseId: 'tu-json',
                name: 'Bash',
                args: { command: 'printf ok', options: ['quiet', 'safe'] },
                status: 'running',
              },
            ],
          },
        ]}
      />,
    )
    expect(screen.getByText(/"options": \[/)).toBeInTheDocument()
    expect(screen.getByText(/"quiet"/)).toBeInTheDocument()
  })

  it('uses timeline dots without adding status labels or icons to the tool title', () => {
    const { container } = render(
      <ThreadHarness
        messages={[
          {
            id: 'a1',
            role: 'assistant',
            content: '',
            toolInvocations: [
              {
                toolUseId: 'tu-running',
                name: 'Bash',
                args: { command: 'sleep 1' },
                status: 'running',
              },
            ],
          },
        ]}
      />,
    )
    expect(container.querySelector('[data-timeline-dot="running"]')).not.toBeNull()
    expect(
      screen.getByText('Bash: workflow.common.running', { selector: '.sr-only' }),
    ).toBeInTheDocument()
    expect(
      screen.queryByText(/running|运行中|completed|已完成/i, { selector: ':not(.sr-only)' }),
    ).not.toBeInTheDocument()
  })

  it('surfaces the description arg next to the tool name', () => {
    render(
      <ThreadHarness
        messages={[
          {
            id: 'a1',
            role: 'assistant',
            content: '',
            toolInvocations: [
              {
                toolUseId: 'tu-1',
                name: 'Bash',
                args: { command: 'ls', description: 'List files' },
                result: 'ok',
                status: 'done',
              },
            ],
          },
        ]}
      />,
    )
    expect(screen.getByText('List files')).toBeInTheDocument()
  })

  it('copies the OUT pane text when its copy tool is clicked', async () => {
    const user = userEvent.setup()
    render(
      <ThreadHarness
        messages={[
          {
            id: 'a1',
            role: 'assistant',
            content: '',
            toolInvocations: [
              {
                toolUseId: 'tu-1',
                name: 'Bash',
                args: { command: 'cat /x' },
                result: 'file body',
                status: 'done',
              },
            ],
          },
        ]}
      />,
    )
    // Only the OUT pane's copy button carries this label while the dialog is closed.
    const copyButton = screen.getByRole('button', {
      name: 'agentV2.agentDetail.configure.preview.actions.copy OUT',
    })
    await user.click(copyButton)
    expect(copyMock).toHaveBeenCalledWith('file body')
  })

  it('opens a dialog with the full pane content when expand is clicked', async () => {
    const user = userEvent.setup()
    render(
      <ThreadHarness
        messages={[
          {
            id: 'a1',
            role: 'assistant',
            content: '',
            toolInvocations: [
              {
                toolUseId: 'tu-1',
                name: 'Bash',
                args: { command: 'cat /x' },
                result: 'the full result body',
                status: 'done',
              },
            ],
          },
        ]}
      />,
    )
    // Only the OUT pane's expand button carries this label before the dialog opens.
    const expandButton = screen.getByRole('button', {
      name: 'agentV2.agentDetail.configure.preview.actions.expand OUT',
    })
    // Expand OUT; the same text now appears both inline and in the dialog.
    await user.click(expandButton)
    expect(screen.getByRole('dialog')).toBeInTheDocument()
    expect(screen.getAllByText('the full result body').length).toBeGreaterThan(1)
  })
})

describe('PreviewThread timeline', () => {
  it('shows a waiting animation until the assistant produces its first part', () => {
    render(<ThreadHarness messages={[{ id: 'a1', role: 'assistant', content: '' }]} isRunning />)

    expect(screen.getByRole('status')).toHaveTextContent(
      'agentV2.agentDetail.configure.preview.germinating',
    )
  })

  it('does not show the waiting animation after an empty assistant message completes', () => {
    render(<ThreadHarness messages={[{ id: 'a1', role: 'assistant', content: '' }]} />)

    expect(screen.queryByRole('status')).not.toBeInTheDocument()
  })

  it('places each assistant part on a timeline node with a state-colored dot', () => {
    const { container } = render(
      <ThreadHarness
        messages={[
          {
            id: 'a1',
            role: 'assistant',
            content: 'done narrating',
            toolInvocations: [
              {
                toolUseId: 't1',
                name: 'Read',
                args: { file_path: '/x' },
                result: 'ok',
                isError: false,
                status: 'done',
              },
              {
                toolUseId: 't2',
                name: 'Bash',
                args: {},
                result: 'boom',
                isError: true,
                status: 'error',
              },
              { toolUseId: 't3', name: 'Grep', args: { q: 'x' }, status: 'running' },
            ],
          },
        ]}
      />,
    )
    // Three tool nodes (done / error / running) + one text node for the answer.
    expect(container.querySelector('[data-timeline-dot="done"]')).not.toBeNull()
    expect(container.querySelector('[data-timeline-dot="error"]')).not.toBeNull()
    expect(container.querySelector('[data-timeline-dot="running"]')).not.toBeNull()
    expect(container.querySelector('[data-timeline-dot="text"]')).not.toBeNull()
  })

  it('uses explicit terminal tool status even when a result payload is absent', () => {
    const { container } = render(
      <ThreadHarness
        messages={[
          {
            id: 'a1',
            role: 'assistant',
            content: '',
            toolInvocations: [
              { toolUseId: 't1', name: 'Read', args: { file_path: '/x' }, status: 'done' },
              { toolUseId: 't2', name: 'Bash', args: {}, isError: true, status: 'error' },
            ],
          },
        ]}
      />,
    )
    expect(container.querySelector('[data-timeline-dot="done"]')).not.toBeNull()
    expect(container.querySelector('[data-timeline-dot="error"]')).not.toBeNull()
    expect(container.querySelector('[data-timeline-dot="running"]')).toBeNull()
  })

  it('does not add timeline nodes to user messages', () => {
    const { container } = render(
      <ThreadHarness messages={[{ id: 'u1', role: 'user', content: 'hello' }]} />,
    )
    expect(container.querySelector('[data-preview-role="user"]')).not.toBeNull()
    expect(container.querySelector('[data-timeline-row]')).toBeNull()
  })

  it('shows a tool node but no text node when the answer is empty', () => {
    const { container } = render(
      <ThreadHarness
        messages={[
          {
            id: 'a1',
            role: 'assistant',
            content: '',
            toolInvocations: [
              { toolUseId: 't1', name: 'Read', args: { file_path: '/x' }, status: 'running' },
            ],
          },
        ]}
      />,
    )
    expect(container.querySelector('[data-timeline-dot="running"]')).not.toBeNull()
    expect(container.querySelector('[data-timeline-dot="text"]')).toBeNull()
  })

  it('exposes tool execution states to assistive technology', () => {
    render(
      <ThreadHarness
        messages={[
          {
            id: 'a1',
            role: 'assistant',
            content: '',
            toolInvocations: [
              { toolUseId: 't1', name: 'Read', args: { file_path: '/x' }, status: 'running' },
              { toolUseId: 't2', name: 'Bash', args: {}, status: 'done' },
              { toolUseId: 't3', name: 'Grep', args: {}, isError: true, status: 'error' },
            ],
          },
        ]}
      />,
    )
    expect(
      screen.getByText('Read: workflow.common.running', { selector: '.sr-only' }),
    ).toBeInTheDocument()
    expect(
      screen.getByText('Bash: dataset.newKnowledge.processingTaskState.succeeded', {
        selector: '.sr-only',
      }),
    ).toBeInTheDocument()
    expect(
      screen.getByText('Grep: dataset.newKnowledge.processingTaskState.failed', {
        selector: '.sr-only',
      }),
    ).toBeInTheDocument()
  })
})

describe('PreviewThread composer', () => {
  it('submits with Enter and inserts a newline with Shift+Enter', async () => {
    const user = userEvent.setup()
    const onNew = vi.fn(async (_message: AppendMessage) => {})
    render(<ThreadHarness messages={[]} onNew={onNew} />)

    const input = screen.getByRole('textbox', { name: 'Message' })
    await user.type(input, 'first line{shift>}{enter}{/shift}second line')
    expect(input).toHaveValue('first line\nsecond line')

    await user.keyboard('{Enter}')
    expect(onNew).toHaveBeenCalledTimes(1)
    expect(onNew.mock.calls[0]![0]).toMatchObject({
      content: [{ type: 'text', text: 'first line\nsecond line' }],
    })
  })

  it('uses a stable English placeholder that can be overridden', () => {
    const { rerender } = render(<ThreadHarness messages={[]} />)
    expect(screen.getByRole('textbox', { name: 'Message' })).toHaveAttribute(
      'placeholder',
      'How can I help you today?',
    )

    rerender(<ThreadHarness messages={[]} threadProps={{ inputPlaceholder: 'Ask this agent…' }} />)
    expect(screen.getByRole('textbox', { name: 'Message' })).toHaveAttribute(
      'placeholder',
      'Ask this agent…',
    )
  })

  it('exposes a disabled accessible attachment entry and read-only runtime metadata', () => {
    render(
      <ThreadHarness
        messages={[]}
        threadProps={{
          modelLabel: 'Claude Sonnet 4.5',
          effortLabel: 'High',
          permissionLabel: 'Accept edits',
        }}
      />,
    )

    expect(
      screen.getByRole('button', { name: 'agentV2.agentDetail.configure.preview.attachments.add' }),
    ).toBeDisabled()
    expect(screen.getByText('Claude Sonnet 4.5')).toBeInTheDocument()
    expect(screen.getByText('High')).toBeInTheDocument()
    expect(screen.getByText('Accept edits')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Claude Sonnet 4\.5|Accept edits/ })).toBeNull()
  })

  it('exposes run-pending semantics before the runtime starts', () => {
    render(<ThreadHarness messages={[]} threadProps={{ runPending: true }} />)

    const pending = screen.getByRole('button', { name: 'Starting response' })
    expect(pending).toBeDisabled()
    expect(pending).toHaveAttribute('aria-busy', 'true')
  })

  it('switches the running action from stop to send when a draft is entered', async () => {
    const user = userEvent.setup()
    const onSubmit = vi.fn(async () => {})
    const onStop = vi.fn(async () => {})
    render(<ThreadHarness messages={[]} isRunning threadProps={{ onSubmit, onStop }} />)

    expect(screen.queryByRole('button', { name: 'Send message' })).toBeNull()
    const stop = screen.getByRole('button', { name: 'Stop response' })
    expect(stop).toHaveAttribute('aria-busy', 'false')

    const input = screen.getByRole('textbox', { name: 'Message' })
    await user.type(input, 'next turn')

    expect(screen.queryByRole('button', { name: 'Stop response' })).toBeNull()
    await user.click(screen.getByRole('button', { name: 'Send message' }))
    expect(onSubmit).toHaveBeenCalledWith('next turn')
    expect(onStop).not.toHaveBeenCalled()
  })

  it('keeps the draft when a direct submission fails', async () => {
    const user = userEvent.setup()
    const onSubmit = vi.fn(async () => {
      throw new Error('send failed')
    })
    render(<ThreadHarness messages={[]} threadProps={{ onSubmit }} />)

    const input = screen.getByRole('textbox', { name: 'Message' })
    await user.type(input, 'retry me')
    await user.click(screen.getByRole('button', { name: 'Send message' }))

    await waitFor(() => expect(onSubmit).toHaveBeenCalledWith('retry me'))
    expect(input).toHaveValue('retry me')
  })

  it('disables only the stop action while stopping is pending', () => {
    render(
      <ThreadHarness
        messages={[]}
        isRunning
        threadProps={{ onSubmit: async () => {}, onStop: async () => {}, stopPending: true }}
      />,
    )

    expect(screen.getByRole('button', { name: 'Stopping response' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Stopping response' })).toHaveAttribute(
      'aria-busy',
      'true',
    )
    expect(screen.queryByRole('button', { name: 'Send message' })).toBeNull()
  })

  it('keeps the pending action while the runtime is starting even with a draft', async () => {
    const user = userEvent.setup()
    render(
      <ThreadHarness messages={[]} threadProps={{ runPending: true, onSubmit: async () => {} }} />,
    )

    await user.type(screen.getByRole('textbox', { name: 'Message' }), 'queued turn')

    expect(screen.getByRole('button', { name: 'Starting response' })).toBeDisabled()
    expect(screen.queryByRole('button', { name: 'Send message' })).toBeNull()
  })

  it('disables editing and submitting when the composer is unavailable', async () => {
    const user = userEvent.setup()
    render(<ThreadHarness messages={[]} threadProps={{ inputDisabled: true }} />)

    expect(screen.getByRole('textbox', { name: 'Message' })).toBeDisabled()
    expect(
      screen.getByRole('button', { name: 'agentV2.agentDetail.configure.preview.attachments.add' }),
    ).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Send message' })).toBeDisabled()
    await user.tab()
    expect(screen.getByRole('textbox', { name: 'Message' })).not.toHaveFocus()
  })
})

describe('PreviewThread markdown', () => {
  it('renders thinking from info above the answer', () => {
    render(
      <ThreadHarness
        messages={[
          {
            id: 'a1',
            role: 'assistant',
            content: 'done',
            info: [{ message: { content: [{ type: 'thinking', thinking: 'plan the edit' }] } }],
          },
        ]}
      />,
    )
    expect(screen.getByText('Thought')).toBeInTheDocument()
    const thinking = screen.getByText('plan the edit')
    expect(thinking.closest('details')).not.toHaveAttribute('open')
    expect(screen.queryByText(/\(0\.0s\)/)).toBeNull()
    expect(screen.getByTestId('preview-markdown')).toHaveAttribute('data-content', 'done')
  })

  it('renders assistant text through the Dify Markdown stack', () => {
    render(
      <ThreadHarness messages={[{ id: 'a1', role: 'assistant', content: '# Title\n\n- item' }]} />,
    )
    const md = screen.getByTestId('preview-markdown')
    expect(md).toHaveAttribute('data-content', '# Title\n\n- item')
  })

  it('does not add a copy action for the whole assistant response', () => {
    render(<ThreadHarness messages={[{ id: 'a1', role: 'assistant', content: 'answer' }]} />)
    expect(
      screen.queryByRole('button', {
        name: 'agentV2.agentDetail.configure.preview.actions.copy',
      }),
    ).not.toBeInTheDocument()
  })
})
