import { cn } from '@langgenius/dify-ui/cn'
import { RiExchange2Fill } from '@remixicon/react'
import * as React from 'react'
import {
  BubbleTextMod,
  ChatBot,
  ListSparkle,
  Logic,
} from '@/app/components/base/icons/src/vender/solid/communication'
import { AppModeEnum } from '@/types/app'

type AppTypeIconProps = {
  type: string
  style?: React.CSSProperties
  className?: string
  wrapperClassName?: string
}

export const AppTypeIcon = React.memo(
  ({ type, className, wrapperClassName, style }: AppTypeIconProps) => {
    const wrapperClassNames = cn(
      'inline-flex size-5 items-center justify-center rounded-md border border-divider-regular',
      wrapperClassName,
    )
    const iconClassNames = cn('size-3.5 text-components-avatar-shape-fill-stop-100', className)
    if (type === AppModeEnum.CHAT) {
      return (
        <div style={style} className={cn(wrapperClassNames, 'bg-components-icon-bg-blue-solid')}>
          <ChatBot className={iconClassNames} />
        </div>
      )
    }
    if (type === AppModeEnum.AGENT_CHAT) {
      return (
        <div style={style} className={cn(wrapperClassNames, 'bg-components-icon-bg-violet-solid')}>
          <Logic className={iconClassNames} />
        </div>
      )
    }
    if (type === AppModeEnum.ADVANCED_CHAT) {
      return (
        <div
          style={style}
          className={cn(wrapperClassNames, 'bg-components-icon-bg-blue-light-solid')}
        >
          <BubbleTextMod className={iconClassNames} />
        </div>
      )
    }
    if (type === AppModeEnum.WORKFLOW) {
      return (
        <div style={style} className={cn(wrapperClassNames, 'bg-components-icon-bg-indigo-solid')}>
          <RiExchange2Fill className={iconClassNames} />
        </div>
      )
    }
    if (type === AppModeEnum.COMPLETION) {
      return (
        <div style={style} className={cn(wrapperClassNames, 'bg-components-icon-bg-teal-solid')}>
          <ListSparkle className={iconClassNames} />
        </div>
      )
    }
    return null
  },
)
