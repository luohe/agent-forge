import type { ReactNode } from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook, waitFor } from '@testing-library/react'
import { useExportAppDsl } from '../use-export-app-dsl'

const mocks = vi.hoisted(() => ({
  downloadBlob: vi.fn(),
  exportAppDsl: vi.fn(),
  toastError: vi.fn(),
  toastPromise: vi.fn((promise: Promise<unknown>) => promise),
}))

vi.mock('@/service/client', () => ({
  consoleClient: {
    apps: {
      byAppId: {
        export: {
          get: mocks.exportAppDsl,
        },
      },
    },
  },
}))

vi.mock('@/utils/download', () => ({
  downloadBlob: mocks.downloadBlob,
}))

vi.mock('@langgenius/dify-ui/toast', () => ({
  toast: {
    error: mocks.toastError,
    promise: mocks.toastPromise,
  },
}))

function createWrapper() {
  const queryClient = new QueryClient({
    defaultOptions: {
      mutations: { retry: false },
    },
  })

  return function Wrapper({ children }: { children: ReactNode }) {
    return <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  }
}

describe('useExportAppDsl', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('exports through the generated client and hands the YAML file to the browser', async () => {
    mocks.exportAppDsl.mockResolvedValue({ data: 'kind: app\nversion: 0.1.5\n' })
    const { result } = renderHook(() => useExportAppDsl(), { wrapper: createWrapper() })

    await act(async () => {
      await result.current.exportAppDsl({
        appId: '4f6ae8f8-86c8-4ec8-82ef-e27f5932692b',
        appName: 'Support Agent',
      })
    })

    expect(mocks.exportAppDsl).toHaveBeenCalledWith(
      {
        params: { app_id: '4f6ae8f8-86c8-4ec8-82ef-e27f5932692b' },
        query: { include_secret: false },
      },
      { context: { silent: true } },
    )
    expect(mocks.toastPromise).toHaveBeenCalledTimes(1)
    expect(mocks.downloadBlob).toHaveBeenCalledWith({
      data: expect.any(Blob),
      fileName: 'Support Agent.yml',
    })
    const [{ data }] = mocks.downloadBlob.mock.calls[0] as [{ data: Blob }]
    expect(await data.text()).toBe('kind: app\nversion: 0.1.5\n')
  })

  it('exposes pending state until the export command settles', async () => {
    let resolveExport: ((value: { data: string }) => void) | undefined
    mocks.exportAppDsl.mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveExport = resolve
        }),
    )
    const { result } = renderHook(() => useExportAppDsl(), { wrapper: createWrapper() })

    let exportPromise: Promise<unknown> | undefined
    await act(async () => {
      exportPromise = result.current.exportAppDsl({
        appId: '4f6ae8f8-86c8-4ec8-82ef-e27f5932692b',
        appName: 'Support Agent',
        includeSecret: true,
      })
      await Promise.resolve()
    })

    await waitFor(() => {
      expect(result.current.isExporting).toBe(true)
    })

    await act(async () => {
      resolveExport?.({ data: 'kind: app\n' })
      await exportPromise
    })

    await waitFor(() => {
      expect(result.current.isExporting).toBe(false)
    })
    expect(mocks.exportAppDsl).toHaveBeenCalledWith(
      expect.objectContaining({ query: { include_secret: true } }),
      expect.anything(),
    )
  })

  it('lets the promise toast own errors without triggering a download', async () => {
    mocks.exportAppDsl.mockRejectedValue(new Error('Export failed'))
    const { result } = renderHook(() => useExportAppDsl(), { wrapper: createWrapper() })

    await act(async () => {
      await expect(
        result.current.exportAppDsl({
          appId: '4f6ae8f8-86c8-4ec8-82ef-e27f5932692b',
          appName: 'Support Agent',
        }),
      ).resolves.toEqual({ status: 'failed' })
    })

    expect(mocks.downloadBlob).not.toHaveBeenCalled()
  })
})
