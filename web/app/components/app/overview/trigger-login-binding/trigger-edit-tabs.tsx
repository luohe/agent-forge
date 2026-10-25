'use client'

/**
 * Tab strip rendered inside trigger edit dialogs (schedule / webhook / plugin) so the
 * trigger-login-binding panel sits side-by-side with the trigger's own configuration form.
 *
 * Renders ONLY when a `triggerId` is available — that means the dialog is in edit mode and
 * the trigger already exists server-side. New triggers don't yet have an id, so the tab strip
 * stays hidden for create-mode dialogs (TRD §UI §1).
 *
 * The "Login state" tab ALSO consults the eligibility endpoint to decide between enabled
 * (rendered normally) and disabled-with-tooltip (`Total tools with login-state declaration: 0`),
 * matching the TRD's "显灰 + tooltip" branch.
 */
import { cn } from '@langgenius/dify-ui/cn'
import { Tooltip, TooltipContent, TooltipTrigger } from '@langgenius/dify-ui/tooltip'
import * as React from 'react'
import { useTranslation } from 'react-i18next'
import { useTriggerLoginBindingEligibility } from '@/service/trigger-login-bindings'

export type TriggerEditTab = 'configuration' | 'login-binding'

type TriggerEditTabBarProps = {
  appId: string
  triggerId: string | null | undefined
  value: TriggerEditTab
  onChange: (next: TriggerEditTab) => void
}

export function TriggerEditTabBar({ appId, triggerId, value, onChange }: TriggerEditTabBarProps) {
  const { t } = useTranslation()
  const enabled = !!appId && !!triggerId
  const { data, isLoading } = useTriggerLoginBindingEligibility(appId, triggerId ?? '', {
    enabled,
  })

  if (!enabled) return null

  const hasDeclaration = !isLoading && (data?.total ?? 0) > 0
  const loginBindingDisabled = !hasDeclaration

  return (
    <div
      className="flex items-center gap-1 border-b border-divider-subtle pb-2"
      role="tablist"
      aria-label={t(($) => $['overview.triggerInfo.title'], { ns: 'appOverview' })}
    >
      <button
        role="tab"
        type="button"
        aria-selected={value === 'configuration'}
        data-testid="trigger-edit-tab-configuration"
        className={cn(
          'rounded-md px-3 py-1 system-sm-regular',
          value === 'configuration'
            ? 'bg-state-accent-hover text-text-accent'
            : 'text-text-tertiary hover:text-text-secondary',
        )}
        onClick={() => onChange('configuration')}
      >
        {t(($) => $['overview.triggerInfo.loginBinding.tab.configuration'], {
          ns: 'appOverview',
        })}
      </button>

      <Tooltip>
        <TooltipTrigger
          render={
            <button
              role="tab"
              type="button"
              aria-selected={value === 'login-binding'}
              aria-disabled={loginBindingDisabled}
              disabled={loginBindingDisabled}
              data-testid="trigger-edit-tab-login-binding"
              className={cn(
                'rounded-md px-3 py-1 system-sm-regular',
                loginBindingDisabled && 'cursor-not-allowed opacity-50',
                !loginBindingDisabled && value === 'login-binding'
                  ? 'bg-state-accent-hover text-text-accent'
                  : 'text-text-tertiary hover:text-text-secondary',
              )}
              onClick={() => !loginBindingDisabled && onChange('login-binding')}
            >
              {t(($) => $['overview.triggerInfo.loginBinding.tab.title'], { ns: 'appOverview' })}
            </button>
          }
        />
        {loginBindingDisabled && (
          <TooltipContent>
            {t(($) => $['overview.triggerInfo.loginBinding.tab.noScope'], {
              ns: 'appOverview',
            })}
          </TooltipContent>
        )}
      </Tooltip>
    </div>
  )
}
