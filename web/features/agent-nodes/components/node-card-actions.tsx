'use client'

import type { LogicalNodeView } from '../models'
import { Button } from '@langgenius/dify-ui/button'
import { toast } from '@langgenius/dify-ui/toast'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { parseNodeMgmtError } from '@/service/agent-node-mgmt'
import {
  useDeploymentOffAgentNode,
  useDeploymentOnAgentNode,
  useOfflineAgentNode,
  useOnlineAgentNode,
} from '../hooks/use-node-mutations'
import { deriveEffectiveState } from '../models'
import { ConfirmDialog } from './confirm-dialog'
import { MigrateWizard } from './migrate-wizard'

type DirectAction = 'online' | 'deployment-off' | 'deployment-on'

const DIRECT_ACTION_FAILED_KEYS: Record<DirectAction, 'runtime.failedOnline' | 'runtime.failedDeploymentOff' | 'runtime.failedDeploymentOn'> = {
  'online': 'runtime.failedOnline',
  'deployment-off': 'runtime.failedDeploymentOff',
  'deployment-on': 'runtime.failedDeploymentOn',
}

/**
 * 逻辑节点卡片运行时动作接缝（交互 §4 状态 × 动作矩阵，TRD §5/§6）：
 * - 未绑定节点不渲染任何运行时按钮（避免空操作）。
 * - 「下线」是危险动作：danger 色 + ConfirmDialog 二次确认，失败内联提示。
 * - 「上线 / 停用投放 / 恢复投放」无二次确认，直接提交，失败以 toast 提示。
 * - 失败提示优先读结构化错误码（交互 §7，如 node_not_bound），读不到回通用文案。
 * - 「换机」打开四步向导（migrate-wizard），向导由本组件持有 open 状态并挂载。
 */
export function NodeCardActions({ node }: { node: LogicalNodeView }) {
  const { t } = useTranslation('agentNodes')
  const offlineMutation = useOfflineAgentNode()
  const onlineMutation = useOnlineAgentNode()
  const deploymentOffMutation = useDeploymentOffAgentNode()
  const deploymentOnMutation = useDeploymentOnAgentNode()

  const [offlineConfirmOpen, setOfflineConfirmOpen] = useState(false)
  const [offlineError, setOfflineError] = useState<string | null>(null)
  const [migrateOpen, setMigrateOpen] = useState(false)

  const { state, deploymentDisabled } = deriveEffectiveState(node)

  if (state === 'unbound')
    return null

  const mapErrorText = async (error: unknown, fallback: string) => {
    const parsed = await parseNodeMgmtError(error)
    if (parsed?.code === 'node_not_bound')
      return t(($) => $['runtime.errorNotBound'])
    return fallback
  }

  const runDirect = (action: DirectAction) => {
    const mutation = action === 'online'
      ? onlineMutation
      : action === 'deployment-off' ? deploymentOffMutation : deploymentOnMutation
    mutation.mutate(node.node_id, {
      onError: (error) => {
        void mapErrorText(error, t(($) => $[DIRECT_ACTION_FAILED_KEYS[action]])).then(text => toast.error(text))
      },
    })
  }

  const openOfflineConfirm = () => {
    setOfflineError(null)
    setOfflineConfirmOpen(true)
  }

  const handleOfflineConfirm = () => {
    setOfflineError(null)
    offlineMutation.mutate(node.node_id, {
      onSuccess: () => setOfflineConfirmOpen(false),
      onError: (error) => {
        void mapErrorText(error, t(($) => $['runtime.failedOffline'])).then(setOfflineError)
      },
    })
  }

  const showOnline = state === 'offline'
  const showOffline = state === 'online' || state === 'heartbeat-stale'
  const showDeploymentOff = state === 'online' && !deploymentDisabled
  const showDeploymentOn = state === 'online' && deploymentDisabled

  return (
    <>
      {/* 换机指引入口提到最前，对齐操作流(换机 → 下线/上线 → 投放开关) */}
      <Button variant="secondary" size="small" onClick={() => setMigrateOpen(true)}>
        {t(($) => $['actions.migrate'])}
      </Button>
      {showOnline && (
        <Button
          variant="secondary"
          size="small"
          loading={onlineMutation.isPending}
          disabled={onlineMutation.isPending}
          onClick={() => runDirect('online')}
        >
          {t(($) => $['actions.online'])}
        </Button>
      )}
      {showOffline && (
        <Button
          variant="secondary"
          tone="destructive"
          size="small"
          disabled={offlineMutation.isPending}
          onClick={openOfflineConfirm}
        >
          {t(($) => $['actions.offline'])}
        </Button>
      )}
      {showDeploymentOff && (
        <Button
          variant="secondary"
          size="small"
          loading={deploymentOffMutation.isPending}
          disabled={deploymentOffMutation.isPending}
          onClick={() => runDirect('deployment-off')}
        >
          {t(($) => $['actions.deploymentOff'])}
        </Button>
      )}
      {showDeploymentOn && (
        <Button
          variant="secondary"
          size="small"
          loading={deploymentOnMutation.isPending}
          disabled={deploymentOnMutation.isPending}
          onClick={() => runDirect('deployment-on')}
        >
          {t(($) => $['actions.deploymentOn'])}
        </Button>
      )}

      <ConfirmDialog
        open={offlineConfirmOpen}
        title={t(($) => $['offlineConfirm.title'])}
        description={t(($) => $['offlineConfirm.description'])}
        confirmText={t(($) => $['offlineConfirm.confirm'])}
        loading={offlineMutation.isPending}
        errorText={offlineError}
        onConfirm={handleOfflineConfirm}
        onClose={() => setOfflineConfirmOpen(false)}
      />
      {/* 条件挂载：每次打开向导都是全新步骤状态 */}
      {migrateOpen && (
        <MigrateWizard open node={node} onClose={() => setMigrateOpen(false)} />
      )}
    </>
  )
}
