'use client'

import { useState, type ReactNode } from 'react'

import { Dialog, DialogContent } from '@langgenius/dify-ui/dialog'
import { cn } from '@langgenius/dify-ui/cn'
import { Markdown } from '@/app/components/base/markdown'
import { useRenderI18nObject } from '@/hooks/use-i18n'
import { useCatalogDetail } from '@/service/plugin-catalog'
import { CapabilityList } from './capability-list'
import type { CatalogDeleteTarget } from './catalog-delete-confirm'
import { CatalogIcon } from './catalog-icon'
import { MetaList } from './meta-list'

type DetailModalProps = {
  entryId: string | null
  onClose: () => void
  /** 只在「我的插件」里打开时允许删已下架版本。内部市场不传。 */
  allowDelete?: boolean
  onAskDelete?: (target: CatalogDeleteTarget) => void
  /** 放在本弹窗里，Esc 只关确认，不会把详情和外层列表一起关掉。 */
  deleteConfirm?: ReactNode
}

/** 详情大弹窗：头部 + 左侧 README 文章 + 右侧侧栏（元信息 / 能力）。 */
export function DetailModal({ entryId, onClose, allowDelete = false, onAskDelete, deleteConfirm }: DetailModalProps) {
  const [selectedId, setSelectedId] = useState(entryId)
  const [openedEntryId, setOpenedEntryId] = useState(entryId)
  if (entryId !== openedEntryId) {
    setOpenedEntryId(entryId)
    setSelectedId(entryId)
  }
  const { data: detail } = useCatalogDetail(selectedId)
  const getI18n = useRenderI18nObject()
  const label = detail ? (getI18n(detail.label) || detail.name) : ''
  const listed = detail?.status === 'listed'

  return (
    <Dialog open={!!entryId} onOpenChange={(open) => { if (!open) onClose() }}>
      <DialogContent className="flex h-[88vh] w-[960px] max-w-[calc(100vw-2rem)] flex-col overflow-hidden rounded-2xl p-0 shadow-xl">
        {detail && (
          <>
            <header className="relative border-b border-components-panel-border px-7 pt-6 pb-4">
              <button
                type="button"
                aria-label="关闭"
                className="absolute top-3.5 right-3.5 flex size-8 items-center justify-center rounded-lg text-text-quaternary transition-colors hover:bg-state-base-hover hover:text-text-secondary"
                onClick={onClose}
              >
                <span aria-hidden className="i-ri-close-line size-5" />
              </button>
              <div className="flex items-start gap-3 pr-8">
                <CatalogIcon icon={detail.icon} name={label} className="size-12" />
                <div className="min-w-0">
                  <h2 className="system-xl-semibold text-text-primary">{label}</h2>
                  <div className="font-mono system-xs-regular text-text-quaternary">{detail.org}/{detail.name}</div>
                  <div className="mt-2 flex items-center gap-2 system-xs-regular text-text-quaternary">
                    <span className={cn('inline-flex items-center gap-1.5', listed ? 'text-text-success' : 'text-text-warning')}>
                      <span className="size-1.5 rounded-full bg-current" aria-hidden="true" />
                      {listed ? '已上架' : '已下架'}
                    </span>
                    <span>v{detail.version}</span>
                    <span>{detail.category === 'tool' ? '工具' : '触发器'}</span>
                  </div>
                </div>
              </div>
              {getI18n(detail.description) && (
                <p className="mt-2.5 system-sm-regular leading-relaxed text-text-secondary">{getI18n(detail.description)}</p>
              )}
              <div className="mt-2.5 flex flex-wrap gap-x-4 gap-y-1 system-xs-regular text-text-quaternary">
                <span>author <b className="font-semibold text-text-primary">{detail.author}</b></span>
                <span>最低 Dify <b className="font-semibold text-text-primary">{detail.minimum_dify_version ?? '未声明'}</b></span>
                {detail.tags.length > 0 && <span>标签 <b className="font-semibold text-text-primary">{detail.tags.join('、')}</b></span>}
              </div>
            </header>

            <div className="flex min-h-0 grow">
              <main className="min-w-0 grow overflow-y-auto px-7 py-5">
                <Markdown content={detail.readme ?? ''} className="text-[13px]! leading-[1.7]" />
              </main>
              <aside className="w-[300px] shrink-0 overflow-y-auto border-l border-components-panel-border bg-background-section px-5 py-5">
                <div className="system-xs-semibold-uppercase tracking-wide text-text-secondary">版本</div>
                <div className="mt-2 flex flex-col gap-1">
                  {(detail.versions ?? []).map((item) => (
                    <button
                      key={item.id}
                      type="button"
                      aria-pressed={item.id === detail.id}
                      className={cn(
                        'flex items-center justify-between rounded-md px-2 py-1.5 text-left system-xs-regular',
                        item.id === detail.id ? 'bg-components-panel-bg text-text-primary' : 'text-text-tertiary hover:bg-state-base-hover',
                      )}
                      onClick={() => setSelectedId(item.id)}
                    >
                      <span>v{item.version}</span>
                      <span>{item.status === 'listed' ? '已上架' : '已下架'}</span>
                    </button>
                  ))}
                </div>
                <p className="mt-2 system-xs-regular text-text-quaternary">已上架的版本不能覆盖，也不能删除。下架后可以删除。</p>
                {allowDelete && !listed && onAskDelete && (
                  <button
                    type="button"
                    className="mt-2 system-xs-regular text-text-destructive"
                    onClick={() => onAskDelete({
                      id: detail.id,
                      label,
                      version: detail.version,
                      closeDetail: true,
                    })}
                  >
                    删除此版本
                  </button>
                )}
                <div className="mt-5 system-xs-semibold-uppercase tracking-wide text-text-secondary">元信息</div>
                <div className="mt-2">
                  <MetaList detail={detail} />
                </div>
                {detail.capabilities.tools?.length ? (
                  <CapabilityList title={`工具 · ${detail.capabilities.tools.length} 个`} items={detail.capabilities.tools} />
                ) : null}
                {detail.capabilities.events?.length ? (
                  <CapabilityList title={`事件 · ${detail.capabilities.events.length} 个`} items={detail.capabilities.events} />
                ) : null}
              </aside>
            </div>
          </>
        )}
      </DialogContent>
      {deleteConfirm}
    </Dialog>
  )
}
