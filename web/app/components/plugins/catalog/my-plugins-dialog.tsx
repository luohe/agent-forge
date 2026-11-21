'use client'

import { useMemo, useState } from 'react'

import { Button } from '@langgenius/dify-ui/button'
import { Dialog, DialogContent } from '@langgenius/dify-ui/dialog'
import { cn } from '@langgenius/dify-ui/cn'
import { useRenderI18nObject } from '@/hooks/use-i18n'
import {
  useCatalogMutations,
  useMyCatalogInfinite,
  type PluginCatalogCategory,
  type PluginCatalogEntry,
} from '@/service/plugin-catalog'
import { CatalogIcon } from './catalog-icon'
import { DetailModal } from './detail-modal'
import { UploadDialog } from './upload-dialog'

type MyPluginsDialogProps = {
  open: boolean
  onClose: () => void
}

const CATEGORY_LABEL: Record<PluginCatalogCategory, string> = { tool: '工具', trigger: '触发器' }

/** 我的插件整页大弹窗：汇总 / 筛选 / 三列卡片 / 下架·重新上架·删除 / 详情。 */
export function MyPluginsDialog({ open, onClose }: MyPluginsDialogProps) {
  const [category, setCategory] = useState<PluginCatalogCategory | undefined>(undefined)
  const [uploadOpen, setUploadOpen] = useState(false)
  const [detailId, setDetailId] = useState<string | null>(null)
  const [pendingDelete, setPendingDelete] = useState<PluginCatalogEntry | null>(null)
  const getI18n = useRenderI18nObject()

  const { data, hasNextPage, isFetchingNextPage, fetchNextPage } = useMyCatalogInfinite(category)
  const { unlist, relist, remove } = useCatalogMutations()

  const entries = useMemo(() => data?.pages.flatMap((page) => page.data) ?? [], [data])

  const stats = data?.pages[0]?.summary ?? { total: 0, tool: 0, trigger: 0, unlisted: 0 }

  return (
    <>
      <Dialog open={open} onOpenChange={(value) => { if (!value) onClose() }}>
        <DialogContent className="left-0 top-0 h-full max-h-none w-full max-w-none translate-x-0 translate-y-0 scale-100 overflow-hidden rounded-none border-none bg-background-sidenav-bg p-0 shadow-none">
          <div className="mx-auto flex h-full max-w-[1160px] flex-col gap-4 overflow-y-auto px-6 py-6">
            <header className="flex items-start justify-between gap-4">
              <h1 className="title-2xl-semi-bold text-text-primary">我的插件</h1>
              <Button variant="primary" className="shrink-0 gap-0.5" onClick={() => setUploadOpen(true)}>
                <span aria-hidden className="i-ri-add-line size-4" />
                上传插件
              </Button>
            </header>

            <div className="flex gap-12">
              <Stat value={stats.total} label="总数" />
              <Stat value={stats.tool} label="工具" />
              <Stat value={stats.trigger} label="触发器" />
              <Stat value={stats.unlisted} label="已下架" warn={stats.unlisted > 0} />
            </div>

            <div className="flex items-center gap-3">
              {([undefined, 'tool', 'trigger'] as const).map((value) => (
                <button
                  key={value ?? 'all'}
                  type="button"
                  onClick={() => setCategory(value)}
                  className={cn(
                    'system-sm-regular rounded-lg px-3 py-1.5 text-text-tertiary',
                    category === value && 'bg-state-accent-hover text-text-secondary font-medium',
                  )}
                >
                  {value ? CATEGORY_LABEL[value] : '全部'}
                </button>
              ))}
            </div>

            <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
              {entries.map((entry) => (
                <CatalogCard
                  key={entry.id}
                  entry={entry}
                  onDetail={() => setDetailId(entry.id)}
                  onUnlist={() => unlist.mutate(entry.id)}
                  onRelist={() => relist.mutate(entry.id)}
                  onDelete={() => setPendingDelete(entry)}
                />
              ))}
            </div>
            {hasNextPage && (
              <div className="flex justify-center">
                <Button variant="secondary" loading={isFetchingNextPage} onClick={() => fetchNextPage()}>加载更多</Button>
              </div>
            )}
          </div>
        </DialogContent>
      </Dialog>

      <UploadDialog open={uploadOpen} onClose={() => setUploadOpen(false)} onSuccess={() => setUploadOpen(false)} />
      <DetailModal entryId={detailId} onClose={() => setDetailId(null)} />
      <Dialog open={!!pendingDelete} onOpenChange={(value) => { if (!value) setPendingDelete(null) }}>
        <DialogContent className="w-[420px] max-w-[calc(100vw-2rem)] rounded-2xl p-0">
          <div className="px-5 py-4">
            <h2 className="system-md-semibold text-text-primary">删除插件</h2>
            <p className="mt-2 system-sm-regular text-text-secondary">
              确定删除「{pendingDelete ? (getI18n(pendingDelete.label) || pendingDelete.name) : ''}」？删除后不可恢复，已安装实例不受影响。
            </p>
          </div>
          <div className="flex justify-end gap-2 border-t border-divider-subtle px-5 py-3">
            <Button variant="secondary" onClick={() => setPendingDelete(null)}>取消</Button>
            <Button
              variant="primary"
              loading={remove.isPending}
              onClick={() => {
                if (pendingDelete) {
                  remove.mutate(pendingDelete.id)
                  setPendingDelete(null)
                }
              }}
            >
              删除
            </Button>
          </div>
        </DialogContent>
      </Dialog>
    </>
  )
}

