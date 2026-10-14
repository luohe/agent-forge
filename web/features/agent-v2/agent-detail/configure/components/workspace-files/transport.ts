import type {
  WorkspaceCapabilitiesResponse,
  WorkspaceDeleteResponse,
  WorkspaceDirectoryCreatePayload,
  WorkspaceEntriesResponse,
  WorkspaceEntryResponse,
  WorkspaceFileResponse,
  WorkspaceFileWritePayload,
  WorkspaceMovePayload,
  WorkspaceRenamePayload,
} from '@dify/contracts/api/console/agent/types.gen'
import { consoleClient, webClient } from '@/service/client'
// oxlint-disable-next-line no-restricted-imports
import { base as fetchBase } from '@/service/fetch'

export type WorkspaceSurface = 'preview' | 'published'

export type WorkspaceRawFile = {
  blob?: Blob
  revision?: string
  notModified: boolean
}

async function readWorkspaceRaw(
  url: string,
  path: string,
  signal: AbortSignal,
  revision?: string,
  isPublicAPI = false,
): Promise<WorkspaceRawFile> {
  const headers = new Headers()
  if (revision) headers.set('If-None-Match', `"${revision}"`)
  const response = await fetchBase<Response>(
    url,
    { headers, params: { path }, signal },
    { isPublicAPI, needAllResponseContent: true, silent: true },
  )
  if (response.status === 304) return { revision, notModified: true }
  return {
    blob: await response.blob(),
    revision: response.headers.get('etag')?.replace(/^"|"$/g, ''),
    notModified: false,
  }
}

export type WorkspaceTransport = {
  surface: WorkspaceSurface
  cacheIdentity: string
  getCapabilities: (signal: AbortSignal) => Promise<WorkspaceCapabilitiesResponse>
  listDirectory: (
    path: string,
    options: { cursor?: string; limit: number; signal: AbortSignal },
  ) => Promise<WorkspaceEntriesResponse>
  readFileMetadata: (path: string, signal: AbortSignal) => Promise<WorkspaceFileResponse>
  readFileRaw: (path: string, signal: AbortSignal, revision?: string) => Promise<WorkspaceRawFile>
  writeFile: (body: WorkspaceFileWritePayload) => Promise<WorkspaceEntryResponse>
  uploadFile: (file: File, parentPath: string) => Promise<WorkspaceEntryResponse>
  createDirectory: (body: WorkspaceDirectoryCreatePayload) => Promise<WorkspaceEntryResponse>
  deleteFile: (path: string) => Promise<WorkspaceDeleteResponse>
  deleteDirectory: (path: string, recursive: boolean) => Promise<WorkspaceDeleteResponse>
  rename: (body: WorkspaceRenamePayload) => Promise<WorkspaceEntryResponse>
  move: (body: WorkspaceMovePayload) => Promise<WorkspaceEntryResponse>
}

export function createPreviewWorkspaceTransport(agentId: string): WorkspaceTransport {
  const params = { agent_id: agentId }

  return {
    surface: 'preview',
    cacheIdentity: agentId,
    getCapabilities: (signal) =>
      consoleClient.agent.byAgentId.preview.workspace.capabilities.get(
        { params },
        { signal, context: { silent: true } },
      ),
    listDirectory: (path, { cursor, limit, signal }) =>
      consoleClient.agent.byAgentId.preview.workspace.entries.get(
        { params, query: { path, cursor, limit } },
        { signal, context: { silent: true } },
      ),
    readFileMetadata: (path, signal) =>
      consoleClient.agent.byAgentId.preview.workspace.file.get(
        { params, query: { path } },
        { signal, context: { silent: true } },
      ),
    readFileRaw: (path, signal, revision) =>
      readWorkspaceRaw(`/agent/${agentId}/preview/workspace/raw`, path, signal, revision),
    writeFile: (body) =>
      consoleClient.agent.byAgentId.preview.workspace.file.put(
        { params, body },
        { context: { silent: true } },
      ),
    uploadFile: (file, parentPath) =>
      consoleClient.agent.byAgentId.preview.workspace.upload.post({
        params,
        body: { file, parent_path: parentPath },
      }),
    createDirectory: (body) =>
      consoleClient.agent.byAgentId.preview.workspace.directory.post({ params, body }),
    deleteFile: (path) =>
      consoleClient.agent.byAgentId.preview.workspace.file.delete(
        { params, query: { path } },
        { context: { silent: true } },
      ),
    deleteDirectory: (path, recursive) =>
      consoleClient.agent.byAgentId.preview.workspace.directory.delete(
        {
          params,
          query: { path, recursive },
        },
        { context: { silent: true } },
      ),
    rename: (body) => consoleClient.agent.byAgentId.preview.workspace.rename.post({ params, body }),
    move: (body) => consoleClient.agent.byAgentId.preview.workspace.move.post({ params, body }),
  }
}

export function createPublishedWorkspaceTransport(cacheIdentity: string): WorkspaceTransport {
  return {
    surface: 'published',
    cacheIdentity,
    getCapabilities: (signal) =>
      webClient.agent.workspace.capabilities.get({}, { signal, context: { silent: true } }),
    listDirectory: (path, { cursor, limit, signal }) =>
      webClient.agent.workspace.entries.get(
        { query: { path, cursor, limit } },
        { signal, context: { silent: true } },
      ),
    readFileMetadata: (path, signal) =>
      webClient.agent.workspace.file.get(
        { query: { path } },
        { signal, context: { silent: true } },
      ),
    readFileRaw: (path, signal, revision) =>
      readWorkspaceRaw('/agent/workspace/raw', path, signal, revision, true),
    writeFile: (body) =>
      webClient.agent.workspace.file.put({ body }, { context: { silent: true } }),
    uploadFile: (file, parentPath) =>
      webClient.agent.workspace.upload.post({ body: { file, parent_path: parentPath } }),
    createDirectory: (body) => webClient.agent.workspace.directory.post({ body }),
    deleteFile: (path) =>
      webClient.agent.workspace.file.delete({ query: { path } }, { context: { silent: true } }),
    deleteDirectory: (path, recursive) =>
      webClient.agent.workspace.directory.delete(
        { query: { path, recursive } },
        { context: { silent: true } },
      ),
    rename: (body) => webClient.agent.workspace.rename.post({ body }),
    move: (body) => webClient.agent.workspace.move.post({ body }),
  }
}
