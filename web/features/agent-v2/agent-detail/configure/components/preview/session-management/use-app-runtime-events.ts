'use client'

// AppEventBus consumer hook (TRD §3.2). Owns the transport's lifecycle — open,
// reconnect backoff, visibility — and hands the consumer three things: raw
// (topics-filtered, deduped) events, channel-lifecycle signals, and a status.
//
// The status is ref-backed and exposed as `getStatus()` on purpose: no consumer
// reads it today, so holding it in `useState` would re-render the host
// component on every open/reconnect for zero visual change. A future channel
// badge can poll `getStatus()` (or subscribe via `onLifecycle`) without
// resurrecting that render cost.
//
// The hook is deliberately **transport-only**: it emits signals but performs no
// business action. "What to do on a signal" (re-fetch the catalog, recompute
// unread, etc.) is the consumer's call (TRD §3.3). The first consumer bumps
// `catalogRevision` on every `session_run_state_changed` and every lifecycle
// signal.
//
// `subscribe` is a thunk the hook invokes once on mount and again on each
// reconnect attempt. It takes the hook's own (stable) callbacks so the hook can
// observe `open`/`error`/`done` and drive the backoff loop. The thunk must be
// referentially stable across renders — a caller that re-creates it every
// render re-opens the stream every render.

import { useCallback, useEffect, useRef } from 'react'
import type {
  AppRuntimeEvent,
  AppEventStreamHandle,
  SubscribeAppEventsArgs,
} from './app-events'

export type AppChannelLifecycle = 'connected' | 'reconnected' | 'visible'
export type AppEventStatus = 'connecting' | 'open' | 'reconnecting'

export type UseAppRuntimeEventsResult = {
  onEvent: (handler: (event: AppRuntimeEvent) => void) => () => void
  onLifecycle: (handler: (signal: AppChannelLifecycle) => void) => () => void
  // Snapshot of the channel state at call time; ref-backed (see header note).
  getStatus: () => AppEventStatus
}

const BASE_BACKOFF_MS = 1000
const MAX_BACKOFF_MS = 30000
// A dedup key is only "the last N events" of value; beyond this we clear rather
// than grow unbounded (an invalidation is a cheap re-fetch nudge).
const DEDUP_CAP = 512
// v1 topics. Kept as a set so a future event type slots in without touching
// the consumer.
const TOPICS: ReadonlySet<string> = new Set(['session_run_state_changed'])

export function useAppRuntimeEvents(
  subscribe: (callbacks: SubscribeAppEventsArgs) => AppEventStreamHandle,
): UseAppRuntimeEventsResult {
  const statusRef = useRef<AppEventStatus>('connecting')
  const eventHandlersRef = useRef<Set<(event: AppRuntimeEvent) => void>>(new Set())
  const lifecycleHandlersRef = useRef<Set<(signal: AppChannelLifecycle) => void>>(new Set())
  // Distinguishes the channel's first open (`connected`) from a reconnect
  // (`reconnected`). Channel-scoped: reset whenever the effect (re)starts so a
  // NEW subscribe identity (new transport) reports `connected`, not `reconnected`.
  const hasOpenedRef = useRef(false)
  // Dedup keyed off (session_id, type, ts) — `seq` is excluded on purpose (D6).
  // Channel-scoped like `hasOpenedRef`: a new transport starts a fresh stream.
  const seenRef = useRef<Set<string>>(new Set())

  const setStatus = useCallback((next: AppEventStatus) => {
    statusRef.current = next
  }, [])
  const getStatus = useCallback(() => statusRef.current, [])

  const emitLifecycle = useCallback((signal: AppChannelLifecycle) => {
    for (const handler of [...lifecycleHandlersRef.current]) handler(signal)
  }, [])

  const emitEvent = useCallback((event: AppRuntimeEvent) => {
    if (!TOPICS.has(event.type)) return
    const key = `${event.session_id ?? ''}\u0000${event.type}\u0000${event.ts}`
    const seen = seenRef.current
    if (seen.has(key)) return
    seen.add(key)
    if (seen.size > DEDUP_CAP) seen.clear()
    for (const handler of [...eventHandlersRef.current]) handler(event)
  }, [])

  useEffect(() => {
    let disposed = false
    let handle: AppEventStreamHandle | null = null
    let reconnectTimer: ReturnType<typeof setTimeout> | null = null
    let attempt = 0

    // Channel-scoped state is reset on every (re)start: when the subscribe
    // thunk's identity changes (e.g. a new transport from an agent switch),
    // this effect teardown+restart is a brand-new channel — its first open is
    // `connected`, its dedup cache starts empty.
    hasOpenedRef.current = false
    seenRef.current.clear()
    setStatus('connecting')

    const open = () => {
      if (disposed) return
      handle?.abort()
      handle = null
      setStatus(hasOpenedRef.current ? 'reconnecting' : 'connecting')
      try {
        handle = subscribe({
          onOpen: () => {
            if (disposed) return
            attempt = 0
            const signal = hasOpenedRef.current ? 'reconnected' : 'connected'
            hasOpenedRef.current = true
            setStatus('open')
            emitLifecycle(signal)
          },
          onEvent: emitEvent,
          onError: scheduleReconnect,
          onDone: scheduleReconnect,
        })
      } catch {
        scheduleReconnect()
      }
    }

    const scheduleReconnect = () => {
      if (disposed || reconnectTimer !== null) return
      const delay = Math.min(BASE_BACKOFF_MS * 2 ** attempt, MAX_BACKOFF_MS)
      attempt += 1
      setStatus('reconnecting')
      reconnectTimer = setTimeout(() => {
        reconnectTimer = null
        open()
      }, delay)
    }

    open()

    const onVisibility = () => {
      if (document.visibilityState === 'visible') emitLifecycle('visible')
    }
    document.addEventListener('visibilitychange', onVisibility)

    return () => {
      disposed = true
      document.removeEventListener('visibilitychange', onVisibility)
      if (reconnectTimer !== null) clearTimeout(reconnectTimer)
      handle?.abort()
    }
  }, [subscribe, emitEvent, emitLifecycle, setStatus])

  const onEvent = useCallback((handler: (event: AppRuntimeEvent) => void) => {
    eventHandlersRef.current.add(handler)
    return () => {
      eventHandlersRef.current.delete(handler)
    }
  }, [])

  const onLifecycle = useCallback((handler: (signal: AppChannelLifecycle) => void) => {
    lifecycleHandlersRef.current.add(handler)
    return () => {
      lifecycleHandlersRef.current.delete(handler)
    }
  }, [])

  return { onEvent, onLifecycle, getStatus }
}
