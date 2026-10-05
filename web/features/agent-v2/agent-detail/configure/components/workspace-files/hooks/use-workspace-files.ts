'use client'

import type { QueryClient } from '@tanstack/react-query'
import type { WorkspaceTransport } from '../transport'
import { useMutation, useQueries, useQuery, useQueryClient } from '@tanstack/react-query'

const WORKSPACE_PAGE_SIZE = 200
const WORKSPACE_MAX_PAGES = 10

function retryWorkspaceQuery(failureCount: number, error: unknown) {
  if (error instanceof Response && error.status < 500) return false
  return failureCount < 1
}

export type WorkspaceCacheIdentity = Pick<WorkspaceTransport, 'surface' | 'cacheIdentity'>

export const workspaceRootKey = ({ surface, cacheIdentity }: WorkspaceCacheIdentity) =>
  ['agent-workspace', surface, cacheIdentity] as const
export const capabilitiesKey = (identity: WorkspaceCacheIdentity) =>
  [...workspaceRootKey(identity), 'capabilities'] as const
export const directoryKey = (identity: WorkspaceCacheIdentity, path: string) =>
  [...workspaceRootKey(identity), 'directory', path] as const
export const fileMetadataKey = (identity: WorkspaceCacheIdentity, path: string) =>
  [...workspaceRootKey(identity), 'file', path] as const
export const fileKey = fileMetadataKey
export const fileRawKey = (identity: WorkspaceCacheIdentity, path: string, revision: string) =>
  [...workspaceRootKey(identity), 'raw', path, revision] as const

export function isPathInSubtree(candidate: string, root: string) {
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
        !['directory', 'file', 'raw'].includes(String(queryKey[3])) ||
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
    retry: retryWorkspaceQuery,
  }
}

export function useWorkspaceCapabilities(transport: WorkspaceTransport) {
  return useQuery({
    queryKey: capabilitiesKey(transport),
    queryFn: ({ signal }) => transport.getCapabilities(signal),
    retry: retryWorkspaceQuery,
    staleTime: Number.POSITIVE_INFINITY,
  })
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
    queryKey: fileMetadataKey(transport, path ?? ''),
    queryFn: ({ signal }) => transport.readFileMetadata(path!, signal),
    enabled: !!path,
    retry: retryWorkspaceQuery,
    refetchOnWindowFocus: false,
  })
}

export function useWorkspaceFileRaw(
  transport: WorkspaceTransport,
  path?: string,
  revision?: string,
) {
  return useQuery({
    queryKey: fileRawKey(transport, path ?? '', revision ?? ''),
    queryFn: ({ signal }) => transport.readFileRaw(path!, signal),
    enabled: !!path && !!revision,
    retry: retryWorkspaceQuery,
    staleTime: Number.POSITIVE_INFINITY,
  })
}

export function useWorkspaceMutations(transport: WorkspaceTransport) {
  const queryClient = useQueryClient()
  const writeFile = useMutation({
    mutationFn: transport.writeFile,
    onSuccess: async (entry) => {
      queryClient.removeQueries({ queryKey: [...workspaceRootKey(transport), 'raw', entry.path] })
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: fileMetadataKey(transport, entry.path) }),
        invalidateWorkspacePaths(queryClient, transport, [getWorkspaceParentPath(entry.path)]),
      ])
    },
  })
  const uploadFile = useMutation({
    mutationFn: ({ file, parentPath }: { file: File; parentPath: string }) =>
      transport.uploadFile(file, parentPath),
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
  const refreshWorkspace = async () => {
    await queryClient.invalidateQueries({ queryKey: workspaceRootKey(transport) })
  }

  return {
    createDirectory,
    deleteDirectory,
    deleteFile,
    move,
    refreshAfterPathChange,
    refreshWorkspace,
    rename,
    uploadFile,
    writeFile,
  }
}
