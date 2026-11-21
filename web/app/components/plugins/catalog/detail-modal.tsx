'use client'

import { Dialog, DialogContent } from '@langgenius/dify-ui/dialog'
import { Markdown } from '@/app/components/base/markdown'
import { useRenderI18nObject } from '@/hooks/use-i18n'
import { CapabilityList } from './capability-list'
import { CatalogIcon } from './catalog-icon'
import { MetaList } from './meta-list'
import { useCatalogDetail } from '@/service/plugin-catalog'

type DetailModalProps = {
  entryId: string | null
  onClose: () => void
}

/** 详情大弹窗：头部 + 左侧 README 文章 + 右侧侧栏（元信息 / 能力）。 */
export function DetailModal({ entryId, onClose }: DetailModalProps) {
  const { data: detail } = useCatalogDetail(entryId)
  const getI18n = useRenderI18nObject()

  return (
    <Dialog open={!!entryId} onOpenChange={(open) => { if (!open) onClose() }}>
      <DialogContent className="flex h-[88vh] w-[960px] max-w-[calc(100vw-2rem)] flex-col overflow-hidden rounded-2xl p-0">
        {detail && (
          <>
            <header className="border-b border-divider-subtle px-6 py-4">
              <div className="flex items-start gap-3">
                <CatalogIcon
                  id={detail.id}
                  name={getI18n(detail.label) || detail.name}
                  className="size-12 rounded-xl border border-components-panel-border-subtle object-cover"
                />
                <div className="min-w-0 grow">
                  <h2 className="system-xl-semibold text-text-primary">{getI18n(detail.label) || detail.name}</h2>
                  <div className="system-xs-regular font-mono text-text-tertiary">{detail.org}/{detail.name}</div>
                  <div className="mt-1 flex items-center gap-2 system-xs-regular text-text-tertiary">
                    <span className={detail.status === 'listed' ? 'text-text-success' : 'text-text-warning'}>
                      {detail.status === 'listed' ? '已上架' : '已下架'}
                    </span>
                    <span>v{detail.version}</span>
                    <span>{detail.category === 'tool' ? '工具' : '触发器'}</span>
                  </div>
                </div>
              </div>
              {getI18n(detail.description) && (
                <p className="mt-2 system-sm-regular text-text-secondary">{getI18n(detail.description)}</p>
              )}
              <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 system-xs-regular text-text-tertiary">
                <span>author <b className="text-text-primary">{detail.author}</b></span>
                <span>最低 Dify <b className="text-text-primary">{detail.minimum_dify_version ?? '未声明'}</b></span>
                {detail.tags.length > 0 && <span>标签 <b className="text-text-primary">{detail.tags.join('、')}</b></span>}
              </div>
            </header>

            <div className="flex min-h-0 grow">
              <main className="min-w-0 grow overflow-y-auto px-6 py-4">
                <Markdown content={detail.readme ?? ''} />
              </main>
              <aside className="w-[300px] shrink-0 overflow-y-auto border-l border-divider-subtle bg-background-section-burn px-4 py-4">
                <div className="system-sm-semibold-uppercase text-text-secondary">元信息</div>
                <MetaList detail={detail} />
                {detail.capabilities.tools?.length ? (
                  <div className="mt-4">
                    <CapabilityList title={`工具 · ${detail.capabilities.tools.length} 个`} items={detail.capabilities.tools} />
                  </div>
                ) : null}
                {detail.capabilities.events?.length ? (
                  <div className="mt-4">
                    <CapabilityList title={`事件 · ${detail.capabilities.events.length} 个`} items={detail.capabilities.events} />
                  </div>
                ) : null}
              </aside>
            </div>
          </>
        )}
      </DialogContent>
    </Dialog>
  )
}
