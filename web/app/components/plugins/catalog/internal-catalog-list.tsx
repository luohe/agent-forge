'use client'

import { useEffect, useMemo, useRef, useState } from 'react'

import type { InstallPackageResponse, PluginDetail } from '@/app/components/plugins/types'
import { Button } from '@langgenius/dify-ui/button'

import CardMoreInfo from '@/app/components/plugins/card/card-more-info'
import { useTags } from '@/app/components/plugins/hooks'
import useRefreshPluginList from '@/app/components/plugins/install-plugin/hooks/use-refresh-plugin-list'
import { PluginCategoryEnum } from '@/app/components/plugins/types'
import { useRenderI18nObject } from '@/hooks/use-i18n'
import {
  useCatalogListInfinite,
  useCatalogMutations,
  type PluginCatalogCategory,
  type PluginCatalogEntry,
} from '@/service/plugin-catalog'
import { useAllInstalledPlugins, usePluginTaskList } from '@/service/use-plugins'
import { CatalogIcon } from './catalog-icon'
import { DetailModal } from './detail-modal'

const CATEGORY_LABEL: Record<PluginCatalogCategory, string> = { tool: '工具', trigger: '触发器' }

const CARD_CLASS = 'flex h-full flex-col rounded-xl border-[0.5px] border-divider-solid bg-components-panel-bg p-4 transition-colors hover:border-divider-solid-alt'
type InternalCatalogListProps = {
  category: PluginCatalogCategory
  showHeading?: boolean
  keywords?: string
  tags?: string[]
}

