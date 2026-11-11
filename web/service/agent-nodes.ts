'use client'

import type { AgentNodePlacementItem } from '@dify/contracts/api/console/agent-nodes/types.gen'
import { useQuery } from '@tanstack/react-query'
import { consoleQuery } from '@/service/client'

/**
 * Agent Node placement surface (agent-node-placement).
 *
 * The console operator picks one visible node when creating an Agent app; the
 * selector needs live placement status (online / heartbeat / disk / slots), so
 * this query is enabled only while the creation dialog is open.
 */

export const agentNodeListQueryKey = consoleQuery.agentNodes.get.key()

/** Mirrors the console-side disk watermark (agent_app_node_binding_service). */
export const DISK_FREE_PCT_MIN = 10

export function isAgentNodeSelectable(node: AgentNodePlacementItem): boolean {
  return (
    node.online &&
    node.heartbeat_alive &&
    (node.disk_free_pct ?? Number.POSITIVE_INFINITY) >= DISK_FREE_PCT_MIN &&
    node.remaining_slots !== 0
  )
}

export function useAgentNodeList(enabled: boolean) {
  return useQuery({
    ...consoleQuery.agentNodes.get.queryOptions(),
    enabled,
  })
}
