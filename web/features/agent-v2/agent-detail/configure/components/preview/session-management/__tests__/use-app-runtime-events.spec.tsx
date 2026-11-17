import type { AppEventStreamHandle, AppRuntimeEvent, SubscribeAppEventsArgs } from '../app-events'
import { act, renderHook } from '@testing-library/react'
import { useAppRuntimeEvents } from '../use-app-runtime-events'

function evt(overrides: { ts: string; session_id?: string | null } ): AppRuntimeEvent {
  return {
    v: 1,
    type: 'session_run_state_changed',
    app_id: 'app-1',
    role: 'preview',
    session_id: 's1',
    seq: 1,
    ts: overrides.ts,
    ...(overrides.session_id !== undefined ? { session_id: overrides.session_id } : {}),
  }
}

// A subscribe thunk that records each connection attempt's callbacks so the
// test can drive open/event/error/done by hand.
function makeSubscribe() {
  const callbacks: SubscribeAppEventsArgs[] = []
  const aborts: Array<ReturnType<typeof vi.fn>> = []
  const subscribe = vi.fn((cb: SubscribeAppEventsArgs): AppEventStreamHandle => {
    callbacks.push(cb)
    const abort = vi.fn()
    aborts.push(abort)
    return { abort }
  })
  return { subscribe, callbacks, aborts }
}

