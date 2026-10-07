'use client'
import { cn } from '@langgenius/dify-ui/cn'
import { RiArrowRightUpLine } from '@remixicon/react'
import { useTranslation } from 'react-i18next'
import { buildIntegrationPath } from '@/app/components/integrations/routes'
import useTheme from '@/hooks/use-theme'
import Link from '@/next/link'
import { NoToolPlaceholder } from '../../base/icons/src/vender/other'
import { ToolType } from '../../workflow-shared/block-selector/types'

type Props = Readonly<{
  type?: ToolType
  isAgent?: boolean
}>

const getLink = (type?: ToolType) => {
  switch (type) {
    case ToolType.Custom:
      return buildIntegrationPath('custom-tool')
    case ToolType.MCP:
      return buildIntegrationPath('mcp')
    default:
      return buildIntegrationPath('custom-tool')
  }
}
const Empty = ({ type, isAgent }: Props) => {
  const { t } = useTranslation()
  const { theme } = useTheme()

  const hasLink = type === ToolType.Custom || type === ToolType.MCP
  const renderType = isAgent ? ('agent' as const) : type
  const hasTitle =
    renderType &&
    t(($) => $[`addToolModal.${renderType}.title`], { ns: 'tools' }) !==
      `addToolModal.${renderType}.title`
  const tipClassName = cn(
    'flex items-center text-[13px] leading-[18px] text-text-tertiary',
    hasLink && 'cursor-pointer hover:text-text-accent',
  )
  const tipContent = renderType && (
    <>
      {t(($) => $[`addToolModal.${renderType}.tip`], { ns: 'tools' })}{' '}
      {hasLink && <RiArrowRightUpLine className="ml-0.5 size-3" />}
    </>
  )

  return (
    <div className="flex flex-col items-center justify-center">
      <NoToolPlaceholder className={theme === 'dark' ? 'invert' : ''} />
      <div className="mt-2 mb-1 text-[13px] leading-[18px] font-medium text-text-primary">
        {hasTitle && renderType
          ? t(($) => $[`addToolModal.${renderType}.title`], { ns: 'tools' })
          : 'No tools available'}
      </div>
      {!!(!isAgent && hasTitle && renderType && hasLink) && (
        <Link href={getLink(type)} target="_blank" rel="noreferrer" className={tipClassName}>
          {tipContent}
        </Link>
      )}
      {!!(!isAgent && hasTitle && renderType && !hasLink) && (
        <div className={tipClassName}>{tipContent}</div>
      )}
    </div>
  )
}

export default Empty
