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

const CARD_CLASS = 'flex h-full flex-col rounded-xl border-[0.5px] border-divider-solid bg-components-panel-bg p-4 transition-colors hover:border-divider-solid-alt'
const PRIMARY_BUTTON_CLASS = 'inline-flex h-7 items-center justify-center gap-1 rounded-md bg-text-primary px-2.5 text-[13px] leading-none font-normal text-white transition-colors hover:bg-black'

/** 我的插件整页大弹窗：汇总 / 筛选 / 三列卡片 / 下架·重新上架·删除 / 详情。 */
export function MyPluginsDialog({ open, onClose }: MyPluginsDialogProps) {
  const [category, setCategory] = useState<PluginCatalogCategory | undefined>(undefined)
  const [uploadOpen, setUploadOpen] = useState(false)
  const [detailId, setDetailId] = useState<string | null>(null)
  const [pendingDelete, setPendingDelete] = useState<PluginCatalogEntry | null>(null)
  const getI18n = useRenderI18nObject()

  const { data, hasNextPage, isFetchingNextPage, fetchNextPage, isPending } = useMyCatalogInfinite(category)
  const { unlist, relist, remove } = useCatalogMutations()

  const entries = useMemo(() => data?.pages.flatMap((page) => page.data) ?? [], [data])

  const stats = data?.pages[0]?.summary ?? { total: 0, tool: 0, trigger: 0, unlisted: 0 }
  const pendingLabel = pendingDelete ? (getI18n(pendingDelete.label) || pendingDelete.name) : ''

  return (
    <>
      <Dialog open={open} onOpenChange={(value) => { if (!value) onClose() }}>
        <DialogContent className="left-0 top-0 h-full max-h-none w-full max-w-none translate-x-0 translate-y-0 scale-100 overflow-hidden rounded-none border-none bg-background-section p-0 shadow-none">
          <button
            type="button"
            aria-label="关闭"
            className="absolute top-5 right-5 z-10 flex size-8 items-center justify-center rounded-md text-text-quaternary transition-colors hover:bg-state-base-hover hover:text-text-secondary"
            onClick={onClose}
          >
            <span aria-hidden className="i-ri-close-line size-5" />
          </button>
          <div className="mx-auto flex h-full max-w-[1160px] flex-col px-6 pt-6 pb-8">
            <header className="mb-4 flex items-center justify-between gap-4 pr-10">
              <h1 className="title-3xl-semi-bold text-text-primary">我的插件</h1>
              <button type="button" className={PRIMARY_BUTTON_CLASS} onClick={() => setUploadOpen(true)}>
                <span aria-hidden className="i-ri-add-line size-3.5" />
                上传插件
              </button>
            </header>

            <div className="mb-4 flex items-center gap-3">
              <div className="inline-flex rounded-lg bg-background-default-dimmed p-0.5">
                {([
                  [undefined, '全部', stats.total],
                  ['tool', '工具', stats.tool],
                  ['trigger', '触发器', stats.trigger],
                ] as const).map(([value, label, count]) => (
                  <button
                    key={label}
                    type="button"
                    onClick={() => setCategory(value)}
                    className={cn(
                      'inline-flex h-7 items-center gap-1.5 rounded-md px-3 text-sm text-text-tertiary transition-colors',
                      category === value && 'bg-components-panel-bg font-medium text-text-primary shadow-xs',
                    )}
                  >
                    {label}
                    <span className={cn('tabular-nums text-xs', category === value ? 'text-text-tertiary' : 'text-text-quaternary')}>{count}</span>
                  </button>
                ))}
              </div>
              {stats.unlisted > 0 && (
                <span className="inline-flex h-7 items-center gap-1.5 px-1 text-sm text-text-warning">
                  已下架
                  <span className="tabular-nums text-xs">{stats.unlisted}</span>
                </span>
              )}
              {entries.length > 0 && (
                <div className="ml-auto hidden items-center gap-4 text-xs text-text-tertiary lg:flex">
                  <span className="inline-flex items-center gap-1.5">
                    <span className="size-1.5 rounded-full bg-text-success" aria-hidden="true" />
                    已上架 · 可被全站安装
                  </span>
                  <span className="inline-flex items-center gap-1.5">
                    <span className="size-1.5 rounded-full bg-text-warning" aria-hidden="true" />
                    已下架 · 仍可见，不再提供安装
                  </span>
                </div>
              )}
            </div>

            <div className="min-h-0 flex-1 overflow-y-auto">
              {isPending && entries.length === 0
                ? <div className="text-sm text-text-quaternary">加载中…</div>
                : entries.length === 0
                  ? (
                      <div className="flex h-full min-h-64 flex-col items-center justify-center px-6 text-center">
                        <div className="flex size-10 items-center justify-center rounded-full bg-background-default-dimmed text-text-quaternary">
                          <span aria-hidden className="i-ri-box-3-line size-5" />
                        </div>
                        <p className="mt-3 text-sm text-text-secondary">这个分类下还没有你上传的插件</p>
                        <p className="mt-1 text-xs text-text-quaternary">点右上角「上传插件」，选择 .difypkg 即可</p>
                      </div>
                    )
                  : (
                      <div className="grid grid-cols-1 gap-4 pb-4 min-[721px]:grid-cols-2 min-[1081px]:grid-cols-3">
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
                    )}
              {hasNextPage && (
                <div className="flex justify-center py-4">
                  <Button variant="secondary" loading={isFetchingNextPage} onClick={() => fetchNextPage()}>加载更多</Button>
                </div>
              )}
            </div>
          </div>
        </DialogContent>
      </Dialog>

      <UploadDialog
        open={uploadOpen}
        onClose={() => setUploadOpen(false)}
        onSuccess={(uploadedCategory) => {
          setUploadOpen(false)
          if (uploadedCategory === 'tool' || uploadedCategory === 'trigger')
            setCategory(uploadedCategory)
        }}
      />
      <DetailModal entryId={detailId} onClose={() => setDetailId(null)} />
      <Dialog open={!!pendingDelete} onOpenChange={(value) => { if (!value) setPendingDelete(null) }}>
        <DialogContent className="w-[420px] max-w-[calc(100vw-2rem)] rounded-xl p-0">
          <div className="px-6 pt-5 pb-1">
            <h2 className="system-xl-semibold text-text-primary">删除插件</h2>
          </div>
          <div className="px-6 py-2">
            <p className="system-sm-regular text-text-secondary">
              确定删除「{pendingLabel}」{pendingDelete ? `（${pendingDelete.org}/${pendingDelete.name}）` : ''}？
            </p>
            <p className="mt-1 system-xs-regular text-text-tertiary">删除后不可恢复；已安装实例不受影响。</p>
          </div>
          <div className="flex justify-end gap-2 border-t border-components-panel-border px-6 py-3">
            <Button variant="secondary" onClick={() => setPendingDelete(null)}>取消</Button>
            <Button
              variant="secondary"
              tone="destructive"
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
  const label = getI18n(entry.label) || entry.name
  return (
    <div className={CARD_CLASS}>
      <div className="mb-2 flex items-start gap-4">
        <CatalogIcon icon={entry.icon} name={label} />
        <div className="flex min-w-0 grow flex-col gap-0.5">
          <h3 className="truncate system-xl-medium text-text-primary">{label}</h3>
          <div className="truncate font-mono system-xs-regular text-text-quaternary">{entry.org}/{entry.name}</div>
        </div>
        <span className={cn('inline-flex shrink-0 items-center gap-1.5 system-xs-regular', unlisted ? 'text-text-warning' : 'text-text-success')}>
          <span className="size-1.5 rounded-full bg-current" aria-hidden="true" />
          {unlisted ? '已下架' : '已上架'}
        </span>
      </div>
      <p className="line-clamp-2 min-h-9 grow system-xs-regular leading-[18px] text-text-secondary">
        {getI18n(entry.description)}
      </p>
      <div className="mt-3 flex items-center justify-between gap-2 border-t border-dashed border-divider-deep pt-3">
        <span className="shrink-0 system-sm-regular text-text-quaternary">{CATEGORY_LABEL[entry.category]} · v{entry.version}</span>
        <div className="flex flex-wrap justify-end gap-2">
          <Button variant="secondary" size="small" onClick={onDetail}>详情</Button>
          {unlisted
            ? (
                <>
                  <Button variant="secondary" size="small" onClick={onRelist}>重新上架</Button>
                  <Button variant="secondary" size="small" tone="destructive" onClick={onDelete}>删除</Button>
                </>
              )
            : (
                <Button variant="secondary" size="small" tone="destructive" onClick={onUnlist}>下架</Button>
              )}
        </div>
      </div>
    </div>
  )
}
