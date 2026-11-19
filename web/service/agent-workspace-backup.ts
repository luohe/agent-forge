/**
 * Agent workspace disaster backup (agent-workspace-backup, system-admin node-mgmt surface).
 *
 * 契约: docs/action/需求开发/05-接口与数据契约/agent-workspace-backup-api.md §3 Console 管理面
 * （快照列表 Console 直连 OSS、恢复经 Console → Node 内网通道、节点级一键备份编排）。
 * The `/agent-nodes/mgmt*` surface has NO generated contract (与 agent-node-mgmt.ts 同口径，
 * 前端手写类型), so this module hand-writes the wire types and drives `@/service/base` directly.
 * UI 组件经本模块消费 hooks；错误体解析复用 parseNodeMgmtError 风格（{ code, message } envelope）。
 */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { parseNodeMgmtError } from '@/service/agent-node-mgmt'
// oxlint-disable-next-line no-restricted-imports -- Same adapter boundary as agent-node-mgmt; the mgmt REST surface has no generated contract.
import { get, post } from '@/service/base'

const NAME_SPACE = 'agent-workspace-backup'

// ───────────────────── wire types (契约 §3) ─────────────────────

/** runtime_role ∈ {preview, published}，两态快照物理隔离（契约 §1）。 */
export type WorkspaceBackupRuntimeRole = 'preview' | 'published'

export type BackupSnapshot = {
  /** 逻辑 key（不含 JDCLOUD_OSS_PATH），恢复时原样回传。 */
  snapshot_key: string
  time: string
  size_bytes: number
}

/** 契约 §3.1；enabled=false = 控制面未配 OSS 凭证，前端按「未启用备份」呈现，不报错。 */
export type BackupSnapshotListResponse = {
  enabled: boolean
  snapshots: BackupSnapshot[]
}

/** 契约 §3.4；latest=null = 该节点尚无任何账本快照。 */
export type BackupLatestResponse = {
  enabled: boolean
  latest: { time: string; count: number } | null
}

/** 契约 §3.5：节点备份/恢复进度快照（A 方案，Redis 载体、刷新可续）。 */
export type BackupProgressItem = {
  app_id: string
  role: WorkspaceBackupRuntimeRole
  phase: string | null
  done_bytes: number
  total_bytes: number
}

export type BackupProgressResponse = {
  run: { done_count: number; total_count: number; phase: string } | null
  items: BackupProgressItem[]
}

/** 契约 §3.3：节点级编排逐项汇总（部分成功语义，单个失败不阻断其余）。 */
export type NodeBackupResultItem = {
  app_id: string
  runtime_role: WorkspaceBackupRuntimeRole
  snapshot_key?: string
  size_bytes?: number
  time?: string
  error_code?: string
  error_message?: string
}

export type NodeBackupResponse = {
  results: NodeBackupResultItem[]
}

export type RestoreWorkspaceBackupArgs = {
  nodeId: string
  appId: string
  role: WorkspaceBackupRuntimeRole
  snapshotKey: string
}

/** 契约 §3.2：透传节点恢复结果。 */
export type RestoreWorkspaceBackupResponse = {
  restored: boolean
}

/** 备份域错误码（契约 §5 注册），映射到 i18n 文案由消费方负责。 */
export type WorkspaceBackupErrorCode =
  | 'backup_not_enabled'
  | 'backup_in_progress'
  | 'restore_in_progress'
  | 'container_running'
  | 'invalid_snapshot_key'
  | 'snapshot_not_found'
  | 'invalid_app_binding'
  | 'node_backup_failed'
  | 'backup_io_error'
  | 'restore_io_error'

// ───────────────────── query keys ─────────────────────

export const workspaceBackupSnapshotsKey = (
  nodeId: string,
  appId: string,
  role: WorkspaceBackupRuntimeRole,
) => [NAME_SPACE, 'snapshots', nodeId, appId, role] as const

export const workspaceBackupLatestKey = (nodeId: string) =>
  [NAME_SPACE, 'latest', nodeId] as const

export const workspaceBackupProgressKey = (nodeId: string) =>
  [NAME_SPACE, 'progress', nodeId] as const

// ───────────────────── queries ─────────────────────

export const useBackupProgress = (nodeId: string | undefined) => {
  const node = nodeId ?? ''
  return useQuery<BackupProgressResponse>({
    queryKey: workspaceBackupProgressKey(node),
    queryFn: () =>
      get<BackupProgressResponse>(`/agent-nodes/mgmt/${encodeURIComponent(node)}/backup/progress`),
    enabled: !!nodeId,
    // 备份/恢复是长任务: 仅在存在在途任务(run 非空或 items 非空)时按 1.5s 轮询,
    // 否则停靠(返回 false)——固定数字会永久轮询, 白白刷 /backup/progress。
    refetchInterval: (query) => {
      const data = query.state.data
      const active = !!data && (!!data.run || (data.items?.length ?? 0) > 0)
      return active ? 1500 : false
    },
    staleTime: 0,
  })
}

