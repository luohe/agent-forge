import type { PluginCatalogDetail, PluginCatalogEntry } from '@/service/plugin-catalog'
import { fireEvent, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { renderWithConsoleQuery } from '@/test/console/query-data'
import { MyPluginsDialog } from '../my-plugins-dialog'

const entry: PluginCatalogEntry = {
  id: 'entry-1',
  org: 'org',
  name: 'plugin',
  version: '1.0.0',
  category: 'tool',
  label: { en_US: 'Demo Plugin' },
  description: { en_US: 'A plugin' },
  icon: null,
  tags: [],
  memory: 0,
  permissions: [],
  domains: [],
  status: 'unlisted',
  uploader_id: 'user-1',
  created_at: null,
  updated_at: null,
}

const detail: PluginCatalogDetail = {
  ...entry,
  capabilities: {},
  readme: '',
  author: 'author',
  minimum_dify_version: null,
  versions: [{ id: entry.id, version: entry.version, status: 'unlisted', created_at: null }],
}

vi.mock('@/app/components/base/markdown', () => ({
  Markdown: () => null,
}))

vi.mock('@/hooks/use-i18n', () => ({
  useRenderI18nObject: () => (value?: Record<string, string>) => value?.en_US ?? '',
}))

vi.mock('@/service/plugin-catalog', async () => {
  const actual = await vi.importActual<typeof import('@/service/plugin-catalog')>('@/service/plugin-catalog')
  return {
    ...actual,
    useMyCatalogInfinite: () => ({
      data: {
        pages: [{
          data: [entry],
          summary: { total: 1, tool: 1, trigger: 0, unlisted: 1 },
        }],
      },
      hasNextPage: false,
      isFetchingNextPage: false,
      fetchNextPage: vi.fn(),
      isPending: false,
    }),
    useCatalogMutations: () => ({
      unlist: { mutate: vi.fn(), isPending: false },
      relist: { mutate: vi.fn(), isPending: false },
      remove: { mutate: vi.fn(), isPending: false },
      install: { mutate: vi.fn(), isPending: false },
    }),
    useCatalogDetail: (id: string | null) => ({
      data: id ? detail : undefined,
    }),
  }
})

const renderDialog = () => renderWithConsoleQuery(<MyPluginsDialog open onClose={vi.fn()} />)

const pressEscape = () => {
  fireEvent.keyDown(document, { key: 'Escape' })
}

describe('MyPluginsDialog delete confirmation', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('closes only the delete confirmation when Escape is pressed from the list', async () => {
    renderDialog()

    fireEvent.click(screen.getByRole('button', { name: '删除' }))
    expect(await screen.findByRole('heading', { name: '删除版本' })).toBeInTheDocument()

    pressEscape()

    await waitFor(() => {
      expect(screen.queryByRole('heading', { name: '删除版本' })).not.toBeInTheDocument()
    })
    expect(screen.getByRole('heading', { name: '我的插件' })).toBeInTheDocument()
  })

  it('keeps the plugin list and detail open when Escape cancels a delete started from the detail', async () => {
    renderDialog()

    fireEvent.click(screen.getByRole('button', { name: '详情' }))
    fireEvent.click(await screen.findByRole('button', { name: '删除此版本' }))
    expect(await screen.findByRole('heading', { name: '删除版本' })).toBeInTheDocument()

    pressEscape()

    await waitFor(() => {
      expect(screen.queryByRole('heading', { name: '删除版本' })).not.toBeInTheDocument()
    })
    expect(screen.getByRole('button', { name: '删除此版本' })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: '我的插件', hidden: true })).toBeInTheDocument()
  })
})
