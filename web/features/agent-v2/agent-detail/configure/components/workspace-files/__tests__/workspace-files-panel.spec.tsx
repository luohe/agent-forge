import type { WorkspaceTransport } from '../transport'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { WORKSPACE_AUTOSAVE_WAIT, WorkspaceFilesPanel } from '../panel'

const mocks = vi.hoisted(() => ({
  createDirectory: vi.fn(),
  deleteDirectory: vi.fn(),
  deleteFile: vi.fn(),
  fileRefetch: vi.fn(),
  rawRefetch: vi.fn(),
  move: vi.fn(),
  refreshAfterPathChange: vi.fn(),
  refreshWorkspace: vi.fn(),
  rename: vi.fn(),
  toastError: vi.fn(),
  uploadFile: vi.fn(),
  writeFile: vi.fn(),
}))

vi.mock('@langgenius/dify-ui/toast', () => ({
  toast: { error: mocks.toastError, success: vi.fn() },
}))

const fileResponses = new Map<string, object>()
let fileReadError: unknown
const nestedEntry = {
  mtime: 1,
  name: 'nested.md',
  path: 'archive/nested.md',
  revision: 'nested-revision',
  size: 6,
  type: 'file' as const,
}
const entries = [
  {
    mtime: 1,
    name: 'notes.md',
    path: 'notes.md',
    revision: 'notes-revision',
    size: 5,
    type: 'file' as const,
  },
  {
    mtime: 1,
    name: 'report.md',
    path: 'report.md',
    revision: 'report-revision',
    size: 6,
    type: 'file' as const,
  },
  {
    mtime: 1,
    name: 'archive',
    path: 'archive',
    revision: 'archive-revision',
    size: null,
    type: 'directory' as const,
  },
]

vi.mock('../hooks/use-workspace-files', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../hooks/use-workspace-files')>()),
  useWorkspaceFile: (_transport: WorkspaceTransport, path?: string) => ({
    data: path ? fileResponses.get(path) : undefined,
    error: path ? fileReadError : undefined,
    isPending: false,
    refetch: mocks.fileRefetch,
  }),
  useWorkspaceFileRaw: (_transport: WorkspaceTransport, path?: string) => ({
    data: path
      ? { blob: new Blob(['original'], { type: 'text/plain' }), notModified: false }
      : undefined,
    isPending: false,
    refetch: mocks.rawRefetch,
  }),
  useWorkspaceMutations: () => ({
    createDirectory: { isPending: false, mutateAsync: mocks.createDirectory },
    deleteDirectory: { isPending: false, mutateAsync: mocks.deleteDirectory },
    deleteFile: { isPending: false, mutateAsync: mocks.deleteFile },
    move: { isPending: false, mutateAsync: mocks.move },
    refreshAfterPathChange: mocks.refreshAfterPathChange,
    refreshWorkspace: mocks.refreshWorkspace,
    rename: { isPending: false, mutateAsync: mocks.rename },
    uploadFile: { isPending: false, mutateAsync: mocks.uploadFile },
    writeFile: { isPending: false, mutateAsync: mocks.writeFile },
  }),
}))

vi.mock('@monaco-editor/react', () => ({
  default: ({ value, onChange }: { value?: string; onChange?: (value: string) => void }) => (
    <textarea
      aria-label="workspace editor"
      value={value ?? ''}
      onChange={(event) => onChange?.(event.target.value)}
    />
  ),
}))

const transport = {
  cacheIdentity: 'agent-1',
  surface: 'preview',
  listDirectory: vi.fn(async (path: string) => ({
    entries: path === 'archive' ? [nestedEntry] : path ? [] : entries,
    next_cursor: null,
    path,
    truncated: false,
  })),
} as unknown as WorkspaceTransport

function renderPanel(sidebarCollapsed = false) {
  return render(<WorkspaceFilesPanel transport={transport} sidebarCollapsed={sidebarCollapsed} />)
}

async function selectEntry(user: ReturnType<typeof userEvent.setup>, name: string) {
  await user.click(await screen.findByRole('treeitem', { name }))
}

