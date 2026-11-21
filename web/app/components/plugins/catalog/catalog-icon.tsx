'use client'

import { useState } from 'react'

import { catalogIconUrl } from '@/service/plugin-catalog'

type CatalogIconProps = {
  id: string
  name: string
  className?: string
}

/** 目录条目图标：加载失败（无 icon）时退化成首字母块。 */
export function CatalogIcon({ id, name, className }: CatalogIconProps) {
  const [error, setError] = useState(false)

  if (error) {
    return (
      <div className={`${className ?? ''} flex items-center justify-center bg-state-accent-hover font-medium text-text-accent`}>
        {name.charAt(0).toUpperCase()}
      </div>
    )
  }

  return <img className={className} src={catalogIconUrl(id)} alt="" onError={() => setError(true)} />
}
