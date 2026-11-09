'use client'
/**
 * 配置条目卡片列表（agent-model-config 契约 §1/§5/§6/§7）。
 *
 * - 启停：卡片内 Switch 直连 enable/disable（§7）。
 * - 验证：契约 §6 探测，结果 toast 呈现。
 * - 删除防护：后端 409 model_config_in_use 时错误体带 references 引用清单，
 *   透传到错误提示（契约错误表）。
 */
import type { ModelConfigEntry } from '@/service/use-model-configs'
import {
  AlertDialog,
  AlertDialogActions,
  AlertDialogCancelButton,
  AlertDialogConfirmButton,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogTitle,
} from '@langgenius/dify-ui/alert-dialog'
import { Button } from '@langgenius/dify-ui/button'
import { Switch } from '@langgenius/dify-ui/switch'
import { toast } from '@langgenius/dify-ui/toast'
import { Tooltip, TooltipContent, TooltipTrigger } from '@langgenius/dify-ui/tooltip'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import {
  extractModelConfigError,
  useDeleteModelConfig,
  useToggleModelConfig,
  useValidateModelConfig,
} from '@/service/use-model-configs'
import { modelConfigTypeLabelKey } from './model-config-types'
import { modelProviderOption } from './provider-options'

const formatTimestamp = (value: number): string => {
  if (!value) return ''
  const milliseconds = value > 1e12 ? value : value * 1000
  return new Date(milliseconds).toLocaleString()
}

type ModelConfigCardProps = {
  entry: ModelConfigEntry
  onEdit: (entry: ModelConfigEntry) => void
}

