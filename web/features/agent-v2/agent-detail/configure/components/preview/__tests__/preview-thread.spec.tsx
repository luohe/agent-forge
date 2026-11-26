import type { AppendMessage } from '@assistant-ui/react'
import type { PreviewChatMessage } from '../hooks/use-agent-session'
import type { PreviewThreadProps } from '../preview-thread'
import { AssistantRuntimeProvider, useExternalStoreRuntime } from '@assistant-ui/react'
import { createEvent, fireEvent, render, screen, waitFor } from '@testing-library/react'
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
const { copyMock, downloadBlobMock, toastErrorMock } = vi.hoisted(() => ({
  copyMock: vi.fn(),
  downloadBlobMock: vi.fn(),
  toastErrorMock: vi.fn(),
}))
vi.mock('copy-to-clipboard', () => ({ default: (text: string) => copyMock(text) }))
vi.mock('@/utils/download', () => ({ downloadBlob: downloadBlobMock }))
vi.mock('@langgenius/dify-ui/toast', () => ({
  toast: { success: vi.fn(), error: toastErrorMock },
}))

// Mount PreviewThread against a read-only ExternalStoreRuntime seeded with a
// fixed message list, so we assert what the tool-call parts render — the same
// runtime wiring the preview panel uses, minus the live SSE hook.
function paste(
  target: HTMLElement,
  {
    files = [],
    itemFiles = files,
    text = '',
  }: { files?: File[]; itemFiles?: File[]; text?: string },
) {
  const event = createEvent.paste(target, {
    bubbles: true,
    cancelable: true,
    clipboardData: {
      files,
      items: itemFiles.map((file) => ({
        kind: 'file',
        type: file.type,
        getAsFile: () => file,
      })),
      getData: (type: string) => (type === 'text/plain' ? text : ''),
    },
  })
  fireEvent(target, event)
  return event
}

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

