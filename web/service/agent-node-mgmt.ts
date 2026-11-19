import type {
  BindNodePayload,
  CreateNodePayload,
  LogicalNodeView,
  NodeAppItem,
  NodeMgmtErrorCode,
  PhysicalNodeView,
  UpdateNodePayload,
} from '@/features/agent-nodes/models'
/**
 * Agent node management data layer (agent-node-logical-binding, system-admin surface).
 *
 * The `/agent-nodes/mgmt*` console surface is REST-shaped and deliberately has NO generated
 * contract (05 接口契约 §5.6: 前端手写类型), so we drive `@/service/base`
 * (ky + token refresh + CSRF + structured error envelope) directly from this module. UI
 * components consume the hooks through `features/agent-nodes/hooks/*` and never import
 * `@/service/base` themselves.
 *
 * ALL mutations invalidate BOTH `agentNodeMgmtListKey` and `agentNodePhysicalPoolKey`:
 * bind/unbind/offline move state across the two panes (绑定/解绑联动两栏), so a single
 * shared invalidation keeps the logical list and the physical pool consistent.
 */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
// oxlint-disable-next-line no-restricted-imports -- This adapter is the public boundary for the agent-node mgmt REST surface; no generated contract exists for it.
import { del, get, patch, post } from '@/service/base'

const NAME_SPACE = 'agent-node-mgmt'

export const agentNodeMgmtListKey = [`${NAME_SPACE}-list`] as const
export const agentNodePhysicalPoolKey = [`${NAME_SPACE}-physical-pool`] as const
export const agentNodeAppsKey = (nodeId: string) => [`${NAME_SPACE}-apps`, nodeId] as const

// ───────────────────── queries ─────────────────────

export const useAgentNodeMgmtList = () => {
  return useQuery<{ nodes: LogicalNodeView[] }>({
    queryKey: agentNodeMgmtListKey,
    queryFn: () => get<{ nodes: LogicalNodeView[] }>('/agent-nodes/mgmt'),
    // Same freshness contract as `useAgentNodeList` in `@/service/agent-nodes`:
    // heartbeat/binding status must be live whenever the management page mounts;
    // the global 5-minute staleTime would otherwise serve stale 心跳异常/绑定状态.
    staleTime: 0,
    refetchOnMount: 'always',
  })
}

export const useAgentNodePhysicalPool = () => {
  return useQuery<{ physical_nodes: PhysicalNodeView[] }>({
    queryKey: agentNodePhysicalPoolKey,
    queryFn: () => get<{ physical_nodes: PhysicalNodeView[] }>('/agent-nodes/mgmt/physical'),
    // Pool membership is heartbeat-driven (TTL natural reclamation) — keep it fresh.
    staleTime: 0,
    refetchOnMount: 'always',
  })
}

export const useNodeApps = (nodeId: string | undefined) => {
  return useQuery<{ apps: NodeAppItem[] }>({
    queryKey: agentNodeAppsKey(nodeId ?? ''),
    queryFn: () => get<{ apps: NodeAppItem[] }>(`/agent-nodes/mgmt/${encodeURIComponent(nodeId ?? '')}/apps`),
    enabled: !!nodeId,
  })
}

// ───────────────────── shared invalidation (绑定/解绑联动两栏) ─────────────────────

const useInvalidateNodeMgmt = () => {
  const queryClient = useQueryClient()
  return () => {
    queryClient.invalidateQueries({ queryKey: agentNodeMgmtListKey })
    queryClient.invalidateQueries({ queryKey: agentNodePhysicalPoolKey })
  }
}

// ───────────────────── mutations ─────────────────────

export const useCreateAgentNode = () => {
  const invalidate = useInvalidateNodeMgmt()
  return useMutation({
    mutationKey: [NAME_SPACE, 'create'],
    mutationFn: (payload: CreateNodePayload) => post<LogicalNodeView>('/agent-nodes/mgmt', { body: payload }),
    onSettled: () => invalidate(),
  })
}

