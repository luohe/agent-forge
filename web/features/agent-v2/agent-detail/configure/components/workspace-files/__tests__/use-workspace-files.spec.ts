import { QueryClient } from '@tanstack/react-query'
import { describe, expect, it } from 'vitest'
import {
  clearWorkspaceSubtree,
  directoryKey,
  fileKey,
  fileRawKey,
  workspaceRootKey,
} from '../hooks/use-workspace-files'

const previewIdentity = { surface: 'preview' as const, cacheIdentity: 'agent-1' }
const publishedIdentity = { surface: 'published' as const, cacheIdentity: 'share-code' }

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
})