describe('PreviewThread attachment rendering', () => {
  beforeEach(() => {
    downloadBlobMock.mockClear()
    toastErrorMock.mockClear()
  })

  it('renders a user attachment through a user-compatible message part', () => {
    render(
      <ThreadHarness
        messages={[
          {
            id: 'u1',
            role: 'user',
            content: 'see attachment',
            attachments: [
              {
                blockIndex: 1,
                kind: 'document',
                name: 'notes.txt',
                mediaType: 'text/plain',
                size: 42,
                width: null,
                height: null,
                previewable: false,
                downloadable: true,
              },
            ],
          },
        ]}
      />,
    )

    expect(screen.getByRole('button', { name: 'notes.txt' })).toBeInTheDocument()
    expect(screen.getByText('see attachment')).toBeInTheDocument()
  })

  it('downloads a committed file from its server message and non-contiguous block index', async () => {
    const user = userEvent.setup()
    const content = new Blob(['notes'])
    const getAttachmentContent = vi.fn(async () => content)
    render(
      <ThreadHarness
        messages={[
          {
            id: 'committed-user-uuid',
            role: 'user',
            content: 'download it',
            attachments: [
              {
                blockIndex: 4,
                kind: 'document',
                name: 'notes.txt',
                originalName: 'original-notes.txt',
                mediaType: 'text/plain',
                size: 5,
                width: null,
                height: null,
                previewable: false,
                downloadable: true,
              },
            ],
          },
        ]}
        threadProps={{
          sessionId: 'session-1',
          transport: { getAttachmentContent } as unknown as PreviewThreadProps['transport'],
        }}
      />,
    )

    await user.click(screen.getByRole('button', { name: 'notes.txt' }))
    await waitFor(() =>
      expect(getAttachmentContent).toHaveBeenCalledWith(
        { sessionId: 'session-1', messageId: 'committed-user-uuid', blockIndex: 4 },
        true,
      ),
    )
    expect(downloadBlobMock).toHaveBeenCalledWith({ data: content, fileName: 'original-notes.txt' })
  })

  it('loads a committed image from the server once across parent rerenders', async () => {
    const user = userEvent.setup()
    const createObjectURL = vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:dialog')
    const revokeObjectURL = vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {})
    const getAttachmentContent = vi.fn(async () => new Blob(['image'], { type: 'image/png' }))
    const messages: PreviewChatMessage[] = [
      {
        id: 'committed-user-uuid',
        role: 'user',
        content: '',
        attachments: [
          {
            blockIndex: 0,
            kind: 'image',
            name: 'photo.png',
            mediaType: 'image/png',
            size: 5,
            width: 1,
            height: 1,
            previewable: true,
            downloadable: true,
            localUrl: 'blob:stale-local-url',
          },
        ],
      },
    ]
    const props = {
      sessionId: 'session-1',
      transport: { getAttachmentContent } as unknown as PreviewThreadProps['transport'],
    }
    const view = render(<ThreadHarness messages={messages} threadProps={props} />)

    await user.click(screen.getByRole('button', { name: 'photo.png' }))
    await screen.findByRole('img', { name: 'photo.png' })
    expect(getAttachmentContent).toHaveBeenCalledWith({
      sessionId: 'session-1',
      messageId: 'committed-user-uuid',
      blockIndex: 0,
    })

    view.rerender(<ThreadHarness messages={messages} threadProps={props} />)
    expect(getAttachmentContent).toHaveBeenCalledOnce()
    view.unmount()
    expect(revokeObjectURL).toHaveBeenCalledOnce()
    createObjectURL.mockRestore()
    revokeObjectURL.mockRestore()
  })

  it('shows feedback instead of silently ignoring an unavailable attachment', async () => {
    const user = userEvent.setup()
    render(
      <ThreadHarness
        messages={[
          {
            id: 'optimistic-id',
            role: 'user',
            content: '',
            attachments: [
              {
                kind: 'document',
                name: 'missing.txt',
                mediaType: 'text/plain',
                size: 1,
                width: null,
                height: null,
                previewable: false,
                downloadable: false,
              },
            ],
          },
        ]}
      />,
    )

    await user.click(screen.getByRole('button', { name: 'missing.txt' }))
    expect(toastErrorMock).toHaveBeenCalledWith('agentV2.agentDetail.access.actionUnavailable')
  })
})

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

