/**
 * Node mutation entry point — the feature's public export for all write actions
 * (create / update / delete / bind / unbind / offline / online / deployment-off /
 * deployment-on).
 *
 * The "成功后统一失效两栏" orchestration (invalidate `agentNodeMgmtListKey` +
 * `agentNodePhysicalPoolKey`) is implemented at the service layer
 * (`@/service/agent-node-mgmt` `onSettled`), so these hooks are thin delegating
 * wrappers, NOT a second invalidation site — duplicating it would double-refetch
 * on every write. (Named re-exports would violate the repo's no-barrel-files lint.)
 */
import {
  useBindAgentNode as useBindAgentNodeService,
  useCreateAgentNode as useCreateAgentNodeService,
  useDeleteAgentNode as useDeleteAgentNodeService,
  useDeploymentOffAgentNode as useDeploymentOffAgentNodeService,
  useDeploymentOnAgentNode as useDeploymentOnAgentNodeService,
  useOfflineAgentNode as useOfflineAgentNodeService,
  useOnlineAgentNode as useOnlineAgentNodeService,
  useUnbindAgentNode as useUnbindAgentNodeService,
  useUpdateAgentNode as useUpdateAgentNodeService,
} from '@/service/agent-node-mgmt'

export const useCreateAgentNode = () => useCreateAgentNodeService()
export const useUpdateAgentNode = () => useUpdateAgentNodeService()
export const useDeleteAgentNode = () => useDeleteAgentNodeService()
export const useBindAgentNode = () => useBindAgentNodeService()
export const useUnbindAgentNode = () => useUnbindAgentNodeService()
export const useOfflineAgentNode = () => useOfflineAgentNodeService()
export const useOnlineAgentNode = () => useOnlineAgentNodeService()
export const useDeploymentOffAgentNode = () => useDeploymentOffAgentNodeService()
export const useDeploymentOnAgentNode = () => useDeploymentOnAgentNodeService()
