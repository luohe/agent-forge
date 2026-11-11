'use client'
import type { ActivePluginType } from './constants'
import { cn } from '@langgenius/dify-ui/cn'
import {
  RiArchive2Line,
  RiBrain2Line,
  RiDatabase2Line,
  RiHammerLine,
  RiPuzzle2Line,
} from '@remixicon/react'
import { useSetAtom } from 'jotai'
import { Fragment, useEffect } from 'react'
import { useTranslation } from '#i18n'
import { Trigger as TriggerIcon } from '@/app/components/base/icons/src/vender/plugin'
import PluginIcon from '@/app/components/base/icons/src/vender/plugin/Plugin'
import { searchModeAtom, useActivePluginType } from './atoms'
import { PLUGIN_CATEGORY_WITH_COLLECTIONS, PLUGIN_TYPE_SEARCH_MAP } from './constants'

type PluginTypeSwitchProps = {
  className?: string
  variant?: 'default' | 'hero'
  /**
   * Categories hidden from the switch entirely.
   */
  excludeCategories?: ActivePluginType[]
  /**
   * Categories shown but grayed out and not clickable.
   */
  disabledCategories?: ActivePluginType[]
  /**
   * When the current category is excluded/disabled, fall back to this one.
   */
  fallbackCategory?: ActivePluginType
}
const PluginTypeSwitch = ({
  className,
  variant = 'default',
  excludeCategories,
  disabledCategories,
  fallbackCategory,
}: PluginTypeSwitchProps) => {
  const { t } = useTranslation()
  const [activePluginType, handleActivePluginTypeChange] = useActivePluginType()
  const setSearchMode = useSetAtom(searchModeAtom)
  const isHero = variant === 'hero'
  const iconClassName = 'mr-1.5 size-4'

  // If the current category is excluded/disabled (e.g. via URL param), switch to the fallback.
  useEffect(() => {
    if (!fallbackCategory) return
    const unavailable = new Set([...(excludeCategories ?? []), ...(disabledCategories ?? [])])
    if (unavailable.has(activePluginType)) handleActivePluginTypeChange(fallbackCategory)
  }, [activePluginType, excludeCategories, disabledCategories, fallbackCategory, handleActivePluginTypeChange])

  const options: Array<{
    value: ActivePluginType
    text: string
    icon: React.ReactNode | null
  }> = [
    {
      value: PLUGIN_TYPE_SEARCH_MAP.all,
      text: isHero
        ? t(($) => $['marketplace.allPlugins'], { ns: 'plugin' })
        : t(($) => $['category.all'], { ns: 'plugin' }),
      icon: isHero ? <PluginIcon className={iconClassName} /> : null,
    },
    {
      value: PLUGIN_TYPE_SEARCH_MAP.model,
      text: t(($) => $['category.models'], { ns: 'plugin' }),
      icon: <RiBrain2Line className={iconClassName} />,
    },
    {
      value: PLUGIN_TYPE_SEARCH_MAP.tool,
      text: t(($) => $['category.tools'], { ns: 'plugin' }),
      icon: <RiHammerLine className={iconClassName} />,
    },
    {
      value: PLUGIN_TYPE_SEARCH_MAP.datasource,
      text: t(($) => $['category.datasources'], { ns: 'plugin' }),
      icon: <RiDatabase2Line className={iconClassName} />,
    },
    {
      value: PLUGIN_TYPE_SEARCH_MAP.trigger,
      text: t(($) => $['category.triggers'], { ns: 'plugin' }),
      icon: <TriggerIcon className={iconClassName} />,
    },
    {
      value: PLUGIN_TYPE_SEARCH_MAP.extension,
      text: t(($) => $['category.extensions'], { ns: 'plugin' }),
      icon: <RiPuzzle2Line className={iconClassName} />,
    },
    {
      value: PLUGIN_TYPE_SEARCH_MAP.bundle,
      text: t(($) => $['category.bundles'], { ns: 'plugin' }),
      icon: <RiArchive2Line className={iconClassName} />,
    },
  ]

  return (
    <div
      className={cn(
        isHero
          ? 'flex shrink-0 items-center gap-1 overflow-x-auto'
          : 'flex shrink-0 items-center justify-center space-x-2 bg-background-body py-3',
        className,
      )}
    >
      {options
        .filter((option) => !(excludeCategories ?? []).includes(option.value))
        .map((option) => {
          const isActive = activePluginType === option.value
          const isDisabled = (disabledCategories ?? []).includes(option.value)

          return (
            <Fragment key={option.value}>
              <div
                className={cn(
                  'flex h-8 items-center rounded-lg border border-transparent px-2.5 system-md-medium whitespace-nowrap',
                  isHero ? 'text-text-primary-on-surface' : 'text-text-tertiary',
                  isDisabled
                    ? 'cursor-not-allowed opacity-50'
                    : cn(
                        'cursor-pointer',
                        !isActive &&
                          (isHero
                            ? 'hover:bg-white/20'
                            : 'hover:bg-state-base-hover hover:text-text-secondary'),
                      ),
                  isActive &&
                    (isHero
                      ? 'border-white/95 bg-components-main-nav-nav-button-bg-active text-saas-dify-blue-inverted shadow-md backdrop-blur-[5px]'
                      : 'border-components-main-nav-nav-button-border bg-components-main-nav-nav-button-bg-active! text-components-main-nav-nav-button-text-active! shadow-xs'),
                )}
                onClick={() => {
                  if (isDisabled) return
                  handleActivePluginTypeChange(option.value)
                  if (PLUGIN_CATEGORY_WITH_COLLECTIONS.has(option.value)) {
                    setSearchMode(null)
                  }
                }}
              >
                {option.icon}
                {option.text}
              </div>
              {isHero && option.value === PLUGIN_TYPE_SEARCH_MAP.all && (
                <div
                  aria-hidden
                  className="flex h-8 items-center justify-center px-2 system-md-regular text-text-primary-on-surface"
                >
                  ·
                </div>
              )}
            </Fragment>
          )
        })}
    </div>
  )
}

export default PluginTypeSwitch
