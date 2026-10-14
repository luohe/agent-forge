'use client'

import { Checkbox } from '@langgenius/dify-ui/checkbox'
import { cn } from '@langgenius/dify-ui/cn'
import { useAtomValue, useSetAtom } from 'jotai'
import { useTranslation } from 'react-i18next'
import { VISIBLE_TOOLS } from '@/features/agent-v2/agent-composer/builtin-tools'
import {
  agentComposerAutoApprovedToolsAtom,
  agentComposerEnabledToolsAtom,
  toggleAgentComposerAutoApprovedToolAtom,
  toggleAgentComposerToolAtom,
} from '@/features/agent-v2/agent-composer/store-modules/sdk-tools'
import { ConfigureSection } from '../common/section'
import { useAgentOrchestrateReadOnly } from '../read-only-context'

const toolColumnsClassName = 'grid grid-cols-[minmax(0,1fr)_3.25rem_5.5rem] items-center gap-x-1'

export function AgentToolWhitelist() {
  const { t } = useTranslation('agentV2')
  const readOnly = useAgentOrchestrateReadOnly()
  const enabledTools = useAtomValue(agentComposerEnabledToolsAtom)
  const autoApprovedTools = useAtomValue(agentComposerAutoApprovedToolsAtom)
  const toggleTool = useSetAtom(toggleAgentComposerToolAtom)
  const toggleAutoApproved = useSetAtom(toggleAgentComposerAutoApprovedToolAtom)
  const panelId = 'agent-configure-tool-whitelist-panel'
  const availableColumn = t(
    ($) => $['agentDetail.configure.advancedSettings.toolWhitelist.availableColumn'],
  )
  const autoApprovedColumn = t(
    ($) => $['agentDetail.configure.advancedSettings.toolWhitelist.autoApprovedColumn'],
  )

  // Warn when a shell/network-capable tool is enabled: with an unrestricted
  // permission mode these can reach credentials, other users' data, or the
  // network. Non-blocking hint only (platform sets no hard cap — decision 6).
  const hasDangerousEnabled = VISIBLE_TOOLS.some(
    (tool) => tool.dangerous && enabledTools.has(tool.name),
  )

  return (
    <ConfigureSection
      label={t(($) => $['agentDetail.configure.advancedSettings.toolWhitelist.label'])}
      labelId="agent-configure-tool-whitelist-label"
      headingLevel="h4"
      panelId={panelId}
      description={t(($) => $['agentDetail.configure.advancedSettings.toolWhitelist.description'])}
      rootClassName="gap-1 border-t border-divider-subtle py-3"
      headerClassName="mb-0 gap-1 px-3"
      panelContentClassName="flex flex-col gap-0.5 px-3 pt-1"
    >
      <div aria-hidden className={cn(toolColumnsClassName, 'px-2 py-1')}>
        <span />
        <span className="text-center system-2xs-medium text-text-tertiary">{availableColumn}</span>
        <span className="text-center system-2xs-medium leading-4 text-text-tertiary">
          {autoApprovedColumn}
        </span>
      </div>
      {VISIBLE_TOOLS.map((tool) => {
        const enabled = enabledTools.has(tool.name)
        const autoApproved = enabled && autoApprovedTools.has(tool.name)
        const toolLabel = t(($) => $[tool.labelKey])
        return (
          <div
            key={tool.name}
            className={cn(toolColumnsClassName, 'min-h-8 rounded-lg px-2 py-1.5')}
          >
            <span className="flex min-w-0 items-center gap-2">
              <span aria-hidden className={cn(tool.icon, 'size-4 shrink-0 text-text-tertiary')} />
              <span className="min-w-0 truncate system-xs-medium text-text-secondary">
                {toolLabel}
              </span>
              {tool.dangerous && (
                <span className="shrink-0 system-2xs-medium-uppercase text-text-warning">
                  {t(
                    ($) => $['agentDetail.configure.advancedSettings.toolWhitelist.dangerousBadge'],
                  )}
                </span>
              )}
            </span>
            <span className="flex justify-center">
              <Checkbox
                checked={enabled}
                disabled={readOnly}
                onCheckedChange={() => toggleTool(tool.name)}
                aria-label={`${toolLabel}, ${availableColumn}`}
              />
            </span>
            <span className="flex justify-center">
              <Checkbox
                checked={autoApproved}
                disabled={readOnly || !enabled}
                onCheckedChange={() => toggleAutoApproved(tool.name)}
                aria-label={`${toolLabel}, ${autoApprovedColumn}`}
              />
            </span>
          </div>
        )
      })}
      {hasDangerousEnabled && (
        <p className="mt-1 flex items-start gap-1.5 px-2 system-xs-regular text-text-tertiary">
          <span
            aria-hidden
            className="mt-0.5 i-ri-alert-line size-3.5 shrink-0 text-text-warning"
          />
          <span>
            {t(($) => $['agentDetail.configure.advancedSettings.toolWhitelist.dangerousHint'])}
          </span>
        </p>
      )}
    </ConfigureSection>
  )
}
