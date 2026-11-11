'use client'

import { cn } from '@langgenius/dify-ui/cn'
import {
  MARKETPLACE_HERO_DISABLED_CATEGORIES,
  MARKETPLACE_HERO_EXCLUDE_CATEGORIES,
  MARKETPLACE_HERO_FALLBACK_CATEGORY,
} from './constants'
import PluginTypeSwitch from './plugin-type-switch'
import SearchBoxWrapper from './search-box/search-box-wrapper'

type StickySearchAndSwitchWrapperProps = {
  pluginTypeSwitchClassName?: string
}

const StickySearchAndSwitchWrapper = ({
  pluginTypeSwitchClassName,
}: StickySearchAndSwitchWrapperProps) => {
  const hasCustomTopClass = pluginTypeSwitchClassName?.includes('top-')

  return (
    <div
      className={cn(
        'mt-4 bg-background-body',
        hasCustomTopClass && 'sticky z-10',
        pluginTypeSwitchClassName,
      )}
    >
      <SearchBoxWrapper />
      <PluginTypeSwitch
        excludeCategories={MARKETPLACE_HERO_EXCLUDE_CATEGORIES}
        disabledCategories={MARKETPLACE_HERO_DISABLED_CATEGORIES}
        fallbackCategory={MARKETPLACE_HERO_FALLBACK_CATEGORY}
      />
    </div>
  )
}

export default StickySearchAndSwitchWrapper
