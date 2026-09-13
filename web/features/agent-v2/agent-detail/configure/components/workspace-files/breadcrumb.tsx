'use client'

import { cn } from '@langgenius/dify-ui/cn'
import { useTranslation } from 'react-i18next'

function getBreadcrumbItems(path: string) {
  const segments = path.split('/').filter(Boolean)
  return [
    { label: '', path: '' },
    ...segments.map((segment, index) => ({
      label: segment,
      path: segments.slice(0, index + 1).join('/'),
    })),
  ]
}

export function WorkspaceBreadcrumb({
  path,
  onPathChange,
}: {
  path: string
  onPathChange: (path: string) => void
}) {
  const { t } = useTranslation('agentV2')
  const items = getBreadcrumbItems(path)

  return (
    <nav
      aria-label={t(($) => $['agentDetail.configure.workspaceFiles.breadcrumbLabel'])}
      className="mb-1 flex min-w-0 items-center gap-0.5 border-y-[0.5px] border-divider-regular px-2.5 py-1"
    >
      {items.map((item, index) => (
        <div key={item.path || 'root'} className="contents">
          {index > 0 && (
            <span aria-hidden className="system-xs-regular text-divider-deep">
              /
            </span>
          )}
          <button
            type="button"
            aria-current={index === items.length - 1 ? 'page' : undefined}
            className={cn(
              'flex min-w-0 items-center gap-1 rounded-md px-1 py-0.5 text-text-tertiary hover:bg-state-base-hover focus-visible:ring-2 focus-visible:ring-state-accent-solid focus-visible:outline-hidden',
              index === items.length - 1 && 'text-text-secondary',
            )}
            onClick={() => onPathChange(item.path)}
          >
            <span aria-hidden className="i-ri-folder-3-line size-4 shrink-0" />
            <span className="truncate system-sm-regular">
              {item.label || t(($) => $['agentDetail.configure.workspaceFiles.root'])}
            </span>
          </button>
        </div>
      ))}
    </nav>
  )
}
