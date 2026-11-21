'use client'

import { Button } from '@langgenius/dify-ui/button'

import { useRenderI18nObject } from '@/hooks/use-i18n'
import {
  useCatalogListInfinite,
  useCatalogMutations,
  type PluginCatalogCategory,
} from '@/service/plugin-catalog'
import { CatalogIcon } from './catalog-icon'

const CATEGORY_LABEL: Record<PluginCatalogCategory, string> = { tool: '工具', trigger: '触发器' }

/** 内部目录 Tab：全站已上架、类别=本页的插件，复用卡片形态，点装进当前工作空间。 */
export function InternalCatalogList({ category }: { category: PluginCatalogCategory }) {
  const { data, isLoading, hasNextPage, isFetchingNextPage, fetchNextPage } = useCatalogListInfinite(category)
  const { install } = useCatalogMutations()
  const getI18n = useRenderI18nObject()
  const entries = data?.pages.flatMap((page) => page.data) ?? []

  if (isLoading) {
    return <div className="p-4 system-xs-regular text-text-tertiary">加载中…</div>
  }
  if (entries.length === 0) {
    return <div className="p-4 system-xs-regular text-text-tertiary">内部目录暂无已上架的{CATEGORY_LABEL[category]}</div>
  }

  return (
    <div className="flex flex-col">
      <div className="grid grid-cols-1 gap-4 p-4 md:grid-cols-2 xl:grid-cols-3">
        {entries.map((entry) => (
          <div
            key={entry.id}
            className="flex flex-col gap-2 rounded-xl border-[0.5px] border-components-panel-border bg-components-panel-bg p-4"
          >
            <div className="flex items-center gap-3">
              <CatalogIcon
                id={entry.id}
                name={getI18n(entry.label) || entry.name}
                className="size-10 rounded-lg border border-components-panel-border-subtle object-cover"
              />
              <div className="min-w-0 grow">
                <div className="system-md-medium text-text-primary truncate">{getI18n(entry.label) || entry.name}</div>
                <div className="system-xs-regular font-mono text-text-tertiary truncate">{entry.org}/{entry.name}</div>
              </div>
            </div>
            {getI18n(entry.description) && (
              <p className="line-clamp-2 system-xs-regular text-text-secondary">{getI18n(entry.description)}</p>
            )}
            <Button
              variant="secondary"
              size="small"
              className="self-end"
              loading={install.isPending}
              onClick={() => install.mutate(entry.id)}
            >
              安装
            </Button>
          </div>
        ))}
      </div>
      {hasNextPage && (
        <div className="flex justify-center pb-4">
          <Button variant="secondary" loading={isFetchingNextPage} onClick={() => fetchNextPage()}>加载更多</Button>
        </div>
      )}
    </div>
  )
}
