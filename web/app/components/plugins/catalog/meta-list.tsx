'use client'

import { useState } from 'react'

import { formatFileSize } from '@/utils/format'
import type { PluginCatalogDetail } from '@/service/plugin-catalog'

const MAX_DOMAINS_SHOWN = 3

/** 详情侧栏元信息（版本/类别/author/最大内存/权限/访问域名）。访问域名 0 个显示「未发现出网调用」，>3 个折叠。 */
export function MetaList({ detail }: { detail: PluginCatalogDetail }) {
  const [domainsOpen, setDomainsOpen] = useState(false)
  const domains = detail.domains ?? []
  const shown = domainsOpen ? domains : domains.slice(0, MAX_DOMAINS_SHOWN)

  const rows: [string, string][] = [
    ['版本', `v${detail.version}`],
    ['类别', detail.category === 'tool' ? '工具' : '触发器'],
    ['author', detail.author],
    ['最大内存', String(formatFileSize(detail.memory))],
    ['权限', detail.permissions.length ? detail.permissions.join('、') : '—'],
  ]

  return (
    <div className="rounded-[10px] border-[0.5px] border-components-panel-border bg-components-panel-bg px-3">
      {rows.map(([key, value]) => (
        <div
          key={key}
          className="flex items-baseline justify-between gap-3 border-t border-dashed border-components-panel-border py-1.5 first:border-none"
        >
          <span className="shrink-0 system-xs-regular text-text-tertiary">{key}</span>
          <span className="system-xs-medium text-text-primary text-right break-all">{value}</span>
        </div>
      ))}
      <div className="flex items-start justify-between gap-3 border-t border-dashed border-components-panel-border py-1.5">
        <span className="shrink-0 system-xs-regular text-text-tertiary">访问域名</span>
        <div className="min-w-0 text-right">
          {domains.length === 0 && (
            <span className="system-xs-medium text-text-primary">未发现出网调用</span>
          )}
          {domains.length > 0 && domains.length <= MAX_DOMAINS_SHOWN && (
            <span className="system-xs-medium text-text-primary break-all">{domains.join('、')}</span>
          )}
          {domains.length > MAX_DOMAINS_SHOWN && (
            <div className="flex flex-col items-end gap-0.5">
              {shown.map((domain, index) => (
                <span key={`${domain}-${index}`} className="system-xs-medium text-text-primary break-all">{domain}</span>
              ))}
              <button
                type="button"
                className="system-xs-regular text-text-accent hover:text-text-accent-secondary"
                onClick={() => setDomainsOpen((value) => !value)}
              >
                {domainsOpen ? '收起' : `展开其余 ${domains.length - MAX_DOMAINS_SHOWN} 个`}
              </button>
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
