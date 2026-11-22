'use client'

import type { InstallPackageResponse, PluginCategoryEnum } from '../types'
import type { PluginCatalogVersionRef } from '@/service/plugin-catalog'
import { Button } from '@langgenius/dify-ui/button'
import { toast } from '@langgenius/dify-ui/toast'
import { cn } from '@langgenius/dify-ui/cn'
import { Popover, PopoverContent, PopoverTrigger } from '@langgenius/dify-ui/popover'
import { Tooltip, TooltipContent, TooltipTrigger } from '@langgenius/dify-ui/tooltip'
import { useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import Badge from '@/app/components/base/badge'
import useRefreshPluginList from '@/app/components/plugins/install-plugin/hooks/use-refresh-plugin-list'
import { switchCatalogVersion } from '@/service/plugin-catalog'
import { usePluginTaskList } from '@/service/use-plugins'
import { isEarlierThanVersion } from '@/utils/semver'

type CatalogVersionPickerProps = {
  versions: PluginCatalogVersionRef[]
  currentVersion: string
  originalPluginUniqueIdentifier: string
  category: PluginCategoryEnum | string
  trigger: ReactNode
}

function isInstallPackageResponse(value: unknown): value is InstallPackageResponse {
  return !!value && typeof value === 'object' && 'all_installed' in value && 'task_id' in value
}

function switchErrorMessage(error: unknown) {
  if (!error || typeof error !== 'object')
    return '切换版本失败'
  const record = error as { message?: string, response?: { message?: string, data?: { message?: string } } }
  return record.response?.message || record.response?.data?.message || record.message || '切换版本失败'
}

/** 已安装的内部插件：在目录版本之间切换，不走官方市场的版本列表。 */
export function CatalogVersionPicker({
  versions,
  currentVersion,
  originalPluginUniqueIdentifier,
  category,
  trigger,
}: CatalogVersionPickerProps) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const [pendingId, setPendingId] = useState<string | null>(null)
  const latestUpdate = newestListedUpdate(versions, currentVersion)
  const { handleInstallTaskStart } = usePluginTaskList(category)
  const { refreshPluginList } = useRefreshPluginList()

  const selectVersion = async (item: PluginCatalogVersionRef) => {
    if (item.status !== 'listed' || item.version === currentVersion || pendingId)
      return
    setPendingId(item.id)
    try {
      const result = await switchCatalogVersion(item.id, originalPluginUniqueIdentifier)
      setOpen(false)
      if (isInstallPackageResponse(result) && !result.all_installed) {
        handleInstallTaskStart(result)
        return
      }
      refreshPluginList({ category })
    }
    catch (error) {
      toast.error(switchErrorMessage(error))
    }
    finally {
      setPendingId(null)
    }
  }

  return (
    <>
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger className="inline-flex cursor-pointer items-center" data-testid="catalog-version-trigger">
        {trigger}
      </PopoverTrigger>
      <PopoverContent
        placement="bottom-start"
        sideOffset={4}
        popupClassName="relative w-[209px] bg-components-panel-bg-blur p-1 backdrop-blur-[5px]"
      >
        <div className="px-3 pt-1 pb-0.5 system-xs-medium-uppercase text-text-tertiary">切换版本</div>
        <div className="relative max-h-[224px] overflow-y-auto">
          {versions.map((item) => {
            const current = item.version === currentVersion
            const listed = item.status === 'listed'
            return (
              <button
                key={item.id}
                type="button"
                disabled={!listed || current || !!pendingId}
                data-testid={`catalog-version-${item.version}`}
                className={cn(
                  'flex w-full items-center rounded-lg px-2 py-1 text-left',
                  listed && !current && 'cursor-pointer hover:bg-state-base-hover',
                  (!listed || current) && 'cursor-default opacity-30',
                )}
                onClick={() => { void selectVersion(item) }}
              >
                <div className="flex min-h-5 min-w-0 grow items-center gap-1 px-1">
                  <div className="min-w-0 grow truncate system-sm-medium text-text-secondary">v{item.version}</div>
                  {current && <Badge className="shrink-0" variant="dimm" text="CURRENT" />}
                  {!listed && <span className="shrink-0 system-xs-regular text-text-tertiary">已下架</span>}
                </div>
              </button>
            )
          })}
        </div>
      </PopoverContent>
    </Popover>
    {latestUpdate && (
      <Tooltip>
        <TooltipTrigger
          delay={300}
          render={
            <Button
              variant="secondary-accent"
              size="small"
              className="h-5!"
              loading={pendingId === latestUpdate.id}
              onClick={() => { void selectVersion(latestUpdate) }}
            >
              {t(($) => $['detailPanel.operation.update'], { ns: 'plugin' })}
            </Button>
          }
        />
        <TooltipContent>
          {t(($) => $['detailPanel.operation.updateTooltip'], { ns: 'plugin' })}
        </TooltipContent>
      </Tooltip>
    )}
    </>
  )
}

function newestListedUpdate(versions: PluginCatalogVersionRef[], currentVersion: string) {
  return versions.reduce<PluginCatalogVersionRef | undefined>((latest, item) => {
    if (item.status !== 'listed' || !isNewerCatalogVersion(item.version, currentVersion))
      return latest
    if (!latest || isNewerCatalogVersion(item.version, latest.version))
      return item
    return latest
  }, undefined)
}

function isNewerCatalogVersion(candidate: string, current: string) {
  try {
    return isEarlierThanVersion(current, candidate)
  }
  catch {
    return candidate > current
  }
}
