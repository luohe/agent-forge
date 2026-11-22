import { fireEvent, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { renderWithConsoleQuery } from '@/test/console/query-data'
import { CatalogVersionPicker } from '../catalog-version-picker'

const switchCatalogVersion = vi.hoisted(() => vi.fn())
const handleInstallTaskStart = vi.hoisted(() => vi.fn())
const refreshPluginList = vi.hoisted(() => vi.fn())

vi.mock('@langgenius/dify-ui/popover', () => ({
  Popover: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  PopoverTrigger: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  PopoverContent: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
}))

vi.mock('@/service/plugin-catalog', () => ({
  switchCatalogVersion: (...args: unknown[]) => switchCatalogVersion(...args),
}))

vi.mock('@/service/use-plugins', () => ({
  usePluginTaskList: () => ({ handleInstallTaskStart }),
}))

vi.mock('@/app/components/plugins/install-plugin/hooks/use-refresh-plugin-list', () => ({
  default: () => ({ refreshPluginList }),
}))

const versions = [
  { id: 'older', version: '0.0.1', status: 'listed' as const, created_at: null },
  { id: 'newer', version: '0.0.2', status: 'listed' as const, created_at: null },
  { id: 'hidden', version: '0.0.3', status: 'unlisted' as const, created_at: null },
]

describe('CatalogVersionPicker', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    switchCatalogVersion.mockResolvedValue({ all_installed: true, task_id: 'task-1' })
  })

  it('switches the installed plugin to another listed catalog version', async () => {
    renderWithConsoleQuery(
      <CatalogVersionPicker
        versions={versions}
        currentVersion="0.0.1"
        originalPluginUniqueIdentifier="installed-id"
        category="tool"
        trigger={<span>0.0.1</span>}
      />,
    )

    fireEvent.click(screen.getByTestId('catalog-version-0.0.2'))

    await waitFor(() => {
      expect(switchCatalogVersion).toHaveBeenCalledWith('newer', 'installed-id')
    })
    expect(refreshPluginList).toHaveBeenCalledWith({ category: 'tool' })
    expect(handleInstallTaskStart).not.toHaveBeenCalled()
  })

  it('updates an installed plugin to the latest listed catalog version', async () => {
    renderWithConsoleQuery(
      <CatalogVersionPicker
        versions={versions}
        currentVersion="0.0.1"
        originalPluginUniqueIdentifier="installed-id"
        category="tool"
        trigger={<span>0.0.1</span>}
      />,
    )

    fireEvent.click(screen.getByRole('button', { name: 'plugin.detailPanel.operation.update' }))

    await waitFor(() => {
      expect(switchCatalogVersion).toHaveBeenCalledWith('newer', 'installed-id')
    })
  })

  it('does not switch to the current version or an unlisted version', () => {
    renderWithConsoleQuery(
      <CatalogVersionPicker
        versions={versions}
        currentVersion="0.0.1"
        originalPluginUniqueIdentifier="installed-id"
        category="tool"
        trigger={<span>0.0.1</span>}
      />,
    )

    fireEvent.click(screen.getByTestId('catalog-version-0.0.1'))
    fireEvent.click(screen.getByTestId('catalog-version-0.0.3'))

    expect(switchCatalogVersion).not.toHaveBeenCalled()
  })
})
