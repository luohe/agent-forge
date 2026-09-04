'use client'

import { Checkbox } from '@langgenius/dify-ui/checkbox'
import { cn } from '@langgenius/dify-ui/cn'
import { useAtomValue, useSetAtom } from 'jotai'
import { useTranslation } from 'react-i18next'
import { VISIBLE_TOOLS } from '@/features/agent-v2/agent-composer/builtin-tools'
import {
  agentComposerEnabledToolsAtom,
  toggleAgentComposerToolAtom,
} from '@/features/agent-v2/agent-composer/store-modules/sdk-tools'
import { ConfigureSection } from '../common/section'
import { useAgentOrchestrateReadOnly } from '../read-only-context'

export function AgentToolWhitelist() {
  const { t } = useTranslation('agentV2')
  const readOnly = useAgentOrchestrateReadOnly()
  const enabledTools = useAtomValue(agentComposerEnabledToolsAtom)
  const toggleTool = useSetAtom(toggleAgentComposerToolAtom)
  const panelId = 'agent-configure-tool-whitelist-panel'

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
      panelContentClassName="flex flex-col gap-1 px-3 pt-1"
    >
      {VISIBLE_TOOLS.map((tool) => {
        const checked = enabledTools.has(tool.name)
        return (
          <label
            key={tool.name}
            className={cn(
              'flex min-h-8 items-center gap-2 rounded-lg px-2 py-1.5',
              !readOnly && 'cursor-pointer hover:bg-state-base-hover',
            )}
          >
            <Checkbox
              checked={checked}
              disabled={readOnly}
              onCheckedChange={() => toggleTool(tool.name)}
              aria-label={t(($) => $[tool.labelKey])}
            />
            <span aria-hidden className={cn(tool.icon, 'size-4 shrink-0 text-text-tertiary')} />
            <span className="min-w-0 grow truncate system-xs-medium text-text-secondary">
              {t(($) => $[tool.labelKey])}
            </span>
            {tool.dangerous && (
              <span className="shrink-0 system-2xs-medium-uppercase text-text-warning">
                {t(($) => $['agentDetail.configure.advancedSettings.toolWhitelist.dangerousBadge'])}
              </span>
            )}
          </label>
        )
      })}
      {hasDangerousEnabled && (
        <p className="mt-1 flex items-start gap-1.5 system-xs-regular text-text-tertiary">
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