function Stat({ value, label, warn }: { value: number; label: string; warn?: boolean }) {
  return (
    <div className="flex flex-col gap-0.5">
      <div className={cn('title-xl-semi-bold tabular-nums', warn ? 'text-text-warning' : 'text-text-primary')}>{value}</div>
      <div className="system-xs-regular text-text-tertiary">{label}</div>
    </div>
  )
}

function CatalogCard({
  entry,
  onDetail,
  onUnlist,
  onRelist,
  onDelete,
}: {
  entry: PluginCatalogEntry
  onDetail: () => void
  onUnlist: () => void
  onRelist: () => void
  onDelete: () => void
}) {
  const unlisted = entry.status === 'unlisted'
  const getI18n = useRenderI18nObject()
  return (
    <div className="flex flex-col rounded-xl border-[0.5px] border-components-panel-border bg-components-panel-bg p-4">
      <div className="flex items-start gap-3">
        <CatalogIcon id={entry.id} name={getI18n(entry.label) || entry.name} className="size-10 rounded-lg border border-components-panel-border-subtle object-cover" />
        <div className="min-w-0 grow">
          <h3 className="system-md-medium text-text-primary truncate">{getI18n(entry.label) || entry.name}</h3>
          <div className="system-xs-regular font-mono text-text-tertiary truncate">{entry.org}/{entry.name}</div>
          <span className={cn('mt-1 inline-flex items-center gap-1 system-xs-medium', unlisted ? 'text-text-warning' : 'text-text-success')}>
            <span className="size-1.5 rounded-full bg-current" aria-hidden="true" />
            {unlisted ? '已下架' : '已上架'}
          </span>
        </div>
      </div>
      {getI18n(entry.description) && (
        <p className="mt-2 line-clamp-2 system-xs-regular text-text-secondary">{getI18n(entry.description)}</p>
      )}
      <div className="mt-3 flex items-center justify-between border-t border-dashed border-divider-deep pt-2.5">
        <span className="system-xs-regular text-text-tertiary">{CATEGORY_LABEL[entry.category]} · v{entry.version}</span>
        <div className="flex gap-2">
          <Button variant="secondary" size="small" onClick={onDetail}>详情</Button>
          {unlisted
            ? (
                <>
                  <Button variant="secondary" size="small" onClick={onRelist}>重新上架</Button>
                  <Button variant="secondary" size="small" onClick={onDelete} className="text-text-destructive">删除</Button>
                </>
              )
            : (
                <Button variant="secondary" size="small" onClick={onUnlist} className="text-text-destructive">下架</Button>
              )}
        </div>
      </div>
    </div>
  )
}