/** 内部目录：每个插件只显示已上架的最新版本。工作空间已经装过这个插件就不再提供安装，更新显示在已安装卡片上。 */
export function InternalCatalogList({
  category,
  showHeading = false,
  keywords = '',
  tags = [],
}: InternalCatalogListProps) {
  const { data, isLoading, hasNextPage, isFetchingNextPage, fetchNextPage } = useCatalogListInfinite(category)
  const { install } = useCatalogMutations()
  const { refreshPluginList } = useRefreshPluginList()
  const getI18n = useRenderI18nObject()
  const { getTagLabel } = useTags()
  const [hiddenIds, setHiddenIds] = useState<Set<string>>(() => new Set())
  const [detailId, setDetailId] = useState<string | null>(null)
  const acknowledgedInstalledIds = useRef(new Set<string>())
  const pluginCategory = category === 'trigger' ? PluginCategoryEnum.trigger : PluginCategoryEnum.tool
  const { handleInstallTaskStart } = usePluginTaskList(pluginCategory)
  const { data: installedPlugins } = useAllInstalledPlugins(pluginCategory)
  const installedIds = useMemo(() => installedPluginIds(installedPlugins ?? []), [installedPlugins])
  const query = keywords.trim().toLowerCase()
  const listed = data?.pages.flatMap((page) => page.data) ?? []
  const available = listed.filter((entry) => {
    return !hiddenIds.has(entry.id) && !installedIds.has(`${entry.org}/${entry.name}`)
  })
  const entries = available.filter((entry) => matchesCatalogEntry(entry, query, tags, getI18n))
  const filteredOut = (query.length > 0 || tags.length > 0) && available.length > 0 && entries.length === 0

  useEffect(() => {
    setHiddenIds((current) => {
      if (current.size === 0) return current
      const next = new Set(current)
      let changed = false
      for (const id of current) {
        const entry = listed.find((item) => item.id === id)
        if (!entry) continue
        const covered = installedIds.has(`${entry.org}/${entry.name}`)
        if (covered) {
          acknowledgedInstalledIds.current.add(id)
          continue
        }
        if (!acknowledgedInstalledIds.current.has(id)) continue
        next.delete(id)
        acknowledgedInstalledIds.current.delete(id)
        changed = true
      }
      return changed ? next : current
    })
  }, [installedIds, listed])

  const handleInstall = (entry: PluginCatalogEntry) => {
    setHiddenIds((current) => new Set(current).add(entry.id))
    install.mutate(entry.id, {
      onSuccess: (result) => {
        // 异步安装由任务完成时的 refreshPluginList 刷新工具提供方。
        // 同步安装（all_installed）不会进入任务列表，必须在这里刷新，否则详情里的配置要等整页重载。
        if (isInstallPackageResponse(result) && !result.all_installed) {
          handleInstallTaskStart(result)
          return
        }
        refreshPluginList({ category: pluginCategory })
      },
      onError: () => {
        setHiddenIds((current) => {
          const next = new Set(current)
          next.delete(entry.id)
          return next
        })
      },
    })
  }

  return (
    <div className="flex flex-col py-4">
      {showHeading && (
        <h2 className="mb-4 system-md-semibold text-text-primary">内部市场</h2>
      )}
      {isLoading && (
        <div className="system-sm-regular text-text-quaternary">加载中…</div>
      )}
      {!isLoading && entries.length === 0 && (
        <div className="rounded-xl border-[0.5px] border-dashed border-divider-solid bg-components-panel-bg px-6 py-6 text-center text-[13px] text-text-quaternary">
          {filteredOut
            ? `没有符合条件的${CATEGORY_LABEL[category]}`
            : emptyCatalogMessage(category, listed.length, installedPlugins?.length ?? 0)}
        </div>
      )}
      {entries.length > 0 && (
        <div className="grid grid-cols-1 gap-4 min-[721px]:grid-cols-2 min-[1081px]:grid-cols-3">
          {entries.map((entry) => {
            const label = getI18n(entry.label) || entry.name
            return (
              <div key={entry.id} className={CARD_CLASS}>
                <div className="mb-2 flex items-start gap-4">
                  <CatalogIcon icon={entry.icon} name={label} />
                  <div className="flex min-w-0 grow flex-col gap-0.5">
                    <div className="flex h-5 min-w-0 items-center">
                      <div className="truncate system-md-medium text-text-primary">{label}</div>
                    </div>
                    <div className="truncate font-mono system-xs-regular text-text-quaternary">{entry.org}/{entry.name}</div>
                  </div>
                </div>
                <p className="line-clamp-2 min-h-9 grow system-xs-regular leading-[18px] text-text-secondary">
                  {getI18n(entry.description)}
                </p>
                <div className="mt-3 flex items-center justify-between gap-2 border-t border-dashed border-divider-deep pt-3">
                  <div className="min-w-0 flex-1">
                    <CardMoreInfo tags={entry.tags.map(getTagLabel)} variant="marketplace" />
                  </div>
                  <div className="flex shrink-0 gap-2">
                    <Button
                      variant="secondary"
                      size="small"
                      onClick={() => setDetailId(entry.id)}
                    >
                      详情
                    </Button>
                    <Button
                      variant="secondary"
                      size="small"
                      onClick={() => handleInstall(entry)}
                    >
                      安装
                    </Button>
                  </div>
                </div>
              </div>
            )
          })}
        </div>
      )}
      <DetailModal entryId={detailId} onClose={() => setDetailId(null)} />
      {hasNextPage && (
        <div className="flex justify-center pt-4">
          <Button variant="secondary" loading={isFetchingNextPage} onClick={() => fetchNextPage()}>加载更多</Button>
        </div>
      )}
    </div>
  )
}

function matchesCatalogEntry(
  entry: PluginCatalogEntry,
  query: string,
  tags: string[],
  getI18n: (text: Record<string, string>) => string,
) {
  if (tags.length > 0 && !tags.some((tag) => entry.tags.includes(tag)))
    return false
  if (!query)
    return true
  const fields = [
    entry.name,
    entry.org,
    `${entry.org}/${entry.name}`,
    getI18n(entry.label),
    getI18n(entry.description),
  ]
  return fields.some((field) => field.toLowerCase().includes(query))
}

function emptyCatalogMessage(category: PluginCatalogCategory, listedCount: number, installedCount: number) {
  const label = CATEGORY_LABEL[category]
  if (listedCount > 0)
    return `已上架的${label}已经安装在当前工作空间，这里只显示还没安装的。`
  if (installedCount > 0)
    return `没有待安装的${label}。已经安装的在上方列表里。`
  return `内部市场还没有已上架的${label}。`
}

function installedPluginIds(plugins: PluginDetail[]) {
  const ids = new Set<string>()
  for (const plugin of plugins) {
    if (plugin.plugin_id)
      ids.add(plugin.plugin_id)
    const author = plugin.declaration?.author
    const name = plugin.declaration?.name
    if (author && name)
      ids.add(`${author}/${name}`)
  }
  return ids
}

function isInstallPackageResponse(value: unknown): value is InstallPackageResponse {
  return !!value && typeof value === 'object' && 'all_installed' in value && 'task_id' in value
}
