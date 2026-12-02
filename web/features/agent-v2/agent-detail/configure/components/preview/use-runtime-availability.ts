'use client'

import { useQuery } from '@tanstack/react-query'
import { PASSPORT_HEADER_NAME, WEB_APP_SHARE_CODE_HEADER_NAME } from '@/config'
import { agentSessionJsonRequest } from '@/service/agent-session'
// oxlint-disable-next-line no-restricted-imports -- fallback for paths without a generated contract (same pattern as agent-nodes mgmt)
import { get } from '@/service/base'
import { getWebAppPassport } from '@/service/webapp-auth'

export type RuntimeAvailabilityReason = 'node_maintenance' | 'app_unbound' | 'app_not_found' | null

export type RuntimeAvailability = {
  available: boolean
  reason: RuntimeAvailabilityReason
}

/**
 * Agent preview 运行态可用性探测（A 方案 A4 chat 入口维护态）：
 * 10s 轮询，下线后聊天区域尽快切到「节点维护中」占位；恢复（上线/重新绑定）后自动恢复。
 */
export function useRuntimeAvailability(agentId: string) {
  return useQuery<RuntimeAvailability>({
    queryKey: ['agent-runtime-availability', agentId],
    queryFn: () =>
      get<RuntimeAvailability>(`/agent/${encodeURIComponent(agentId)}/preview/availability`),
    enabled: !!agentId,
    refetchInterval: 10000,
    staleTime: 0,
  })
}

export function usePublishedRuntimeAvailability(shareCode: string) {
  return useQuery<RuntimeAvailability>({
    queryKey: ['published-agent-runtime-availability', shareCode],
    enabled: Boolean(shareCode),
    queryFn: () =>
      agentSessionJsonRequest<RuntimeAvailability>('published', 'agent/availability', {
        headers: {
          [WEB_APP_SHARE_CODE_HEADER_NAME]: shareCode,
          [PASSPORT_HEADER_NAME]: getWebAppPassport(shareCode),
        },
      }),
    refetchInterval: 10000,
    staleTime: 0,
  })
}
