import { describe, expect, it } from 'vitest'
import { parseNodeMgmtError } from '@/service/agent-node-mgmt'
import type { LogicalNodeView } from './models'
import { deriveEffectiveState } from './models'

const makeNode = (overrides: Partial<LogicalNodeView> = {}): LogicalNodeView => ({
  node_id: 'node-01',
  display_name: 'Node 01',
  allowed_tenants: '',
  max_apps: null,
  deployment_enabled: true,
  service_state: 'serving',
  status: 'online',
  physical_node_id: 'p-10-0-0-11',
  internal_url: 'http://10.0.0.11:8100',
  heartbeat_alive: true,
  disk_free_gb: 120,
  disk_free_pct: 0.62,
  app_count: 3,
  ...overrides,
})

describe('deriveEffectiveState', () => {
  // 交互 §2 五态：unbound / online / offline / heartbeat-stale / online+deploymentDisabled 追加徽标
  it('derives unbound when physical_node_id is null', () => {
    expect(deriveEffectiveState(makeNode({ physical_node_id: null, internal_url: null }))).toEqual({
      state: 'unbound',
      deploymentDisabled: false,
    })
  })

  it('derives online for bound + serving + online + alive heartbeat', () => {
    expect(deriveEffectiveState(makeNode())).toEqual({
      state: 'online',
      deploymentDisabled: false,
    })
  })

  it('derives offline when service_state is offline', () => {
    expect(deriveEffectiveState(makeNode({ service_state: 'offline' }))).toEqual({
      state: 'offline',
      deploymentDisabled: false,
    })
  })

  it('derives heartbeat-stale when heartbeat drops while bound + serving', () => {
    expect(deriveEffectiveState(makeNode({ heartbeat_alive: false }))).toEqual({
      state: 'heartbeat-stale',
      deploymentDisabled: false,
    })
  })

  it('treats deployment_enabled=false as an appended badge on online, not a fifth state', () => {
    expect(deriveEffectiveState(makeNode({ deployment_enabled: false }))).toEqual({
      state: 'online',
      deploymentDisabled: true,
    })
  })

  describe('priority boundaries', () => {
    it('physical_node_id null wins over every other dimension', () => {
      const node = makeNode({
        physical_node_id: null,
        internal_url: null,
        service_state: 'offline',
        status: 'offline',
        heartbeat_alive: false,
        deployment_enabled: false,
      })
      expect(deriveEffectiveState(node)).toEqual({ state: 'unbound', deploymentDisabled: false })
    })

    it('service_state=offline wins over deployment_enabled=false', () => {
      const node = makeNode({ service_state: 'offline', deployment_enabled: false })
      expect(deriveEffectiveState(node)).toEqual({ state: 'offline', deploymentDisabled: false })
    })

    it('service_state=offline wins over a lost heartbeat', () => {
      const node = makeNode({ service_state: 'offline', heartbeat_alive: false })
      expect(deriveEffectiveState(node)).toEqual({ state: 'offline', deploymentDisabled: false })
    })

    it('status=offline counts as heartbeat-stale while serving', () => {
      expect(deriveEffectiveState(makeNode({ status: 'offline' }))).toEqual({
        state: 'heartbeat-stale',
        deploymentDisabled: false,
      })
    })

    it('heartbeat_alive=false with serving yields heartbeat-stale', () => {
      expect(deriveEffectiveState(makeNode({ heartbeat_alive: false })).state).toBe('heartbeat-stale')
    })
  })
})

describe('parseNodeMgmtError', () => {
  it('parses code and message from a thrown Response', async () => {
    const response = new Response(JSON.stringify({ code: 'node_id_conflict', message: 'node id conflict' }), {
      status: 409,
      headers: { 'content-type': 'application/json' },
    })
    await expect(parseNodeMgmtError(response)).resolves.toEqual({
      code: 'node_id_conflict',
      message: 'node id conflict',
    })
  })

  it('returns null for non-Response errors', async () => {
    await expect(parseNodeMgmtError(null)).resolves.toBeNull()
    await expect(parseNodeMgmtError('node_id_conflict')).resolves.toBeNull()
    await expect(parseNodeMgmtError({})).resolves.toBeNull()
  })

  it('returns null when the body is not JSON', async () => {
    const response = new Response('<html>Gateway Error</html>', { status: 502 })
    await expect(parseNodeMgmtError(response)).resolves.toBeNull()
  })
})