function ModelConfigCard({ entry, onEdit }: ModelConfigCardProps) {
  const { t } = useTranslation()
  const [confirmingDelete, setConfirmingDelete] = useState(false)
  const [deleteError, setDeleteError] = useState<string | null>(null)
  const toggleMutation = useToggleModelConfig(entry.id)
  const validateMutation = useValidateModelConfig()
  const deleteMutation = useDeleteModelConfig()
  const providerOption = modelProviderOption(entry.litellm_provider)

  const handleToggle = (checked: boolean) => {
    toggleMutation.mutate(checked, {
      onError: async (error) => {
        const body = await extractModelConfigError(error)
        toast.error(`${t(($) => $['modelConfig.toggleFailed'], { ns: 'common' })}: ${body.message || body.code}`)
      },
    })
  }

  const handleValidate = () => {
    toast(t(($) => $['modelConfig.validating'], { ns: 'common' }))
    validateMutation
      .mutateAsync(entry.id)
      .then(() => toast.success(t(($) => $['modelConfig.validateSuccess'], { ns: 'common' })))
      .catch(async (error) => {
        const body = await extractModelConfigError(error)
        toast.error(`${t(($) => $['modelConfig.validateFailed'], { ns: 'common' })}: ${body.message || body.code}`)
      })
  }

  const handleDelete = async () => {
    try {
      await deleteMutation.mutateAsync(entry.id)
      setConfirmingDelete(false)
      toast.success(t(($) => $['modelConfig.deleteSuccess'], { ns: 'common' }))
    }
    catch (error) {
      const body = await extractModelConfigError(error)
      // 删除防护：409 model_config_in_use 的 references 引用清单直接透传。
      const references = (body.references ?? [])
        .map(reference => `${reference.kind ?? 'ref'}: ${reference.name ?? reference.id ?? ''}`)
        .join('；')
      setDeleteError(
        body.code === 'model_config_in_use'
          ? `${t(($) => $['modelConfig.deleteInUse'], { ns: 'common' })}${references ? ` ${references}` : ''}`
          : `${t(($) => $['modelConfig.deleteFailed'], { ns: 'common' })}: ${body.message || body.code}`,
      )
    }
  }

  return (
    <div className="flex flex-col gap-2 rounded-xl border-[0.5px] border-components-panel-border bg-components-panel-bg p-4">
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <span className="truncate system-md-semibold text-text-primary">{entry.name}</span>
            <span className="shrink-0 rounded-md border border-divider-subtle px-1.5 py-0.5 system-xs-medium text-text-secondary">
              {providerOption?.label ?? entry.litellm_provider}
            </span>
            <span className="shrink-0 rounded-md bg-background-section px-1.5 py-0.5 system-xs-regular text-text-tertiary">
              {t(($) => $[modelConfigTypeLabelKey(entry.model_type)], { ns: 'common' })}
            </span>
          </div>
          <div className="mt-0.5 truncate system-sm-regular text-text-secondary" title={entry.model}>
            {entry.model}
          </div>
          {entry.api_base && (
            <div className="truncate system-xs-regular text-text-tertiary" title={entry.api_base}>
              {entry.api_base}
            </div>
          )}
        </div>
        <Switch
          checked={entry.is_active}
          disabled={toggleMutation.isPending}
          aria-label={entry.name}
          onCheckedChange={handleToggle}
        />
      </div>

      <div className="flex items-center justify-between">
        <span className="system-xs-regular text-text-quaternary">{formatTimestamp(entry.updated_at)}</span>
        <div className="flex items-center gap-1">
          <Tooltip>
            <TooltipTrigger
              render={
                <Button variant="ghost" aria-label={t(($) => $['modelConfig.validate'], { ns: 'common' })} onClick={handleValidate} />
              }
            >
              <span aria-hidden className="i-ri-plug-line size-4" />
            </TooltipTrigger>
            <TooltipContent>{t(($) => $['modelConfig.validate'], { ns: 'common' })}</TooltipContent>
          </Tooltip>
          <Tooltip>
            <TooltipTrigger
              render={
                <Button variant="ghost" aria-label={t(($) => $['modelConfig.edit'], { ns: 'common' })} onClick={() => onEdit(entry)} />
              }
            >
              <span aria-hidden className="i-ri-edit-line size-4" />
            </TooltipTrigger>
            <TooltipContent>{t(($) => $['modelConfig.edit'], { ns: 'common' })}</TooltipContent>
          </Tooltip>
          <Tooltip>
            <TooltipTrigger
              render={
                <Button
                  variant="ghost"
                  tone="destructive"
                  aria-label={t(($) => $['modelConfig.delete'], { ns: 'common' })}
                  onClick={() => {
                    setDeleteError(null)
                    setConfirmingDelete(true)
                  }}
                />
              }
            >
              <span aria-hidden className="i-ri-delete-bin-line size-4" />
            </TooltipTrigger>
            <TooltipContent>{t(($) => $['modelConfig.delete'], { ns: 'common' })}</TooltipContent>
          </Tooltip>
        </div>
      </div>

      <AlertDialog
        open={confirmingDelete}
        onOpenChange={(open) => {
          if (!open) setConfirmingDelete(false)
        }}
      >
        <AlertDialogContent>
          <div className="p-6 pb-0">
            <AlertDialogTitle className="system-lg-semibold text-text-primary">
              {t(($) => $['modelConfig.deleteConfirmTitle'], { ns: 'common' })}
            </AlertDialogTitle>
            <AlertDialogDescription className="mt-2 system-sm-regular text-text-secondary">
              {deleteError ?? t(($) => $['modelConfig.deleteConfirmDesc'], { ns: 'common' })}
            </AlertDialogDescription>
          </div>
          <AlertDialogActions>
            <AlertDialogCancelButton variant="secondary">
              {t(($) => $['modelConfig.form.cancel'], { ns: 'common' })}
            </AlertDialogCancelButton>
            {!deleteError && (
              <AlertDialogConfirmButton
                disabled={deleteMutation.isPending}
                onClick={(event) => {
                  event.preventDefault()
                  void handleDelete()
                }}
              >
                {t(($) => $['modelConfig.delete'], { ns: 'common' })}
              </AlertDialogConfirmButton>
            )}
          </AlertDialogActions>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  )
}

type ModelConfigListProps = {
  entries: ModelConfigEntry[]
  onEdit: (entry: ModelConfigEntry) => void
}

function ModelConfigList({ entries, onEdit }: ModelConfigListProps) {
  const { t } = useTranslation()
  if (entries.length === 0) {
    return (
      <div className="flex h-32 items-center justify-center rounded-xl border border-dashed border-divider-subtle system-sm-regular text-text-tertiary">
        {t(($) => $['modelConfig.empty'], { ns: 'common' })}
      </div>
    )
  }
  return (
    <div className="grid grid-cols-1 gap-3 xl:grid-cols-2">
      {entries.map(entry => (
        <ModelConfigCard key={entry.id} entry={entry} onEdit={onEdit} />
      ))}
    </div>
  )
}

export default ModelConfigList