describe('WorkspaceFilesPanel', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    vi.mocked(transport.listDirectory).mockImplementation(async (path: string) => ({
      entries: path === 'archive' ? [nestedEntry] : path ? [] : entries,
      next_cursor: null,
      path,
      truncated: false,
    }))
    fileReadError = undefined
    fileResponses.clear()
    for (const entry of [...entries, nestedEntry]) {
      if (entry.type === 'file') {
        fileResponses.set(entry.path, {
          ...entry,
          binary: false,
          editable: true,
          media_type: 'text/markdown',
          truncated: false,
        })
      }
    }
    mocks.createDirectory.mockResolvedValue({ ...entries[2], name: 'documents', path: 'documents' })
    mocks.deleteDirectory.mockResolvedValue(undefined)
    mocks.deleteFile.mockResolvedValue(undefined)
    mocks.fileRefetch.mockResolvedValue(undefined)
    mocks.refreshAfterPathChange.mockResolvedValue(undefined)
    mocks.refreshWorkspace.mockResolvedValue(undefined)
    mocks.uploadFile.mockResolvedValue(entries[0])
    mocks.writeFile.mockResolvedValue(entries[0])
  })

  it('handles an unavailable initial workspace load without an unhandled rejection', async () => {
    vi.mocked(transport.listDirectory)
      .mockRejectedValueOnce(
        new Response(JSON.stringify({ code: 'app_instance_unavailable' }), {
          status: 409,
          headers: { 'content-type': 'application/json' },
        }),
      )
      .mockResolvedValueOnce({ entries, next_cursor: null, path: '', truncated: false })

    renderPanel()

    expect(
      await screen.findByText('agentV2.agentDetail.configure.workspaceFiles.errorUnavailable'),
    ).toBeInTheDocument()
    await userEvent
      .setup()
      .click(
        screen.getByRole('button', { name: 'agentV2.agentDetail.configure.workspaceFiles.reload' }),
      )
    expect(await screen.findByRole('treeitem', { name: 'report.md' })).toBeInTheDocument()
  })

  it('shows a friendly inline state when the selected file no longer exists', async () => {
    const user = userEvent.setup()
    fileReadError = new Response(JSON.stringify({ code: 'workspace_entry_not_found' }), {
      status: 404,
      headers: { 'content-type': 'application/json' },
    })
    renderPanel()

    await selectEntry(user, 'report.md')

    expect(screen.getByText('agentV2.agentDetail.configure.files.missing')).toBeInTheDocument()
    expect(screen.queryByRole('textbox', { name: 'workspace editor' })).not.toBeInTheDocument()
    vi.mocked(transport.listDirectory).mockResolvedValue({
      entries: entries.filter((entry) => entry.path !== 'report.md'),
      next_cursor: null,
      path: '',
      truncated: false,
    })
    await user.click(
      screen.getAllByRole('button', {
        name: 'agentV2.agentDetail.configure.workspaceFiles.refresh',
      })[1]!,
    )
    expect(mocks.refreshWorkspace).toHaveBeenCalledTimes(1)
    await waitFor(() =>
      expect(screen.queryByRole('treeitem', { name: 'report.md' })).not.toBeInTheDocument(),
    )
    expect(
      screen.queryByText('agentV2.agentDetail.configure.files.missing'),
    ).not.toBeInTheDocument()
  })

  it('hides the file tree sidebar while keeping the file content pane mounted', async () => {
    const user = userEvent.setup()
    const view = renderPanel()

    await selectEntry(user, 'report.md')
    expect(screen.getByRole('tree')).toBeInTheDocument()
    expect(await screen.findByRole('textbox', { name: 'workspace editor' })).toBeInTheDocument()

    view.rerender(<WorkspaceFilesPanel transport={transport} sidebarCollapsed />)

    expect(screen.queryByRole('tree')).not.toBeInTheDocument()
    expect(screen.getByRole('textbox', { name: 'workspace editor' })).toBeInTheDocument()
  })

  it('creates files inline and automatically saves edited content', async () => {
    const user = userEvent.setup()
    renderPanel()
    fireEvent.click(
      screen.getByRole('tree', { name: 'agentV2.agentDetail.configure.workspaceFiles.treeLabel' }),
    )

    await user.click(
      screen.getByRole('button', { name: 'agentV2.agentDetail.configure.workspaceFiles.newFile' }),
    )
    const nameInput = screen.getByRole('textbox', {
      name: 'agentV2.agentDetail.configure.workspaceFiles.newFile',
    })
    await user.type(nameInput, 'draft.md{Enter}')

    await waitFor(() =>
      expect(mocks.writeFile).toHaveBeenCalledWith({
        path: 'draft.md',
        content: '',
        create_only: true,
      }),
    )

    await selectEntry(user, 'report.md')
    await user.clear(await screen.findByRole('textbox', { name: 'workspace editor' }))
    await user.type(screen.getByRole('textbox', { name: 'workspace editor' }), 'updated')
    await new Promise((resolve) => setTimeout(resolve, WORKSPACE_AUTOSAVE_WAIT + 100))

    await waitFor(() =>
      expect(mocks.writeFile).toHaveBeenLastCalledWith({
        path: 'report.md',
        content: 'updated',
        expected_revision: 'report-revision',
      }),
    )
  })

  it('keeps the open file in the editor when a directory is selected', async () => {
    const user = userEvent.setup()
    renderPanel()

    await selectEntry(user, 'report.md')
    expect(await screen.findByRole('textbox', { name: 'workspace editor' })).toBeInTheDocument()
    expect(screen.getAllByText('report.md')).toHaveLength(2)

    await selectEntry(user, 'archive')

    expect(screen.getByRole('textbox', { name: 'workspace editor' })).toBeInTheDocument()
    expect(screen.getAllByText('report.md')).toHaveLength(2)
  })

  it('creates directories below the focused folder without opening a dialog', async () => {
    const user = userEvent.setup()
    renderPanel()

    await selectEntry(user, 'archive')
    await user.click(
      screen.getByRole('button', {
        name: 'agentV2.agentDetail.configure.workspaceFiles.newDirectory',
      }),
    )
    await user.type(
      screen.getByRole('textbox', {
        name: 'agentV2.agentDetail.configure.workspaceFiles.newDirectory',
      }),
      'documents{Enter}',
    )

    await waitFor(() =>
      expect(mocks.createDirectory).toHaveBeenCalledWith({ path: 'archive/documents' }),
    )
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('keeps a dirty draft behind an inline discard prompt', async () => {
    const user = userEvent.setup()
    renderPanel()

    await selectEntry(user, 'report.md')
    await user.clear(await screen.findByRole('textbox', { name: 'workspace editor' }))
    await user.type(screen.getByRole('textbox', { name: 'workspace editor' }), 'unsaved')
    await selectEntry(user, 'notes.md')

    expect(
      screen.getByText('agentV2.agentDetail.configure.workspaceFiles.discardChanges'),
    ).toBeInTheDocument()
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
    expect(screen.getByRole('textbox', { name: 'workspace editor' })).toHaveValue('unsaved')
  })

  it('clears tree selection from blank space without closing the editor', async () => {
    const user = userEvent.setup()
    renderPanel()

    await selectEntry(user, 'report.md')
    const tree = screen.getByRole('tree', {
      name: 'agentV2.agentDetail.configure.workspaceFiles.treeLabel',
    })
    const reportItem = screen.getByRole('treeitem', { name: 'report.md' })
    expect(reportItem).toHaveAttribute('aria-selected', 'true')
    expect(reportItem).toHaveAttribute('data-selected', 'true')

    fireEvent.click(tree)

    expect(reportItem).toHaveAttribute('aria-selected', 'false')
    expect(reportItem).not.toHaveAttribute('data-selected')
    expect(screen.getByRole('textbox', { name: 'workspace editor' })).toBeInTheDocument()
  })

  it('reloads the root with the tree data loader refresh method', async () => {
    const user = userEvent.setup()
    renderPanel()

    expect(await screen.findByRole('treeitem', { name: 'archive' })).toBeInTheDocument()
    vi.mocked(transport.listDirectory).mockClear()
    vi.mocked(transport.listDirectory).mockResolvedValue({
      entries: entries.filter((entry) => entry.path !== 'archive'),
      next_cursor: null,
      path: '',
      truncated: false,
    })

    await user.click(
      screen.getByRole('button', { name: 'agentV2.agentDetail.configure.workspaceFiles.refresh' }),
    )

    await waitFor(() =>
      expect(screen.queryByRole('treeitem', { name: 'archive' })).not.toBeInTheDocument(),
    )
    expect(transport.listDirectory).toHaveBeenCalledWith('', expect.anything())
  })

  it('confirms a directory deletion before sending one recursive request', async () => {
    const user = userEvent.setup()
    renderPanel()

    const directory = await screen.findByRole('treeitem', { name: 'archive' })
    fireEvent.contextMenu(directory)
    await user.click(
      await screen.findByRole('menuitem', {
        name: 'agentV2.agentDetail.configure.workspaceFiles.delete',
      }),
    )

    expect(
      await screen.findByText((content) =>
        content.startsWith('agentV2.agentDetail.configure.workspaceFiles.deleteRecursiveConfirm'),
      ),
    ).toBeInTheDocument()
    expect(mocks.deleteDirectory).not.toHaveBeenCalled()
    vi.mocked(transport.listDirectory).mockImplementation(async (path: string) => ({
      entries: path ? [] : entries.filter((entry) => entry.path !== 'archive'),
      next_cursor: null,
      path,
      truncated: false,
    }))

    await user.click(
      screen.getByRole('button', { name: 'agentV2.agentDetail.configure.workspaceFiles.delete' }),
    )
    await waitFor(() =>
      expect(mocks.deleteDirectory).toHaveBeenCalledWith({ path: 'archive', recursive: true }),
    )
    expect(mocks.deleteDirectory).toHaveBeenCalledTimes(1)
    expect(screen.queryByRole('treeitem', { name: 'archive' })).not.toBeInTheDocument()
    expect(mocks.toastError).not.toHaveBeenCalled()
  })

  it('clears an open descendant file after deleting its directory', async () => {
    const user = userEvent.setup()
    renderPanel()

    await user.click(await screen.findByRole('treeitem', { name: 'archive' }))
    await selectEntry(user, 'nested.md')
    expect(await screen.findByRole('textbox', { name: 'workspace editor' })).toBeInTheDocument()

    const directory = screen.getByRole('treeitem', { name: 'archive' })
    fireEvent.contextMenu(directory)
    await user.click(
      await screen.findByRole('menuitem', {
        name: 'agentV2.agentDetail.configure.workspaceFiles.delete',
      }),
    )
    await user.click(
      screen.getByRole('button', { name: 'agentV2.agentDetail.configure.workspaceFiles.delete' }),
    )

    await waitFor(() => expect(mocks.deleteDirectory).toHaveBeenCalled())
    expect(screen.queryByRole('textbox', { name: 'workspace editor' })).not.toBeInTheDocument()
    expect(
      screen.getByText('agentV2.agentDetail.configure.workspaceFiles.noSelection'),
    ).toBeInTheDocument()
  })

  it('removes an already missing file from the tree with one friendly error', async () => {
    const user = userEvent.setup()
    mocks.deleteFile.mockRejectedValueOnce(
      new Response(JSON.stringify({ code: 'workspace_entry_not_found' }), {
        status: 404,
        headers: { 'content-type': 'application/json' },
      }),
    )
    vi.mocked(transport.listDirectory)
      .mockResolvedValueOnce({ entries, next_cursor: null, path: '', truncated: false })
      .mockResolvedValue({
        entries: entries.filter((entry) => entry.path !== 'notes.md'),
        next_cursor: null,
        path: '',
        truncated: false,
      })
    renderPanel()

    const file = await screen.findByRole('treeitem', { name: 'notes.md' })
    fireEvent.contextMenu(file)
    await user.click(
      await screen.findByRole('menuitem', {
        name: 'agentV2.agentDetail.configure.workspaceFiles.delete',
      }),
    )
    await user.click(
      screen.getByRole('button', { name: 'agentV2.agentDetail.configure.workspaceFiles.delete' }),
    )

    await waitFor(() =>
      expect(screen.queryByRole('treeitem', { name: 'notes.md' })).not.toBeInTheDocument(),
    )
    expect(mocks.toastError).toHaveBeenCalledTimes(1)
    expect(mocks.toastError).toHaveBeenCalledWith('agentV2.agentDetail.configure.files.missing')
  })

  it('still reports ordinary file deletion failures', async () => {
    const user = userEvent.setup()
    mocks.deleteFile.mockRejectedValueOnce(new Error('delete failed'))
    renderPanel()

    const file = await screen.findByRole('treeitem', { name: 'notes.md' })
    fireEvent.contextMenu(file)
    await user.click(
      await screen.findByRole('menuitem', {
        name: 'agentV2.agentDetail.configure.workspaceFiles.delete',
      }),
    )
    await user.click(
      screen.getByRole('button', { name: 'agentV2.agentDetail.configure.workspaceFiles.delete' }),
    )

    await waitFor(() =>
      expect(mocks.toastError).toHaveBeenCalledWith(
        'agentV2.agentDetail.configure.workspaceFiles.operationFailed',
      ),
    )
  })

  it('uploads files from the Explorer toolbar', async () => {
    const user = userEvent.setup()
    renderPanel()
    const file = new File(['hello'], 'hello.txt', { type: 'text/plain' })

    await user.click(
      screen.getByRole('button', { name: 'agentV2.agentDetail.configure.workspaceFiles.upload' }),
    )
    const input = document.querySelector('input[type="file"]') as HTMLInputElement
    fireEvent.change(input, { target: { files: [file] } })

    await waitFor(() => expect(mocks.uploadFile).toHaveBeenCalledWith({ file, parentPath: '' }))
  })

  it('shows a too-large notice instead of the editor for a truncated file', async () => {
    fileResponses.set('report.md', {
      ...entries[1],
      binary: false,
      editable: false,
      media_type: 'text/markdown',
      truncated: true,
    })
    const user = userEvent.setup()
    renderPanel()

    await selectEntry(user, 'report.md')

    expect(
      screen.getByText('agentV2.agentDetail.configure.workspaceFiles.tooLargeToEdit'),
    ).toBeInTheDocument()
    expect(screen.queryByRole('textbox', { name: 'workspace editor' })).not.toBeInTheDocument()
  })
})
