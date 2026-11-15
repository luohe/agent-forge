/**
 * Per-node bound-app list (换机 FR-6 编排用). Thin wrapper over
 * `@/service/agent-node-mgmt` — the service layer stays the single source of truth;
 * the query key (`agentNodeAppsKey`) is invalidated by the caller / 换机移交场景 as
 * needed, not by node mutations.
 */
import { useNodeApps as useNodeAppsService } from '@/service/agent-node-mgmt'

export const useNodeApps = (nodeId: string | undefined) => useNodeAppsService(nodeId)
