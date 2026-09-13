'use client'

import type { QueryClient } from '@tanstack/react-query'
import type { WorkspaceTransport } from '../transport'
import { useMutation, useQueries, useQuery, useQueryClient } from '@tanstack/react-query'

const WORKSPACE_PAGE_SIZE = 200
const WORKSPACE_MAX_PAGES = 10

export type WorkspaceCacheIdentity = Pick<WorkspaceTransport, 'surface' | 'cacheIdentity'>

export const workspaceRootKey = ({ surface, cacheIdentity }: WorkspaceCacheIdentity) =>
  ['agent-workspace', surface, cacheIdentity] as const
export const directoryKey = (identity: WorkspaceCacheIdentity, path: string) =>
  [...workspaceRootKey(identity), 'directory', path] as const
export const fileKey = (identity: WorkspaceCacheIdentity, path: string) =>
  [...workspaceRootKey(identity), 'file', path] as const

function isPathInSubtree(candidate: string, root: string) {
  return candidate === root || candidate.startsWith(`${root}/`)
}

export function clearWorkspaceSubtree(
  queryClient: QueryClient,
  identity: WorkspaceCacheIdentity,
  path: string,
) {
  const rootKey = workspaceRootKey(identity)
  queryClient.removeQueries({
    predicate: ({ queryKey }) => {
      if (
        queryKey[0] !== rootKey[0] ||
        queryKey[1] !== rootKey[1] ||
        queryKey[2] !== rootKey[2] ||
        (queryKey[3] !== 'directory' && queryKey[3] !== 'file') ||
        typeof queryKey[4] !== 'string'
      )
        return false

      return isPathInSubtree(queryKey[4], path)
    },
  })
}

async function invalidateWorkspacePaths(
  queryClient: QueryClient,
  identity: WorkspaceCacheIdentity,
  paths: string[],
) {
  await Promise.all(
    paths.map((path) => queryClient.invalidateQueries({ queryKey: directoryKey(identity, path) })),
  )
}

export function getWorkspaceParentPath(path: string) {
  const segments = path.split('/').filter(Boolean)
  segments.pop()
  return segments.join('/')
}

export function joinWorkspacePath(parent: string, name: string) {
  return parent ? `${parent}/${name}` : name
}

export function isValidWorkspaceName(name: string) {
  return !!name && name !== '.' && name !== '..' && !/[\\/\0]/.test(name)
}

export function isValidWorkspaceDirectoryPath(path: string) {
  return path === '' || path.split('/').every(isValidWorkspaceName)
}

function workspaceDirectoryQueryOptions(transport: WorkspaceTransport, path: string) {
  return {
    queryKey: directoryKey(transport, path),
    queryFn: async ({ signal }: { signal: AbortSignal }) => {
      const entries = []
      let cursor: string | undefined
      let pageCount = 0
      let truncated = false

      do {
        const page = await transport.listDirectory(path, {
          cursor,
          limit: WORKSPACE_PAGE_SIZE,
          signal,
        })
        entries.push(...page.entries)
        cursor = page.next_cursor ?? undefined
        truncated ||= page.truncated ?? false
        pageCount += 1
      } while (cursor && pageCount < WORKSPACE_MAX_PAGES)

      return { path, entries, next_cursor: cursor ?? null, truncated: truncated || !!cursor }
    },
  }
}

export function useWorkspaceDirectory(transport: WorkspaceTransport, path: string) {
  return useQuery(workspaceDirectoryQueryOptions(transport, path))
}

export function useWorkspaceDirectories(transport: WorkspaceTransport, paths: string[]) {
  return useQueries({
    queries: paths.map((path) => workspaceDirectoryQueryOptions(transport, path)),
  })
}

export function useWorkspaceFile(transport: WorkspaceTransport, path?: string) {
  return useQuery({
    queryKey: fileKey(transport, path ?? ''),
    queryFn: ({ signal }) => transport.readFile(path!, signal),
    enabled: !!path,
  })
}

export function useWorkspaceMutations(transport: WorkspaceTransport) {
  const queryClient = useQueryClient()
  const writeFile = useMutation({
    mutationFn: transport.writeFile,
    onSuccess: async (entry) => {
      queryClient.setQueryData(fileKey(transport, entry.path), undefined)
      await invalidateWorkspacePaths(queryClient, transport, [getWorkspaceParentPath(entry.path)])
    },
  })
  const createDirectory = useMutation({
    mutationFn: transport.createDirectory,
    onSuccess: (entry) =>
      invalidateWorkspacePaths(queryClient, transport, [getWorkspaceParentPath(entry.path)]),
  })
  const deleteFile = useMutation({ mutationFn: transport.deleteFile })
  const deleteDirectory = useMutation({
    mutationFn: ({ path, recursive }: { path: string; recursive: boolean }) =>
      transport.deleteDirectory(path, recursive),
  })
  const rename = useMutation({ mutationFn: transport.rename })
  const move = useMutation({ mutationFn: transport.move })

  const refreshAfterPathChange = async (...paths: string[]) => {
    paths.forEach((path) => clearWorkspaceSubtree(queryClient, transport, path))
    await invalidateWorkspacePaths(queryClient, transport, [
      ...new Set(paths.map(getWorkspaceParentPath)),
    ])
  }

  return {
    createDirectory,
    deleteDirectory,
    deleteFile,
    move,
    refreshAfterPathChange,
    rename,
    writeFile,
  }
}
