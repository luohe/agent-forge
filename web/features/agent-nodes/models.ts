/**
 * Agent node management (agent-node-logical-binding) — models.
 *
 * Single source of truth for the management surface view types, the effective-state
 * derivation (交互 §2 五态推导表), and the structured error codes (交互 §7 /
 * 05 接口契约 §5.5). Field types mirror the backend ResponseModels in
 * `api/controllers/console/agent/node_management.py` (LogicalNodeView / PhysicalNodeView)
 * 1:1 — no generated contract for this surface (契约 §5.6: 前端手写类型).
 */

// ───────────────────── view types (mirror backend ResponseModels) ─────────────────────

/** Console-visible service switch for a logical node (backend ServiceState enum). */
export type NodeServiceState = 'serving' | 'offline'

/** Durable online/offline binding status (backend NodeStatus enum). */
export type NodeStatus = 'online' | 'offline'

export type LogicalNodeView = {
  node_id: string
  display_name: string
  /** Comma-separated tenant ids; '' = all tenants. */
  allowed_tenants: string
  /** Max bound apps; null = unlimited. */
  max_apps: number | null
  deployment_enabled: boolean
  service_state: NodeServiceState
  status: NodeStatus
  physical_node_id: string | null
  internal_url: string | null
  heartbeat_alive: boolean
  disk_free_gb: number | null
  disk_free_pct: number | null
  app_count: number
}

export type PhysicalNodeView = {
  physical_node_id: string
  internal_url: string | null
  heartbeat_alive: boolean
  disk_free_gb: number | null
  disk_free_pct: number | null
  cpu_pct: number | null
  mem_pct: number | null
}

export type NodeAppItem = {
  app_id: string
  name: string | null
}

// ───────────────────── request payloads (05 接口契约 §5.1 / §5.3) ─────────────────────

export type CreateNodePayload = {
  node_id: string
  display_name?: string
  /** Comma-separated string ('' = all tenants). */
  allowed_tenants?: string
  max_apps?: number | null
}

export type UpdateNodePayload = {
  display_name?: string
  allowed_tenants?: string
  max_apps?: number | null
}

export type BindNodePayload = {
  physical_node_id: string
  internal_url: string
}

// ───────────────────── structured error codes (交互 §7 / 契约 §5.5) ─────────────────────

export type NodeMgmtErrorCode =
  | 'invalid_node_request'
  | 'node_id_conflict'
  | 'node_not_found'
  | 'node_not_bound'
  | 'node_still_bound'
  | 'node_owns_app_bindings'
  | 'binding_conflict'
  | 'physical_node_unavailable'
  | 'node_wiping'

// ───────────────────── effective-state derivation (交互 §2 五态推导表) ─────────────────────

export type NodeEffectiveState = 'unbound' | 'online' | 'offline' | 'heartbeat-stale'

export type NodeEffectiveStateResult = {
  state: NodeEffectiveState
  /**
   * 追加徽标「已停用投放」布尔，不是第五互斥态：仅在 bound ∧ serving ∧ 物理在线
   * （即 state === 'online'）且 deployment_enabled === false 时为 true。渲染上是
   * 「在线」徽标 + 「已停用投放」追加徽章。
   */
  deploymentDisabled: boolean
}

/**
 * 有效状态推导，前端与后端同口径（交互 §2）。判定优先级：
 * 1. 未绑定（physical_node_id 为空）→ unbound。
 * 2. 管理员下线（service_state=offline）→ offline，优先于心跳判定。
 * 3. 物理异常（status=offline 或心跳丢）→ heartbeat-stale。
 * 4. 否则 → online；停用投放（deployment_enabled=false）只作为追加徽标，
 *    不改变主徽标。
 */
export function deriveEffectiveState(node: LogicalNodeView): NodeEffectiveStateResult {
  if (node.physical_node_id == null)
    return { state: 'unbound', deploymentDisabled: false }
  if (node.service_state === 'offline')
    return { state: 'offline', deploymentDisabled: false }
  if (node.status === 'offline' || !node.heartbeat_alive)
    return { state: 'heartbeat-stale', deploymentDisabled: false }
  return { state: 'online', deploymentDisabled: node.deployment_enabled === false }
}
