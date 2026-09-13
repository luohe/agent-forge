import type {
  WorkspaceDeleteResponse,
  WorkspaceDirectoryCreatePayload,
  WorkspaceEntriesResponse,
  WorkspaceEntryResponse,
  WorkspaceFileResponse,
  WorkspaceFileWritePayload,
  WorkspaceMovePayload,
  WorkspaceRenamePayload,
} from '@dify/contracts/api/web/types.gen'
import { consoleClient, webClient } from '@/service/client'

export type WorkspaceSurface = 'preview' | 'published'

export type WorkspaceTransport = {
  surface: WorkspaceSurface
  cacheIdentity: string
  listDirectory: (
    path: string,
    options: { cursor?: string; limit: number; signal: AbortSignal },
  ) => Promise<WorkspaceEntriesResponse>
  readFile: (path: string, signal: AbortSignal) => Promise<WorkspaceFileResponse>
  writeFile: (body: WorkspaceFileWritePayload) => Promise<WorkspaceEntryResponse>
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
    listDirectory: (path, { cursor, limit, signal }) =>
      consoleClient.agent.byAgentId.preview.workspace.entries.get(
        { params, query: { path, cursor, limit } },
        { signal },
      ),
    readFile: (path, signal) =>
      consoleClient.agent.byAgentId.preview.workspace.file.get(
        { params, query: { path } },
        { signal },
      ),
    writeFile: (body) => consoleClient.agent.byAgentId.preview.workspace.file.put({ params, body }),
    createDirectory: (body) =>
      consoleClient.agent.byAgentId.preview.workspace.directory.post({ params, body }),
    deleteFile: (path) =>
      consoleClient.agent.byAgentId.preview.workspace.file.delete({ params, query: { path } }),
    deleteDirectory: (path, recursive) =>
      consoleClient.agent.byAgentId.preview.workspace.directory.delete({
        params,
        query: { path, recursive },
      }),
    rename: (body) => consoleClient.agent.byAgentId.preview.workspace.rename.post({ params, body }),
    move: (body) => consoleClient.agent.byAgentId.preview.workspace.move.post({ params, body }),
  }
}

export function createPublishedWorkspaceTransport(cacheIdentity: string): WorkspaceTransport {
  return {
    surface: 'published',
    cacheIdentity,
    listDirectory: (path, { cursor, limit, signal }) =>
      webClient.agent.workspace.entries.get({ query: { path, cursor, limit } }, { signal }),
    readFile: (path, signal) => webClient.agent.workspace.file.get({ query: { path } }, { signal }),
    writeFile: (body) => webClient.agent.workspace.file.put({ body }),
    createDirectory: (body) => webClient.agent.workspace.directory.post({ body }),
    deleteFile: (path) => webClient.agent.workspace.file.delete({ query: { path } }),
    deleteDirectory: (path, recursive) =>
      webClient.agent.workspace.directory.delete({ query: { path, recursive } }),
    rename: (body) => webClient.agent.workspace.rename.post({ body }),
    move: (body) => webClient.agent.workspace.move.post({ body }),
  }
}
