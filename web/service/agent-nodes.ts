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

/**
 * Mirrors the console-side disk guard (agent_app_node_binding_service): a node
 * is disk-selectable when its watermark free space clears the threshold the
 * backend enforces (`disk_min_free_gb` in the list response; 0 = guard off).
 */
export function isAgentNodeSelectable(node: AgentNodePlacementItem, diskMinFreeGb: number): boolean {
  return (
    node.online &&
    node.heartbeat_alive &&
    (node.disk_free_gb ?? Number.POSITIVE_INFINITY) >= diskMinFreeGb &&
    node.remaining_slots !== 0
  )
}

export function useAgentNodeList(enabled: boolean) {
  return useQuery({
    ...consoleQuery.agentNodes.get.queryOptions(),
    enabled,
    // Placement status (heartbeat/disk/slots) must be fresh each time the creation
    // dialog opens. The global 5-minute staleTime would otherwise serve cached node
    // status across a control-plane/node redeploy, leaving the selector stuck on a
    // stale "心跳异常" until the cache expires.
    staleTime: 0,
    refetchOnMount: 'always',
  })
}
