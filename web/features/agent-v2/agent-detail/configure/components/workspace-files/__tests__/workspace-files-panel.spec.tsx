import type { WorkspaceTransport } from '../transport'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { WorkspaceFilesPanel } from '../panel'

const mocks = vi.hoisted(() => ({
  createDirectory: vi.fn(),
  deleteDirectory: vi.fn(),
  deleteFile: vi.fn(),
  directoryRefetch: vi.fn(),
  fileRefetch: vi.fn(),
  rawRefetch: vi.fn(),
  move: vi.fn(),
  refreshAfterPathChange: vi.fn(),
  rename: vi.fn(),
  writeFile: vi.fn(),
}))

const fileResponses = new Map<string, object>()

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

vi.mock('../hooks/use-workspace-files', () => ({
  getWorkspaceParentPath: (path: string) => path.split('/').slice(0, -1).join('/'),
  isValidWorkspaceDirectoryPath: (path: string) =>
    path === '' || path.split('/').every((name) => !!name && name !== '.' && name !== '..'),
  isValidWorkspaceName: (name: string) =>
    !!name && name !== '.' && name !== '..' && !/[\\/\0]/.test(name),
  joinWorkspacePath: (parent: string, name: string) => (parent ? `${parent}/${name}` : name),
  useWorkspaceDirectories: () => [],
  useWorkspaceDirectory: () => ({
    data: { entries, path: '', next_cursor: null, truncated: false },
    isPending: false,
    refetch: mocks.directoryRefetch,
  }),
  useWorkspaceFile: (_transport: WorkspaceTransport, path?: string) => ({
    data: path ? fileResponses.get(path) : undefined,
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
    createDirectory: { mutateAsync: mocks.createDirectory },
    deleteDirectory: { mutateAsync: mocks.deleteDirectory },
    deleteFile: { mutateAsync: mocks.deleteFile },
    move: { mutateAsync: mocks.move },
    refreshAfterPathChange: mocks.refreshAfterPathChange,
    rename: { mutateAsync: mocks.rename },
    writeFile: { mutateAsync: mocks.writeFile },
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
} as WorkspaceTransport

function renderPanel() {
  return render(<WorkspaceFilesPanel transport={transport} />)
}

async function selectEntry(user: ReturnType<typeof userEvent.setup>, name: string) {
  await user.click(await screen.findByText(name))
}

async function submitInputDialog(user: ReturnType<typeof userEvent.setup>, value: string) {
  const dialog = await screen.findByRole('dialog', { name: /workspaceFiles\./ })
  const input = within(dialog).getByRole('textbox')
  await user.clear(input)
  await user.type(input, value)
  await user.click(within(dialog).getByRole('button', { name: 'common.operation.confirm' }))
}

async function confirmAlert(user: ReturnType<typeof userEvent.setup>) {
  const alert = await screen.findByRole('alertdialog')
  await user.click(within(alert).getByRole('button', { name: 'common.operation.confirm' }))
}

describe('WorkspaceFilesPanel', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    fileResponses.clear()
    for (const entry of entries) {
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
    mocks.createDirectory.mockResolvedValue({ ...entries[2] })
    mocks.deleteDirectory.mockResolvedValue({ deleted: true })
    mocks.deleteFile.mockResolvedValue({ deleted: true })
    mocks.fileRefetch.mockResolvedValue(undefined)
    mocks.move.mockResolvedValue({ ...entries[0], path: 'archive/notes.md' })
    mocks.refreshAfterPathChange.mockResolvedValue(undefined)
    mocks.rename.mockResolvedValue({ ...entries[0], name: 'renamed.md', path: 'renamed.md' })
    mocks.writeFile.mockResolvedValue({ ...entries[0] })
  })

  it('creates a file and saves edited file content', async () => {
    const user = userEvent.setup()
    renderPanel()

    await user.click(
      screen.getByRole('button', {
        name: 'agentV2.agentDetail.configure.workspaceFiles.newFile',
      }),
    )
    await submitInputDialog(user, 'draft.md')

    expect(mocks.writeFile).toHaveBeenCalledWith({
      path: 'draft.md',
      content: '',
      create_only: true,
    })

    await selectEntry(user, 'report.md')
    await user.clear(screen.getByRole('textbox', { name: 'workspace editor' }))
    await user.type(screen.getByRole('textbox', { name: 'workspace editor' }), 'updated')
    await user.click(
      screen.getByRole('button', { name: 'agentV2.agentDetail.configure.workspaceFiles.save' }),
    )

    expect(mocks.writeFile).toHaveBeenLastCalledWith({
      path: 'report.md',
      content: 'updated',
      expected_revision: 'report-revision',
    })
    expect(mocks.fileRefetch).toHaveBeenCalledOnce()
  })

  it('creates a directory, renames a file, and moves it', async () => {
    const user = userEvent.setup()
    renderPanel()

    await user.click(
      screen.getByRole('button', {
        name: 'agentV2.agentDetail.configure.workspaceFiles.newDirectory',
      }),
    )
    await submitInputDialog(user, 'documents')
    expect(mocks.createDirectory).toHaveBeenCalledWith({ path: 'documents' })

    await selectEntry(user, 'notes.md')
    await user.click(
      screen.getByRole('button', {
        name: 'agentV2.agentDetail.configure.workspaceFiles.rename',
      }),
    )
    await submitInputDialog(user, 'renamed.md')
    expect(mocks.rename).toHaveBeenCalledWith({ path: 'notes.md', new_name: 'renamed.md' })

    await selectEntry(user, 'notes.md')
    await user.click(
      screen.getByRole('button', {
        name: 'agentV2.agentDetail.configure.workspaceFiles.move',
      }),
    )
    const moveDialog = await screen.findByRole('dialog', {
      name: 'agentV2.agentDetail.configure.workspaceFiles.moveDestination',
    })
    await user.click(within(moveDialog).getByRole('combobox'))
    await user.click(await screen.findByRole('option', { name: 'archive' }))
    await user.click(within(moveDialog).getByRole('button', { name: 'common.operation.confirm' }))
    expect(mocks.move).toHaveBeenCalledWith({ source: 'notes.md', destination: 'archive/notes.md' })
  })

  it('keeps the selected file when dirty changes are not discarded', async () => {
    const user = userEvent.setup()
    renderPanel()

    await selectEntry(user, 'report.md')
    await user.clear(screen.getByRole('textbox', { name: 'workspace editor' }))
    await user.type(screen.getByRole('textbox', { name: 'workspace editor' }), 'unsaved')
    await selectEntry(user, 'notes.md')

    const alert = await screen.findByRole('alertdialog')
    expect(
      within(alert).getByText('agentV2.agentDetail.configure.workspaceFiles.discardChanges'),
    ).toBeInTheDocument()
    await user.click(within(alert).getByRole('button', { name: 'common.operation.cancel' }))
    expect(screen.getByRole('textbox', { name: 'workspace editor' })).toHaveValue('unsaved')
  })

  it('deletes a regular file after confirmation', async () => {
    const user = userEvent.setup()
    renderPanel()

    await selectEntry(user, 'notes.md')
    await user.click(
      screen.getByRole('button', {
        name: 'agentV2.agentDetail.configure.workspaceFiles.delete',
      }),
    )
    await confirmAlert(user)

    await waitFor(() => {
      expect(mocks.deleteFile).toHaveBeenCalledWith('notes.md')
    })
    expect(mocks.refreshAfterPathChange).toHaveBeenCalledWith('notes.md')
  })

  it('retries a non-empty directory deletion recursively from a JSON error body', async () => {
    const user = userEvent.setup()
    mocks.deleteDirectory
      .mockRejectedValueOnce(
        new Response(
          JSON.stringify({
            code: 'workspace_directory_not_empty',
            message: 'The workspace directory is not empty.',
            status: 409,
          }),
          { status: 409, headers: { 'content-type': 'application/json' } },
        ),
      )
      .mockResolvedValueOnce({ deleted: true })
    renderPanel()

    await selectEntry(user, 'archive')
    await user.click(
      screen.getByRole('button', {
        name: 'agentV2.agentDetail.configure.workspaceFiles.delete',
      }),
    )
    await confirmAlert(user)
    await waitFor(() => {
      expect(mocks.deleteDirectory).toHaveBeenCalledWith({ path: 'archive', recursive: false })
    })
    const recursiveAlert = await screen.findByRole('alertdialog')
    expect(
      within(recursiveAlert).getByText(
        /agentV2\.agentDetail\.configure\.workspaceFiles\.deleteRecursiveConfirm/,
      ),
    ).toBeInTheDocument()
    await user.click(
      within(recursiveAlert).getByRole('button', { name: 'common.operation.confirm' }),
    )

    await waitFor(() => {
      expect(mocks.deleteDirectory).toHaveBeenLastCalledWith({ path: 'archive', recursive: true })
    })
  })

  it('shows a too-large notice instead of the editor for a truncated file', async () => {
    fileResponses.set('report.md', {
      ...entries[1],
      binary: false,
      text: 'partial',
      truncated: true,
    })
    const user = userEvent.setup()
    renderPanel()

    await selectEntry(user, 'report.md')

    expect(
      screen.getByText('agentV2.agentDetail.configure.workspaceFiles.tooLargeToEdit'),
    ).toBeInTheDocument()
    expect(screen.queryByRole('textbox', { name: 'workspace editor' })).not.toBeInTheDocument()
    expect(
      screen.getByRole('button', { name: 'agentV2.agentDetail.configure.workspaceFiles.save' }),
    ).toBeDisabled()
  })
})