describe('useAppRuntimeEvents', () => {
  it('subscribes once on mount and aborts the channel on unmount', () => {
    const { subscribe, aborts } = makeSubscribe()
    const { unmount } = renderHook(() => useAppRuntimeEvents(subscribe))

    expect(subscribe).toHaveBeenCalledTimes(1)
    unmount()
    expect(aborts[0]).toHaveBeenCalledTimes(1)
  })

  it('emits connected on the first open and reconnected after a backoff reconnect', () => {
    vi.useFakeTimers()
    try {
      const { subscribe, callbacks } = makeSubscribe()
      const lifecycle = vi.fn()
      const { result } = renderHook(() => useAppRuntimeEvents(subscribe))
      result.current.onLifecycle(lifecycle)

      expect(subscribe).toHaveBeenCalledTimes(1)
      expect(result.current.getStatus()).toBe('connecting')

      act(() => callbacks[0]!.onOpen())
      expect(lifecycle).toHaveBeenNthCalledWith(1, 'connected')
      expect(result.current.getStatus()).toBe('open')

      // The stream drops: a backoff reconnect is scheduled, not an immediate one.
      act(() => callbacks[0]!.onDone())
      expect(result.current.getStatus()).toBe('reconnecting')
      expect(subscribe).toHaveBeenCalledTimes(1)

      act(() => { vi.advanceTimersByTime(1000) })
      expect(subscribe).toHaveBeenCalledTimes(2)

      act(() => callbacks[1]!.onOpen())
      expect(lifecycle).toHaveBeenNthCalledWith(2, 'reconnected')
      expect(result.current.getStatus()).toBe('open')
    } finally {
      vi.useRealTimers()
    }
  })

  it('grows the reconnect delay with consecutive failures', () => {
    vi.useFakeTimers()
    try {
      const { subscribe, callbacks } = makeSubscribe()
      renderHook(() => useAppRuntimeEvents(subscribe))

      act(() => callbacks[0]!.onError('stream_read_error'))
      act(() => { vi.advanceTimersByTime(999) })
      expect(subscribe).toHaveBeenCalledTimes(1) // first backoff is 1000ms
      act(() => { vi.advanceTimersByTime(1) })
      expect(subscribe).toHaveBeenCalledTimes(2)

      act(() => callbacks[1]!.onError('stream_read_error'))
      act(() => { vi.advanceTimersByTime(1999) })
      expect(subscribe).toHaveBeenCalledTimes(2) // second backoff is 2000ms
      act(() => { vi.advanceTimersByTime(1) })
      expect(subscribe).toHaveBeenCalledTimes(3)
    } finally {
      vi.useRealTimers()
    }
  })

  it('does not double-schedule a reconnect on repeated drops', () => {
    vi.useFakeTimers()
    try {
      const { subscribe, callbacks } = makeSubscribe()
      renderHook(() => useAppRuntimeEvents(subscribe))

      act(() => {
        callbacks[0]!.onError('stream_read_error')
        callbacks[0]!.onDone()
      })
      act(() => { vi.advanceTimersByTime(1000) })
      expect(subscribe).toHaveBeenCalledTimes(2)
    } finally {
      vi.useRealTimers()
    }
  })

  it('emits visible on a visibilitychange to visible, and not on hidden', () => {
    const { subscribe } = makeSubscribe()
    const lifecycle = vi.fn()
    renderHook(() => useAppRuntimeEvents(subscribe)).result.current.onLifecycle(lifecycle)

    const setVisibility = (value: string) => {
      Object.defineProperty(document, 'visibilityState', { value, configurable: true })
      document.dispatchEvent(new Event('visibilitychange'))
    }

    act(() => setVisibility('hidden'))
    expect(lifecycle).not.toHaveBeenCalled()

    act(() => setVisibility('visible'))
    expect(lifecycle).toHaveBeenCalledWith('visible')
  })

  it('dedups events by (session_id, type, ts) and drops non-topic events', () => {
    const { subscribe, callbacks } = makeSubscribe()
    const onEvent = vi.fn()
    renderHook(() => useAppRuntimeEvents(subscribe)).result.current.onEvent(onEvent)

    act(() => {
      const cb = callbacks[0]!
      cb.onEvent(evt({ ts: 't1' }))
      cb.onEvent(evt({ ts: 't1' })) // exact duplicate — suppressed
      cb.onEvent(evt({ ts: 't2' })) // new ts — forwarded
      cb.onEvent(evt({ ts: 't2', session_id: 's2' })) // new session — forwarded
      // Non-topic events never reach the consumer (topics filter).
      cb.onEvent({ ...evt({ ts: 't3' }), type: 'other' as never })
    })

    expect(onEvent).toHaveBeenCalledTimes(3)
  })

  it('reopens the channel when the subscribe thunk changes, never when it stays stable', () => {
    const first = makeSubscribe()
    const { rerender } = renderHook(({ subscribe }) => useAppRuntimeEvents(subscribe), {
      initialProps: { subscribe: first.subscribe },
    })
    expect(first.subscribe).toHaveBeenCalledTimes(1)

    // Same identity (e.g. only sessionId changed) → the app channel stays open.
    rerender({ subscribe: first.subscribe })
    expect(first.subscribe).toHaveBeenCalledTimes(1)

    // A new identity (a new transport/subscribe) reopens.
    const second = makeSubscribe()
    rerender({ subscribe: second.subscribe })
    expect(second.subscribe).toHaveBeenCalledTimes(1)
    expect(first.subscribe).toHaveBeenCalledTimes(1)
  })

  it('treats a new subscribe identity as a new channel: connected + fresh dedup', () => {
    // P3-2: channel-scoped state (hasOpenedRef / dedup cache) must reset when
    // the thunk identity changes — otherwise an agent/transport switch would
    // report `reconnected` and could suppress a re-delivered event.
    const first = makeSubscribe()
    const onEvent = vi.fn()
    const lifecycle = vi.fn()
    const { result, rerender } = renderHook(
      ({ subscribe }) => useAppRuntimeEvents(subscribe),
      { initialProps: { subscribe: first.subscribe } },
    )
    result.current.onEvent(onEvent)
    result.current.onLifecycle(lifecycle)

    act(() => first.callbacks[0]!.onOpen())
    act(() => first.callbacks[0]!.onEvent(evt({ ts: 't1' })))
    expect(lifecycle).toHaveBeenLastCalledWith('connected')
    expect(onEvent).toHaveBeenCalledTimes(1)

    const second = makeSubscribe()
    rerender({ subscribe: second.subscribe })
    expect(result.current.getStatus()).toBe('connecting')

    act(() => second.callbacks[0]!.onOpen())
    expect(lifecycle).toHaveBeenLastCalledWith('connected') // not 'reconnected'

    // Same ts re-delivered on the new channel is NOT deduped away.
    act(() => second.callbacks[0]!.onEvent(evt({ ts: 't1' })))
    expect(onEvent).toHaveBeenCalledTimes(2)
  })

  it('never re-renders the host on status transitions (status is ref-backed)', () => {
    const { subscribe, callbacks } = makeSubscribe()
    let renders = 0
    const { result } = renderHook(() => {
      renders += 1
      return useAppRuntimeEvents(subscribe)
    })
    expect(renders).toBe(1)

    act(() => callbacks[0]!.onOpen())
    act(() => callbacks[0]!.onDone())

    // connecting → open → reconnecting paid zero re-renders...
    expect(renders).toBe(1)
    // ...while the current value is still observable on demand.
    expect(result.current.getStatus()).toBe('reconnecting')
  })

  it('unsubscribes a consumer handler via the returned disposer', () => {
    const { subscribe, callbacks } = makeSubscribe()
    const onEvent = vi.fn()
    const { result } = renderHook(() => useAppRuntimeEvents(subscribe))

    const unsub = result.current.onEvent(onEvent)
    act(() => callbacks[0]!.onEvent(evt({ ts: 't1' })))
    expect(onEvent).toHaveBeenCalledTimes(1)

    unsub()
    act(() => callbacks[0]!.onEvent(evt({ ts: 't2' })))
    expect(onEvent).toHaveBeenCalledTimes(1)
  })
})
