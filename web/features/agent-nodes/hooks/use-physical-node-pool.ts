/**
 * Physical (resource) pool query — feature-side public export for the management page.
 * Thin wrapper over `@/service/agent-node-mgmt` (single source of truth at the
 * service layer; no logic duplicated here).
 */
import { useAgentNodePhysicalPool } from '@/service/agent-node-mgmt'

export const usePhysicalNodePool = () => useAgentNodePhysicalPool()