describe('PreviewThread Edit diff rendering', () => {
  const originalMatchMedia = window.matchMedia

  beforeEach(() => {
    Object.defineProperty(window, 'matchMedia', {
      configurable: true,
      value: vi.fn().mockImplementation((query: string) => ({
        matches: query === '(min-width: 1000px)',
        media: query,
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
      })),
    })
  })

  afterEach(() => {
    Object.defineProperty(window, 'matchMedia', { configurable: true, value: originalMatchMedia })
  })

  const editInvocation = {
    toolUseId: 'edit-1',
    name: 'Edit',
    args: {
      file_path: '/app-data/workspace/src/example.ts',
      old_string: 'const answer = 41\n',
      new_string: 'const answer = 42\nconsole.log(answer)\n',
    },
    result: 'updated',
    isError: false,
    status: 'done' as const,
  }

  it('renders a dedicated Edit preview with path and change statistics', () => {
    render(
      <ThreadHarness
        messages={[{ id: 'a1', role: 'assistant', content: '', toolInvocations: [editInvocation] }]}
      />,
    )

    const diff = screen.getByTestId('preview-edit-diff')
    expect(diff).toHaveTextContent('/app-data/workspace/src/example.ts')
    expect(diff).toHaveTextContent('+2')
    expect(diff).toHaveTextContent('-1')
    expect(screen.queryByText('IN')).not.toBeInTheDocument()
  })

  it.each(['Enter', ' '])(
    'opens the complete diff with %s and restores focus on close',
    async (key) => {
      const user = userEvent.setup()
      render(
        <ThreadHarness
          messages={[
            { id: 'a1', role: 'assistant', content: '', toolInvocations: [editInvocation] },
          ]}
        />,
      )
      const trigger = screen.getByRole('button', {
        name: 'agentV2.agentDetail.configure.preview.editDiff.open:{"path":"/app-data/workspace/src/example.ts"}',
      })
      trigger.focus()
      await user.keyboard(key === ' ' ? '{Space}' : `{${key}}`)

      expect(screen.getByRole('dialog')).toHaveTextContent('console.log(answer)')
      expect(screen.getAllByTestId('edit-diff-content')).toHaveLength(1)
      await user.keyboard('{Escape}')
      expect(trigger).toHaveFocus()
    },
  )

  it('opens from a click but not while code text is selected', async () => {
    const user = userEvent.setup()
    const selection = vi.spyOn(globalThis, 'getSelection')
    render(
      <ThreadHarness
        messages={[{ id: 'a1', role: 'assistant', content: '', toolInvocations: [editInvocation] }]}
      />,
    )
    const trigger = screen.getByRole('button', {
      name: 'agentV2.agentDetail.configure.preview.editDiff.open:{"path":"/app-data/workspace/src/example.ts"}',
    })

    selection.mockReturnValue({ isCollapsed: false } as Selection)
    await user.click(trigger)
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    selection.mockReturnValue({ isCollapsed: true } as Selection)
    await user.click(trigger)
    expect(screen.getByRole('dialog')).toHaveTextContent('const answer = 41')
    selection.mockRestore()
  })

  it.each([
    ['running', undefined, false],
    ['error', 'replacement text not found', true],
  ] as const)('keeps %s Edit calls on the existing tool card', (status, result, isError) => {
    const { container } = render(
      <ThreadHarness
        messages={[
          {
            id: 'a1',
            role: 'assistant',
            content: '',
            toolInvocations: [{ ...editInvocation, status, result, isError }],
          },
        ]}
      />,
    )

    expect(container.querySelector(`[data-timeline-dot="${status}"]`)).not.toBeNull()
    expect(screen.queryByTestId('preview-edit-diff')).not.toBeInTheDocument()
    expect(screen.getByTestId('preview-tool-call')).toHaveTextContent('Edit')
  })

  it('renders a deletion diff for an exact completed Edit', () => {
    render(
      <ThreadHarness
        messages={[
          {
            id: 'a1',
            role: 'assistant',
            content: '',
            toolInvocations: [
              {
                ...editInvocation,
                args: {
                  file_path: '/app-data/workspace/src/example.ts',
                  old_string: 'const obsolete = true\n',
                  new_string: '',
                },
              },
            ],
          },
        ]}
      />,
    )

    const diff = screen.getByTestId('preview-edit-diff')
    expect(diff).toHaveTextContent('+0')
    expect(diff).toHaveTextContent('-1')
  })

  it('shows a truthful large-edit fallback with sizes and original tool content', () => {
    render(
      <ThreadHarness
        messages={[
          {
            id: 'a1',
            role: 'assistant',
            content: '',
            toolInvocations: [
              {
                ...editInvocation,
                args: {
                  file_path: '/app-data/workspace/src/large.ts',
                  old_string: 'old\n'.repeat(10_001),
                  new_string: 'new\n'.repeat(10_001),
                },
                result: 'large file updated',
              },
            ],
          },
        ]}
      />,
    )

    expect(screen.getByRole('status')).toHaveTextContent(
      'agentV2.agentDetail.configure.preview.editDiff.tooLarge',
    )
    expect(screen.getByText('/app-data/workspace/src/large.ts')).toBeInTheDocument()
    expect(screen.getByRole('status')).toHaveTextContent('large file updated')
    expect(screen.queryByTestId('edit-diff-content')).not.toBeInTheDocument()
  })

  it('falls back to the existing tool card for invalid arguments', () => {
    render(
      <ThreadHarness
        messages={[
          {
            id: 'a1',
            role: 'assistant',
            content: '',
            toolInvocations: [
              {
                ...editInvocation,
                args: { file_path: '/app-data/workspace/src/example.ts' },
              },
            ],
          },
        ]}
      />,
    )

    expect(screen.queryByTestId('preview-edit-diff')).not.toBeInTheDocument()
    expect(screen.getByTestId('preview-tool-call')).toHaveTextContent('Edit')
  })

  it('falls back for replace_all without presenting a misleading exact diff', () => {
    render(
      <ThreadHarness
        messages={[
          {
            id: 'a1',
            role: 'assistant',
            content: '',
            toolInvocations: [
              {
                ...editInvocation,
                args: { ...editInvocation.args, replace_all: true },
              },
            ],
          },
        ]}
      />,
    )

    expect(screen.queryByTestId('preview-edit-diff')).not.toBeInTheDocument()
    expect(screen.getByTestId('preview-tool-call')).toHaveTextContent('replace_all')
  })

  it('renders replace_all from a valid structured patch with real line numbers', () => {
    render(
      <ThreadHarness
        messages={[
          {
            id: 'a1',
            role: 'assistant',
            content: '',
            toolInvocations: [
              {
                ...editInvocation,
                args: { ...editInvocation.args, replace_all: true },
                structuredResult: {
                  kind: 'edit_patch',
                  version: 1,
                  file_path: '/app-data/workspace/src/example.ts',
                  hunks: [
                    {
                      old_start: 79,
                      old_lines: 1,
                      new_start: 82,
                      new_lines: 1,
                      lines: ['-before', '+after'],
                    },
                  ],
                  truncated: false,
                },
              },
            ],
          },
        ]}
      />,
    )

    expect(screen.getByTestId('preview-edit-diff')).toBeInTheDocument()
    expect(screen.getByTestId('edit-diff-content')).toHaveTextContent('79')
    expect(screen.getByTestId('edit-diff-content')).toHaveTextContent('82')
  })

  it('falls back when isError is true even if preview status is done', () => {
    render(
      <ThreadHarness
        messages={[
          {
            id: 'a1',
            role: 'assistant',
            content: '',
            toolInvocations: [
              {
                toolUseId: 'edit-error',
                name: 'Edit',
                args: editInvocation.args,
                result: 'replacement text not found',
                isError: true,
                status: 'done',
              },
            ],
          },
        ]}
      />,
    )

    expect(screen.queryByTestId('preview-edit-diff')).not.toBeInTheDocument()
    expect(screen.getByTestId('preview-tool-call')).toHaveAttribute('data-error', 'true')
    expect(screen.getByText('replacement text not found')).toBeInTheDocument()
  })

  it.each(['Write', 'NotebookEdit', 'mcp__server__Edit'])(
    'does not route %s through the dedicated Edit renderer',
    (name) => {
      render(
        <ThreadHarness
          messages={[
            {
              id: 'a1',
              role: 'assistant',
              content: '',
              toolInvocations: [{ ...editInvocation, toolUseId: name, name }],
            },
          ]}
        />,
      )

      expect(screen.queryByTestId('preview-edit-diff')).not.toBeInTheDocument()
      expect(screen.getByTestId('preview-tool-call')).toHaveTextContent(name)
    },
  )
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
  it('shows the executing indicator and stop action for a user turn that has not answered yet', () => {
    render(
      <ThreadHarness
        messages={[
          { id: 'u1', role: 'user', content: '{"msg":"proxy-retest"}' },
          { id: 'a1', role: 'assistant', content: '', status: 'streaming' },
        ]}
        isRunning
        threadProps={{ onStop: async () => {} }}
      />,
    )

    expect(screen.getByRole('status')).toHaveTextContent(
      'agentV2.agentDetail.configure.preview.germinating',
    )
    expect(screen.getByRole('button', { name: 'Stop response' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Send message' })).toBeNull()
  })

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

  it('keeps the waiting animation while the run is still in flight even after prose has finished', () => {
    render(
      <ThreadHarness
        messages={[
          {
            id: 'a1',
            role: 'assistant',
            content: 'here is the answer',
            toolInvocations: [
              { toolUseId: 't1', name: 'Read', args: { file_path: '/x' }, status: 'running' },
            ],
          },
        ]}
        isRunning
      />,
    )

    expect(screen.getByRole('status')).toHaveTextContent(
      'agentV2.agentDetail.configure.preview.germinating',
    )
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
  it('adds a pasted screenshot with a recognizable name and prevents default paste', () => {
    const onAddAttachments = vi.fn()
    render(<ThreadHarness messages={[]} threadProps={{ onAddAttachments }} />)
    const screenshot = new File(['png'], '', { type: 'image/png', lastModified: 1234 })

    const event = paste(screen.getByRole('textbox', { name: 'Message' }), { files: [screenshot] })

    expect(event.defaultPrevented).toBe(true)
    expect(onAddAttachments).toHaveBeenCalledOnce()
    const [file] = onAddAttachments.mock.calls[0]![0]
    expect(file).toBeInstanceOf(File)
    expect(file).not.toBe(screenshot)
    expect(file).toMatchObject({
      name: 'pasted-image-1234-1.png',
      type: 'image/png',
      lastModified: 1234,
      size: screenshot.size,
    })
  })

  it('adds multiple supported images from clipboard items', () => {
    const onAddAttachments = vi.fn()
    render(<ThreadHarness messages={[]} threadProps={{ onAddAttachments }} />)
    const png = new File(['png'], 'chart.png', { type: 'image/png' })
    const webp = new File(['webp'], 'photo.webp', { type: 'image/webp' })

    paste(screen.getByRole('textbox', { name: 'Message' }), {
      files: [png, webp],
      itemFiles: [png, webp],
    })

    expect(onAddAttachments).toHaveBeenCalledWith([png, webp])
  })

  it('adds an image only once when clipboard items and files overlap, without pasting text', () => {
    const onAddAttachments = vi.fn()
    render(<ThreadHarness messages={[]} threadProps={{ onAddAttachments }} />)
    const itemImage = new File(['image'], '', { type: 'image/gif', lastModified: 1234 })
    const fileImage = new File(['image'], 'screenshot.gif', {
      type: 'image/gif',
      lastModified: 1735689600000,
    })
    const input = screen.getByRole('textbox', { name: 'Message' })

    const event = paste(input, {
      files: [fileImage],
      itemFiles: [itemImage],
      text: 'clipboard text',
    })

    expect(event.defaultPrevented).toBe(true)
    expect(onAddAttachments).toHaveBeenCalledOnce()
    const [image] = onAddAttachments.mock.calls[0]![0]
    expect(image).toMatchObject({
      name: 'pasted-image-1234-1.gif',
      type: 'image/gif',
      size: itemImage.size,
    })
    expect(input).toHaveValue('')
  })

  it('keeps default paste behavior for text and unsupported files', () => {
    const onAddAttachments = vi.fn()
    render(<ThreadHarness messages={[]} threadProps={{ onAddAttachments }} />)
    const input = screen.getByRole('textbox', { name: 'Message' })

    const textEvent = paste(input, { text: 'plain text', itemFiles: [] })
    const unsupportedEvent = paste(input, {
      files: [new File(['svg'], 'vector.svg', { type: 'image/svg+xml' })],
    })

    expect(textEvent.defaultPrevented).toBe(false)
    expect(unsupportedEvent.defaultPrevented).toBe(false)
    expect(onAddAttachments).not.toHaveBeenCalled()
  })

  it('does not process pasted images when input is disabled or attachment handling is absent', () => {
    const image = new File(['png'], 'shot.png', { type: 'image/png' })
    const onAddAttachments = vi.fn()
    const { rerender } = render(
      <ThreadHarness messages={[]} threadProps={{ inputDisabled: true, onAddAttachments }} />,
    )

    const disabledEvent = paste(screen.getByRole('textbox', { name: 'Message' }), {
      files: [image],
    })
    expect(disabledEvent.defaultPrevented).toBe(false)
    expect(onAddAttachments).not.toHaveBeenCalled()

    rerender(<ThreadHarness messages={[]} />)
    const absentHandlerEvent = paste(screen.getByRole('textbox', { name: 'Message' }), {
      files: [image],
    })
    expect(absentHandlerEvent.defaultPrevented).toBe(false)
  })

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
