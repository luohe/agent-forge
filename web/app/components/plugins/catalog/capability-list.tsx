'use client'

import { useState } from 'react'

import { cn } from '@langgenius/dify-ui/cn'
import { useRenderI18nObject } from '@/hooks/use-i18n'
import type { PluginCatalogCapability } from '@/service/plugin-catalog'

type CapabilityListProps = {
  title: string
  items: PluginCatalogCapability[]
}

/** 工具 / 事件折叠列表：默认收成一行，点开展开描述 + 参数。多条目不爆屏。 */
export function CapabilityList({ title, items }: CapabilityListProps) {
  const [openIndex, setOpenIndex] = useState<number | null>(null)
  const getI18n = useRenderI18nObject()

  return (
    <div className="mt-[18px] flex flex-col gap-1.5">
      <div className="system-xs-semibold-uppercase tracking-wide text-text-secondary">{title}</div>
      {items.map((item, index) => {
        const open = openIndex === index
        return (
          <div
            key={item.name}
            className={cn(
              'rounded-lg border-[0.5px] border-components-panel-border bg-components-panel-bg transition-colors hover:border-divider-deep',
              open && 'hover:border-components-panel-border',
            )}
          >
            <button
              type="button"
              className="flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left"
              onClick={() => setOpenIndex(open ? null : index)}
            >
              <span className="min-w-0 truncate system-xs-medium text-text-primary">{getI18n(item.label) || item.name}</span>
              <span className="min-w-0 truncate font-mono system-xs-regular text-text-quaternary">{item.name}</span>
              <span
                className={cn(
                  'ml-auto i-ri-arrow-down-s-line size-3 shrink-0 text-text-quaternary transition-transform',
                  open && 'rotate-180',
                )}
                aria-hidden="true"
              />
            </button>
            {open && (
              <div className="border-t border-divider-subtle bg-background-section px-2.5 py-2">
                {getI18n(item.description) && (
                  <p className="system-xs-regular leading-[1.6] text-text-secondary">{getI18n(item.description)}</p>
                )}
                {item.parameters.length > 0 && (
                  <div className="mt-1.5 flex flex-col">
                    {item.parameters.map((param) => (
                      <div key={param.name} className="flex items-center gap-2 border-t border-dashed border-components-panel-border py-1 first:border-none system-xs-regular">
                        <span className="font-mono text-text-primary">{param.name}</span>
                        <span className="text-text-quaternary">{param.type}</span>
                        {param.required && <span className="text-[10px] text-text-warning">必填</span>}
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}
          </div>
        )
      })}
    </div>
  )
}
