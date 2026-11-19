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
 * - 「换机指引」已非操作，入口移到卡片头部，本组件不再挂载。
 */
export type NodeCardActionsProps = {
  node: LogicalNodeView
  /** 只渲染指定组（卡片需把「下线/上线」与「停用投放/恢复投放」穿插到其它按钮之间）；缺省渲染全部。 */
  only?: 'offline' | 'deployment'
}

export function NodeCardActions({ node, only }: NodeCardActionsProps) {
  const { t } = useTranslation('agentNodes')
  const offlineMutation = useOfflineAgentNode()
  const onlineMutation = useOnlineAgentNode()
  const deploymentOffMutation = useDeploymentOffAgentNode()
  const deploymentOnMutation = useDeploymentOnAgentNode()

  const [offlineConfirmOpen, setOfflineConfirmOpen] = useState(false)
  const [offlineError, setOfflineError] = useState<string | null>(null)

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
      {(only === undefined || only === 'offline') && showOnline && (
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
      {(only === undefined || only === 'offline') && showOffline && (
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
      {(only === undefined || only === 'deployment') && showDeploymentOff && (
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
      {(only === undefined || only === 'deployment') && showDeploymentOn && (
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

      {(only === undefined || only === 'offline') && (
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
      )}
    </>
  )
}