type UpdateAgentNodeArgs = {
  nodeId: string
  payload: UpdateNodePayload
}

export const useUpdateAgentNode = () => {
  const invalidate = useInvalidateNodeMgmt()
  return useMutation({
    mutationKey: [NAME_SPACE, 'update'],
    mutationFn: ({ nodeId, payload }: UpdateAgentNodeArgs) =>
      patch<LogicalNodeView>(`/agent-nodes/mgmt/${encodeURIComponent(nodeId)}`, { body: payload }),
    onSettled: () => invalidate(),
  })
}

export const useDeleteAgentNode = () => {
  const invalidate = useInvalidateNodeMgmt()
  return useMutation({
    mutationKey: [NAME_SPACE, 'delete'],
    // 204 no body; the resolved value is intentionally ignored by callers.
    mutationFn: (nodeId: string) => del<void>(`/agent-nodes/mgmt/${encodeURIComponent(nodeId)}`),
    onSettled: () => invalidate(),
  })
}

type BindAgentNodeArgs = {
  nodeId: string
  payload: BindNodePayload
}

export const useBindAgentNode = () => {
  const invalidate = useInvalidateNodeMgmt()
  return useMutation({
    mutationKey: [NAME_SPACE, 'bind'],
    mutationFn: ({ nodeId, payload }: BindAgentNodeArgs) =>
      post<LogicalNodeView>(`/agent-nodes/mgmt/${encodeURIComponent(nodeId)}/bind`, { body: payload }),
    onSettled: () => invalidate(),
  })
}

/** Shared tail for the empty-body toggle actions (unbind/offline/online/deployment-*). */
const useNodeAction = (action: 'unbind' | 'offline' | 'online' | 'deployment-off' | 'deployment-on') => {
  const invalidate = useInvalidateNodeMgmt()
  return useMutation({
    mutationKey: [NAME_SPACE, action],
    mutationFn: (nodeId: string) =>
      post<LogicalNodeView>(`/agent-nodes/mgmt/${encodeURIComponent(nodeId)}/${action}`, { body: {} }),
    onSettled: () => invalidate(),
  })
}

export const useUnbindAgentNode = () => useNodeAction('unbind')
export const useOfflineAgentNode = () => useNodeAction('offline')
export const useOnlineAgentNode = () => useNodeAction('online')
export const useDeploymentOffAgentNode = () => useNodeAction('deployment-off')
export const useDeploymentOnAgentNode = () => useNodeAction('deployment-on')

/** Wipe ALL app content on an unbound physical node (resource cleanup, control-plane untouched).
 * Returns the node's removed-counts and then invalidates the pool/list so the page refreshes. */
export const useWipePhysicalNode = () => {
  const invalidate = useInvalidateNodeMgmt()
  return useMutation({
    mutationKey: [NAME_SPACE, 'wipe-physical'],
    mutationFn: (physicalNodeId: string) =>
      post<{ removed_containers: number; removed_dirs: number }>(
        `/agent-nodes/mgmt/physical/${encodeURIComponent(physicalNodeId)}/wipe`,
        { body: {} },
      ),
    onSettled: () => invalidate(),
  })
}

// ───────────────────── error parsing (交互 §7) ─────────────────────

export type ParsedNodeMgmtError = {
  code?: NodeMgmtErrorCode | string
  message?: string
}

type ErrorLike = {
  json?: () => Promise<unknown>
}

/**
 * Reads `code` and `message` out of a thrown `Response` (the shape `@/service/base`
 * rejects with). Returns `null` when the thrown value is not a parsed error envelope —
 * callers then fall back to a generic toast (仿 parseTriggerLoginBindingError).
 */
export const parseNodeMgmtError = async (error: unknown): Promise<ParsedNodeMgmtError | null> => {
  if (!error || typeof error !== 'object')
    return null
  const err = error as ErrorLike
  if (typeof err.json !== 'function')
    return null
  try {
    const body = (await err.json()) as { code?: string, message?: string }
    return { code: body?.code, message: body?.message }
  }
  catch {
    return null
  }
}
