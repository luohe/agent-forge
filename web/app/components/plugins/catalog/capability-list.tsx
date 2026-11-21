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
    <div className="flex flex-col gap-1.5">
      <div className="system-sm-semibold-uppercase text-text-secondary">{title}</div>
      {items.map((item, index) => {
        const open = openIndex === index
        return (
          <div key={item.name} className="rounded-lg border-[0.5px] border-components-panel-border bg-components-panel-bg">
            <button
              type="button"
              className="flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left"
              onClick={() => setOpenIndex(open ? null : index)}
            >
              <span className="system-sm-medium text-text-primary">{getI18n(item.label) || item.name}</span>
              <span className="system-xs-regular font-mono text-text-tertiary">{item.name}</span>
              <span className="ml-auto i-ri-arrow-down-s-line size-3.5 text-text-quaternary transition-transform" aria-hidden="true" />
            </button>
            {open && (
              <div className="border-t border-divider-subtle px-2.5 py-2">
                {getI18n(item.description) && (
                  <p className="system-xs-regular text-text-secondary">{getI18n(item.description)}</p>
                )}
                {item.parameters.length > 0 && (
                  <div className="mt-1.5 flex flex-col gap-0.5">
                    {item.parameters.map((param) => (
                      <div key={param.name} className="flex items-center gap-2 system-xs-regular">
                        <span className="font-mono text-text-primary">{param.name}</span>
                        <span className="text-text-tertiary">{param.type}</span>
                        {param.required && <span className="text-text-warning">必填</span>}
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
