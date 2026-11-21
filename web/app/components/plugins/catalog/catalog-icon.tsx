'use client'

import { useState } from 'react'

import Icon from '@/app/components/plugins/card/base/card-icon'
import { catalogIconUrl } from '@/service/plugin-catalog'

type CatalogIconProps = {
  icon: string | null
  name: string
  className?: string
}

const TINTS = [
  { background: '#e8f0fe', color: '#1d4ed8' },
  { background: '#fef3e8', color: '#b45309' },
  { background: '#e9f7ef', color: '#067647' },
  { background: '#f3e8ff', color: '#7e22ce' },
  { background: '#e8f6fe', color: '#0369a1' },
  { background: '#fee8ef', color: '#be185d' },
]

function tintFor(name: string) {
  let hash = 0
  for (let i = 0; i < name.length; i++)
    hash = (hash + name.charCodeAt(i)) % TINTS.length
  return TINTS[hash]!
}

/** 目录图标走标准插件卡片 Icon。没有图标或加载失败时退回首字母。 */
export function CatalogIcon({ icon, name, className }: CatalogIconProps) {
  const [error, setError] = useState(false)
  const letter = name.trim().charAt(0).toUpperCase() || '?'
  const src = catalogIconUrl(icon)

  if (!src || error) {
    return (
      <div
        className={`${className ?? ''} flex size-10 items-center justify-center rounded-md text-base font-semibold`}
        style={tintFor(name)}
      >
        {letter}
      </div>
    )
  }

  return (
    <>
      <img alt="" className="hidden" src={src} onError={() => setError(true)} />
      <Icon src={src} className={className} />
    </>
  )
}
