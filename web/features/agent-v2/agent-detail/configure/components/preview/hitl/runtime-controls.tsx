import type { RuntimeStateView } from '../session-command-state'
import type {
  DefaultModel,
  Model,
} from '@/app/components/header/account-setting/model-provider-page/declarations'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuRadioItemIndicator,
  DropdownMenuTrigger,
} from '@langgenius/dify-ui/dropdown-menu'
import { useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import ModelSelector from '@/app/components/header/account-setting/model-provider-page/model-selector'

const VISIBLE_PERMISSION_MODES = new Set([
  'default',
  'acceptEdits',
  'plan',
  'auto',
  'bypassPermissions',
])

const PERMISSION_MODE_ICONS: Record<string, string> = {
  default: 'i-ri-lock-2-line',
  acceptEdits: 'i-ri-file-edit-line',
  plan: 'i-ri-draft-line',
  auto: 'i-ri-robot-2-line',
  bypassPermissions: 'i-ri-key-2-line',
  dontAsk: 'i-ri-spam-3-line',
}

export type RuntimeControlsProps = {
  runtimeState: RuntimeStateView | null
  modelList?: Model[]
  fallbackModel?: DefaultModel
  disabled?: boolean
  setPermissionMode: (mode: string) => Promise<void>
  setModel: (model: string | null) => Promise<void>
}

export function RuntimeControls({
  runtimeState,
  modelList = [],
  fallbackModel,
  disabled,
  setPermissionMode,
  setModel,
}: RuntimeControlsProps) {
  const { t } = useTranslation('agentV2')
  const [pendingControl, setPendingControl] = useState<'permission' | 'model' | null>(null)
  const [controlError, setControlError] = useState<'permission' | 'model' | null>(null)
  const permissionModes = (runtimeState?.availablePermissionModes ?? []).filter((mode) =>
    VISIBLE_PERMISSION_MODES.has(mode),
  )
  const activeMode = runtimeState?.permissionMode ?? null
  const permissionModeLabels: Record<string, string> = {
    default: t(($) => $['agentDetail.configure.preview.hitl.runtime.default']),
    acceptEdits: t(($) => $['agentDetail.configure.preview.hitl.runtime.acceptEdits']),
    plan: t(($) => $['agentDetail.configure.preview.hitl.runtime.plan']),
    auto: t(($) => $['agentDetail.configure.preview.hitl.runtime.auto']),
    bypassPermissions: t(($) => $['agentDetail.configure.preview.hitl.runtime.bypassPermissions']),
    dontAsk: t(($) => $['agentDetail.configure.preview.hitl.runtime.dontAsk']),
  }
  const permissionModeDescriptions: Record<string, string> = {
    default: t(($) => $['agentDetail.configure.preview.hitl.runtime.defaultDescription']),
    acceptEdits: t(($) => $['agentDetail.configure.preview.hitl.runtime.acceptEditsDescription']),
    plan: t(($) => $['agentDetail.configure.preview.hitl.runtime.planDescription']),
    auto: t(($) => $['agentDetail.configure.preview.hitl.runtime.autoDescription']),
    bypassPermissions: t(
      ($) => $['agentDetail.configure.preview.hitl.runtime.bypassPermissionsDescription'],
    ),
    dontAsk: t(($) => $['agentDetail.configure.preview.hitl.runtime.dontAskDescription']),
  }
  const allowedModels = useMemo(
    () => runtimeState?.availableModels ?? [],
    [runtimeState?.availableModels],
  )
  const allowedModelList = useMemo(
    () =>
      modelList
        .map((provider) => ({
          ...provider,
          models: provider.models.filter((model) => allowedModels.includes(model.model)),
        }))
        .filter((provider) => provider.models.length > 0),
    [allowedModels, modelList],
  )
  const activeModel = useMemo(() => {
    const model = runtimeState?.model
    if (!model)
      return fallbackModel && allowedModels.includes(fallbackModel.model)
        ? fallbackModel
        : undefined
    const provider = allowedModelList.find((item) =>
      item.models.some((candidate) => candidate.model === model),
    )
    return provider ? { provider: provider.provider, model } : undefined
  }, [allowedModelList, allowedModels, fallbackModel, runtimeState?.model])

  const changePermissionMode = async (nextMode: string) => {
    if (nextMode === activeMode || pendingControl) return
    setControlError(null)
    setPendingControl('permission')
    try {
      await setPermissionMode(nextMode)
    } catch {
      setControlError('permission')
    } finally {
      setPendingControl(null)
    }
  }
  const changeModel = async (model: DefaultModel) => {
    if (pendingControl) return
    setControlError(null)
    setPendingControl('model')
    try {
      await setModel(model.model)
    } catch {
      setControlError('model')
    } finally {
      setPendingControl(null)
    }
  }

  const activeModeLabel = activeMode
    ? (permissionModeLabels[activeMode] ?? activeMode)
    : t(($) => $['agentDetail.configure.preview.hitl.runtime.unavailable'])
  const activeModeIcon = activeMode
    ? (PERMISSION_MODE_ICONS[activeMode] ?? 'i-ri-settings-3-line')
    : 'i-ri-settings-3-line'

  return (
    <div className="flex min-w-0 flex-1 flex-wrap items-center gap-1.5">
      {allowedModelList.length > 0 ? (
        <ModelSelector
          modelList={allowedModelList}
          defaultModel={activeModel}
          readonly={disabled || !!pendingControl}
          onSelect={(model) => void changeModel(model)}
          triggerClassName="h-6 max-w-56 text-text-tertiary hover:text-text-secondary"
          hideProviderSettingsFooter
        />
      ) : runtimeState?.model ? (
        <span className="max-w-56 truncate px-2 system-xs-regular text-text-tertiary">
          {runtimeState.model}
        </span>
      ) : null}
      {permissionModes.length > 0 ? (
        <DropdownMenu>
          <DropdownMenuTrigger
            aria-label={t(($) => $['agentDetail.configure.preview.hitl.runtime.permission'])}
            disabled={disabled || !!pendingControl}
            className="ml-auto flex h-6 max-w-52 items-center gap-1 rounded-md px-2 system-xs-medium text-text-tertiary hover:bg-state-base-hover hover:text-text-secondary focus-visible:ring-2 focus-visible:ring-state-accent-solid focus-visible:outline-hidden disabled:cursor-not-allowed disabled:text-text-disabled data-popup-open:bg-state-base-hover data-popup-open:text-text-secondary"
          >
            <span aria-hidden className={`${activeModeIcon} size-3.5 shrink-0`} />
            <span className="truncate">{activeModeLabel}</span>
            <span aria-hidden className="i-ri-arrow-down-s-line size-3.5 shrink-0" />
          </DropdownMenuTrigger>
          <DropdownMenuContent placement="top-end" sideOffset={4} popupClassName="w-64 p-0.5">
            <DropdownMenuRadioGroup
              value={activeMode ?? ''}
              onValueChange={(value) => void changePermissionMode(value)}
            >
              {permissionModes.map((mode) => (
                <DropdownMenuRadioItem
                  key={mode}
                  value={mode}
                  closeOnClick
                  className="h-auto min-h-10 items-start gap-1.5 px-1.5 py-1 text-text-tertiary"
                >
                  <span
                    aria-hidden
                    className={`mt-0.5 ${PERMISSION_MODE_ICONS[mode] ?? 'i-ri-settings-3-line'} size-3.5 shrink-0 text-text-tertiary`}
                  />
                  <span className="min-w-0 flex-1">
                    <span className="block system-xs-medium leading-4 text-text-secondary">
                      {permissionModeLabels[mode] ?? mode}
                    </span>
                    <span className="block system-2xs-regular leading-3.5 whitespace-normal text-text-tertiary">
                      {permissionModeDescriptions[mode]}
                    </span>
                  </span>
                  <DropdownMenuRadioItemIndicator className="mt-0.5" />
                </DropdownMenuRadioItem>
              ))}
            </DropdownMenuRadioGroup>
          </DropdownMenuContent>
        </DropdownMenu>
      ) : (
        <span
          aria-label={t(($) => $['agentDetail.configure.preview.hitl.runtime.permission'])}
          className="ml-auto flex h-7 max-w-52 items-center gap-1 rounded-md px-2 system-xs-medium text-text-tertiary"
        >
          <span aria-hidden className={`${activeModeIcon} size-3.5 shrink-0`} />
          <span className="truncate">{activeModeLabel}</span>
        </span>
      )}
      {controlError ? (
        <span
          role="alert"
          className="flex basis-full items-center justify-end gap-2 system-xs-regular text-text-destructive"
        >
          <span>{t(($) => $['agentDetail.configure.preview.hitl.runtime.updateFailed'])}</span>
          <button
            type="button"
            className="system-xs-medium text-text-accent hover:underline"
            onClick={() => setControlError(null)}
          >
            {t(($) => $['agentDetail.configure.preview.hitl.retry'])}
          </button>
        </span>
      ) : null}
    </div>
  )
}
