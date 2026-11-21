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
    <div className="flex flex-col">
      {rows.map(([key, value]) => (
        <div
          key={key}
          className="flex items-baseline justify-between gap-2 border-b border-divider-subtle py-1.5 last:border-none"
        >
          <span className="shrink-0 system-xs-regular text-text-tertiary">{key}</span>
          <span className="system-xs-medium text-text-primary text-right">{value}</span>
        </div>
      ))}
      <div className="flex items-baseline justify-between gap-2 py-1.5">
        <span className="shrink-0 system-xs-regular text-text-tertiary">访问域名</span>
        <span className="system-xs-medium text-text-primary text-right">
          {domains.length === 0 ? '未发现出网调用' : shown.join('、')}
          {domains.length > MAX_DOMAINS_SHOWN && (
            <button
              type="button"
              className="ml-1 text-text-accent hover:text-text-accent-secondary"
              onClick={() => setDomainsOpen((value) => !value)}
            >
              {domainsOpen ? '收起' : `展开其余 ${domains.length - MAX_DOMAINS_SHOWN} 个`}
            </button>
          )}
        </span>
      </div>
    </div>
  )
}