export const useBackupLatest = (nodeId: string | undefined) => {
  const node = nodeId ?? ''
  return useQuery<BackupLatestResponse>({
    queryKey: workspaceBackupLatestKey(node),
    queryFn: () =>
      get<BackupLatestResponse>(`/agent-nodes/mgmt/${encodeURIComponent(node)}/backup/latest`),
    enabled: !!nodeId,
    // 换机指引清单「备份」步状态；备份后需即时反映。
    staleTime: 0,
    refetchOnMount: 'always',
  })
}

export const useBackupSnapshots = (
  nodeId: string | undefined,
  appId: string | undefined,
  role: WorkspaceBackupRuntimeRole | undefined,
) => {
  const node = nodeId ?? ''
  const app = appId ?? ''
  const runtimeRole = role ?? 'preview'
  return useQuery<BackupSnapshotListResponse>({
    queryKey: workspaceBackupSnapshotsKey(node, app, runtimeRole),
    queryFn: () =>
      get<BackupSnapshotListResponse>(
        `/agent-nodes/mgmt/${encodeURIComponent(node)}/apps/${encodeURIComponent(app)}/${runtimeRole}/backup/snapshots`,
      ),
    enabled: !!nodeId && !!appId && !!role,
    // 快照列表由节点周期任务持续写入，换机/恢复场景必须拉最新。
    staleTime: 0,
    refetchOnMount: 'always',
  })
}

// ───────────────────── mutations ─────────────────────

export const useRestoreWorkspaceBackup = () => {
  const queryClient = useQueryClient()
  return useMutation({
    mutationKey: [NAME_SPACE, 'restore'],
    mutationFn: ({ nodeId, appId, role, snapshotKey }: RestoreWorkspaceBackupArgs) =>
      post<RestoreWorkspaceBackupResponse>(
        `/agent-nodes/mgmt/${encodeURIComponent(nodeId)}/apps/${encodeURIComponent(appId)}/${role}/backup/restore`,
        { body: { snapshot_key: snapshotKey } },
      ),
    // 乐观置 items 非空以启动轮询; 真实 (app, role) 字节进度随后覆盖。
    onMutate: ({ nodeId, appId, role }) => {
      queryClient.setQueryData<BackupProgressResponse>(workspaceBackupProgressKey(nodeId), {
        run: null,
        items: [{ app_id: appId, role, phase: 'restore', done_bytes: 0, total_bytes: 1 }],
      })
    },
    // 失败立即回滚乐观数据, 停靠轮询。
    onError: (_error, { nodeId }) => {
      queryClient.setQueryData<BackupProgressResponse>(workspaceBackupProgressKey(nodeId), {
        run: null,
        items: [],
      })
    },
  })
}

export const useBackupNode = () => {
  const queryClient = useQueryClient()
  return useMutation({
    mutationKey: [NAME_SPACE, 'backup-node'],
    mutationFn: (nodeId: string) =>
      post<NodeBackupResponse>(`/agent-nodes/mgmt/${encodeURIComponent(nodeId)}/backup`, {
        body: {},
      }),
    // 乐观置"运行中"以启动 useBackupProgress 的函数式轮询; 真实 run 计数随后覆盖。
    onMutate: (nodeId) => {
      queryClient.setQueryData<BackupProgressResponse>(workspaceBackupProgressKey(nodeId), {
        run: { done_count: 0, total_count: 1, phase: 'backup' },
        items: [],
      })
    },
    // 失败立即回滚乐观数据, 避免"备份中 0/1"闪一下后仍在 1.5s 内空轮询。
    onError: (_error, nodeId) => {
      queryClient.setQueryData<BackupProgressResponse>(workspaceBackupProgressKey(nodeId), {
        run: null,
        items: [],
      })
    },
    // 新快照落 OSS 后，该节点名下所有 (app, role) 快照列表 + 最近备份摘要均需重拉。
    onSettled: (_data, _error, nodeId) => {
      queryClient.invalidateQueries({ queryKey: [NAME_SPACE, 'snapshots', nodeId] })
      queryClient.invalidateQueries({ queryKey: workspaceBackupLatestKey(nodeId) })
    },
  })
}

// ───────────────────── error parsing（复用 agent-node-mgmt 同口径） ─────────────────────

export type ParsedWorkspaceBackupError = {
  code?: WorkspaceBackupErrorCode | string
  message?: string
}

/**
 * 读取 `@/service/base` 拒绝的错误 envelope 中的 code/message，仅把 code 收窄到
 * 备份域错误码；解析不到结构化错误体时返回 null（调用方回退通用文案）。
 */
export const parseWorkspaceBackupError = async (
  error: unknown,
): Promise<ParsedWorkspaceBackupError | null> => parseNodeMgmtError(error)
