'use client'

import type { ConfiguredPermissionMode } from '@/features/agent-v2/agent-composer/form-state'
import type { I18nKeysWithPrefix } from '@/types/i18n'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectItemIndicator,
  SelectItemText,
  SelectTrigger,
} from '@langgenius/dify-ui/select'
import { useAtomValue, useSetAtom } from 'jotai'
import { useTranslation } from 'react-i18next'
import { CONFIGURED_PERMISSION_MODES } from '@/features/agent-v2/agent-composer/form-state'
import {
  agentComposerPermissionModeAtom,
  setAgentComposerPermissionModeAtom,
} from '@/features/agent-v2/agent-composer/store-modules/sdk-tools'
import { ConfigureSection } from '../common/section'
import { useAgentOrchestrateReadOnly } from '../read-only-context'

const PERMISSION_MODE_LABEL_KEYS: Record<
  ConfiguredPermissionMode,
  I18nKeysWithPrefix<'agentV2'>
> = {
  default: 'agentDetail.configure.preview.hitl.runtime.default',
  acceptEdits: 'agentDetail.configure.preview.hitl.runtime.acceptEdits',
  plan: 'agentDetail.configure.preview.hitl.runtime.plan',
  auto: 'agentDetail.configure.preview.hitl.runtime.auto',
  bypassPermissions: 'agentDetail.configure.preview.hitl.runtime.bypassPermissions',
  dontAsk: 'agentDetail.configure.preview.hitl.runtime.dontAsk',
}

const PERMISSION_MODE_DESCRIPTION_KEYS: Record<
  ConfiguredPermissionMode,
  I18nKeysWithPrefix<'agentV2'>
> = {
  default: 'agentDetail.configure.preview.hitl.runtime.defaultDescription',
  acceptEdits: 'agentDetail.configure.preview.hitl.runtime.acceptEditsDescription',
  plan: 'agentDetail.configure.preview.hitl.runtime.planDescription',
  auto: 'agentDetail.configure.preview.hitl.runtime.autoDescription',
  bypassPermissions: 'agentDetail.configure.preview.hitl.runtime.bypassPermissionsDescription',
  dontAsk: 'agentDetail.configure.preview.hitl.runtime.dontAskDescription',
}

const PERMISSION_MODE_ICONS: Record<ConfiguredPermissionMode, string> = {
  default: 'i-ri-lock-2-line',
  acceptEdits: 'i-ri-file-edit-line',
  plan: 'i-ri-draft-line',
  auto: 'i-ri-robot-2-line',
  bypassPermissions: 'i-ri-key-2-line',
  dontAsk: 'i-ri-spam-3-line',
}

export function AgentPermissionMode() {
  const { t } = useTranslation('agentV2')
  const readOnly = useAgentOrchestrateReadOnly()
  const mode = useAtomValue(agentComposerPermissionModeAtom)
  const setMode = useSetAtom(setAgentComposerPermissionModeAtom)

  return (
    <ConfigureSection
      label={t(($) => $['agentDetail.configure.advancedSettings.permissionMode.label'])}
      labelId="agent-configure-permission-mode-label"
      headingLevel="h4"
      panelId="agent-configure-permission-mode-panel"
      rootClassName="gap-1 border-t border-divider-subtle py-3"
      headerClassName="mb-0 gap-1 px-3"
      panelContentClassName="px-3 pt-1"
    >
      <Select
        value={mode}
        disabled={readOnly}
        onValueChange={(nextValue) => {
          if (!nextValue) return
          if ((CONFIGURED_PERMISSION_MODES as readonly string[]).includes(nextValue))
            setMode(nextValue as ConfiguredPermissionMode)
        }}
      >
        <SelectTrigger
          aria-label={t(($) => $['agentDetail.configure.advancedSettings.permissionMode.label'])}
          className="h-8 w-full max-w-none system-xs-regular"
        >
          {t(($) => $[PERMISSION_MODE_LABEL_KEYS[mode]])}
        </SelectTrigger>
        <SelectContent placement="bottom-start" popupClassName="w-72">
          {CONFIGURED_PERMISSION_MODES.map((option) => (
            <SelectItem
              key={option}
              value={option}
              className="h-auto min-h-10 items-start gap-1.5 px-1.5 py-1"
            >
              <span
                aria-hidden
                className={`mt-0.5 ${PERMISSION_MODE_ICONS[option]} size-3.5 shrink-0 text-text-tertiary`}
              />
              <span className="min-w-0 flex-1">
                <SelectItemText className="me-0 block overflow-visible px-0 system-xs-medium leading-4 text-clip whitespace-normal text-text-secondary">
                  {t(($) => $[PERMISSION_MODE_LABEL_KEYS[option]])}
                </SelectItemText>
                <span className="block system-2xs-regular leading-3.5 whitespace-normal text-text-tertiary">
                  {t(($) => $[PERMISSION_MODE_DESCRIPTION_KEYS[option]])}
                </span>
              </span>
              <SelectItemIndicator className="mt-0.5" />
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
    </ConfigureSection>
  )
}
