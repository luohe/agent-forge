import type { PreviewChatMessage } from '../hooks/use-agent-session'
import { AssistantRuntimeProvider, useExternalStoreRuntime } from '@assistant-ui/react'
import { fireEvent, render, screen } from '@testing-library/react'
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
function ThreadHarness({ messages }: { messages: PreviewChatMessage[] }) {
  const runtime = useExternalStoreRuntime({
    messages,
    isRunning: false,
    onNew: async () => {},
    convertMessage: toThreadMessageLike,
  })
  return (
    <AssistantRuntimeProvider runtime={runtime}>
      <PreviewThread />
    </AssistantRuntimeProvider>
  )
}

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

  it('shows only an IN pane while running (no OUT until a result arrives)', () => {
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
    expect(screen.getByText('IN')).toBeInTheDocument()
    expect(screen.queryByText('OUT')).not.toBeInTheDocument()
  })

  it('renders IN and OUT panes once the tool call completes', () => {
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
    expect(screen.getByText('IN')).toBeInTheDocument()
    expect(screen.getByText('OUT')).toBeInTheDocument()
    expect(screen.getByText('file body')).toBeInTheDocument()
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

  it('copies the OUT pane text when its copy tool is clicked', () => {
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
                name: 'Read',
                args: { file_path: '/x' },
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
    fireEvent.click(copyButton)
    expect(copyMock).toHaveBeenCalledWith('file body')
  })

  it('opens a dialog with the full pane content when expand is clicked', () => {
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
                name: 'Read',
                args: { file_path: '/x' },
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
    fireEvent.click(expandButton)
    expect(screen.getByRole('dialog')).toBeInTheDocument()
    expect(screen.getAllByText('the full result body').length).toBeGreaterThan(1)
  })
})

describe('PreviewThread markdown + actions', () => {
  it('renders assistant text through the Dify Markdown stack', () => {
    render(
      <ThreadHarness messages={[{ id: 'a1', role: 'assistant', content: '# Title\n\n- item' }]} />,
    )
    const md = screen.getByTestId('preview-markdown')
    expect(md).toHaveAttribute('data-content', '# Title\n\n- item')
  })

  it('offers a copy action on an assistant message', () => {
    render(<ThreadHarness messages={[{ id: 'a1', role: 'assistant', content: 'copy me' }]} />)
    expect(
      screen.getByRole('button', {
        name: 'agentV2.agentDetail.configure.preview.actions.copy',
      }),
    ).toBeInTheDocument()
  })

  it('keeps the copy action mounted on a non-last assistant message (no hover-jitter)', () => {
    // Regression: with autohide="not-last" the action bar unmounts (height 0)
    // for every non-last message and remounts on hover, growing the message and
    // shifting content below it. Keeping it always mounted (opacity-only toggle)
    // reserves the height, so both assistant messages expose a copy button.
    render(
      <ThreadHarness
        messages={[
          { id: 'a1', role: 'assistant', content: 'first' },
          { id: 'a2', role: 'assistant', content: 'second' },
        ]}
      />,
    )
    expect(
      screen.getAllByRole('button', {
        name: 'agentV2.agentDetail.configure.preview.actions.copy',
      }),
    ).toHaveLength(2)
  })
})
