import type { WorkspaceEntryResponse } from '@dify/contracts/api/console/agent/types.gen'
import type { PropsWithChildren } from 'react'
import type { WorkspaceTransport } from '../transport'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook } from '@testing-library/react'
import { createElement } from 'react'
import { describe, expect, it, vi } from 'vitest'
import {
  clearWorkspaceSubtree,
  directoryKey,
  fileKey,
  fileRawKey,
  useWorkspaceMutations,
  workspaceRootKey,
} from '../hooks/use-workspace-files'

const previewIdentity = { surface: 'preview' as const, cacheIdentity: 'agent-1' }
const publishedIdentity = { surface: 'published' as const, cacheIdentity: 'share-code' }

function createTransport(overrides: Partial<WorkspaceTransport> = {}): WorkspaceTransport {
  return {
    ...previewIdentity,
    getCapabilities: vi.fn(),
    listDirectory: vi.fn(),
    readFileMetadata: vi.fn(),
    readFileRaw: vi.fn(),
    writeFile: vi.fn(),
    uploadFile: vi.fn(),
    createDirectory: vi.fn(),
    deleteFile: vi.fn(),
    deleteDirectory: vi.fn(),
    rename: vi.fn(),
    move: vi.fn(),
    ...overrides,
  }
}

function renderWorkspaceMutations(transport: WorkspaceTransport) {
  const queryClient = new QueryClient({
    defaultOptions: { mutations: { retry: false }, queries: { retry: false } },
  })
  const wrapper = ({ children }: PropsWithChildren) =>
    createElement(QueryClientProvider, { client: queryClient }, children)

  return {
    ...renderHook(() => useWorkspaceMutations(transport), { wrapper }),
    queryClient,
  }
}

describe('workspace query cache', () => {
  it('isolates preview and published workspaces', () => {
    expect(workspaceRootKey(previewIdentity)).toEqual(['agent-workspace', 'preview', 'agent-1'])
    expect(workspaceRootKey(publishedIdentity)).toEqual([
      'agent-workspace',
      'published',
      'share-code',
    ])
  })

  it('keys raw content by surface, path, and revision', () => {
    expect(fileRawKey(previewIdentity, 'docs/readme.md', 'rev-1')).toEqual([
      'agent-workspace',
      'preview',
      'agent-1',
      'raw',
      'docs/readme.md',
      'rev-1',
    ])
  })

  it('removes only the selected subtree from the selected surface', () => {
    const queryClient = new QueryClient()
    queryClient.setQueryData(directoryKey(previewIdentity, 'docs'), 'preview directory')
    queryClient.setQueryData(fileKey(previewIdentity, 'docs/readme.md'), 'preview file')
    queryClient.setQueryData(fileRawKey(previewIdentity, 'docs/readme.md', 'rev-1'), 'preview raw')
    queryClient.setQueryData(fileKey(previewIdentity, 'other.md'), 'other preview file')
    queryClient.setQueryData(fileKey(publishedIdentity, 'docs/readme.md'), 'published file')

    clearWorkspaceSubtree(queryClient, previewIdentity, 'docs')

    expect(queryClient.getQueryData(directoryKey(previewIdentity, 'docs'))).toBeUndefined()
    expect(queryClient.getQueryData(fileKey(previewIdentity, 'docs/readme.md'))).toBeUndefined()
    expect(
      queryClient.getQueryData(fileRawKey(previewIdentity, 'docs/readme.md', 'rev-1')),
    ).toBeUndefined()
    expect(queryClient.getQueryData(fileKey(previewIdentity, 'other.md'))).toBe(
      'other preview file',
    )
    expect(queryClient.getQueryData(fileKey(publishedIdentity, 'docs/readme.md'))).toBe(
      'published file',
    )
  })

  it('uploads a file without duplicating the tree-owned directory refresh', async () => {
    const uploadedEntry: WorkspaceEntryResponse = {
      mtime: 1,
      name: 'report.txt',
      path: 'docs/report.txt',
      revision: 'rev-1',
      size: 6,
      type: 'file',
    }
    const uploadFile = vi.fn(async () => uploadedEntry)
    const transport = createTransport({ uploadFile })
    const { queryClient, result } = renderWorkspaceMutations(transport)
    queryClient.setQueryData(directoryKey(transport, 'docs'), { entries: [] })
    const file = new File(['report'], 'report.txt', { type: 'text/plain' })

    await act(async () => {
      await result.current.uploadFile.mutateAsync({ file, parentPath: 'docs' })
    })

    expect(uploadFile).toHaveBeenCalledWith(file, 'docs')
    expect(queryClient.getQueryState(directoryKey(transport, 'docs'))?.isInvalidated).toBe(false)
  })
})
