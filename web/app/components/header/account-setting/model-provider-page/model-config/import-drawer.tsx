'use client'
/**
 * Aihubmix 旧配置导入预览 Drawer（agent-model-config 契约 §8，ADR-2 兼容期工具）。
 *
 * 展示来源凭据 → 目标条目映射（含 create/reuse 动作）与跳过原因；
 * 确认后后端按四元组幂等落库，成功 toast 后关闭。
 */
import type { AihubmixImportPreview } from '@/service/use-model-configs'
import { Button } from '@langgenius/dify-ui/button'
import { cn } from '@langgenius/dify-ui/cn'
import {
  Drawer,
  DrawerBackdrop,
  DrawerContent,
  DrawerPopup,
  DrawerPortal,
  DrawerViewport,
} from '@langgenius/dify-ui/drawer'
import { ScrollArea } from '@langgenius/dify-ui/scroll-area'
import { toast } from '@langgenius/dify-ui/toast'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import ActionButton from '@/app/components/base/action-button'
import { extractModelConfigError, useConfirmAihubmixImport } from '@/service/use-model-configs'

type ImportDrawerProps = {
  preview: AihubmixImportPreview
  onClose: () => void
}

const SKIP_REASON_LABEL_KEYS: Record<string, 'modelConfig.import.skipNoModel' | 'modelConfig.import.skipNoKey' | 'modelConfig.import.skipUnsafe' | 'modelConfig.import.skipInvalid'> = {
  no_associated_model: 'modelConfig.import.skipNoModel',
  missing_api_key: 'modelConfig.import.skipNoKey',
  endpoint_unsafe: 'modelConfig.import.skipUnsafe',
  invalid_credential_payload: 'modelConfig.import.skipInvalid',
}

const ImportDrawer = ({ preview, onClose }: ImportDrawerProps) => {
  const { t } = useTranslation()
  const confirmImport = useConfirmAihubmixImport()
  const [error, setError] = useState<string | null>(null)

  const createCount = preview.items.filter(item => item.action === 'create').length

  const handleConfirm = async () => {
    setError(null)
    try {
      const result = await confirmImport.mutateAsync()
      toast.success(
        t(($) => $['modelConfig.import.success'], {
          ns: 'common',
          imported: result.imported,
          reused: result.reused,
        }),
      )
      onClose()
    }
    catch (rawError) {
      const body = await extractModelConfigError(rawError)
      setError(body.message || body.code)
    }
  }

  return (
    <Drawer
      open
      modal
      swipeDirection="right"
      onOpenChange={(open) => {
        if (!open) onClose()
      }}
    >
      <DrawerPortal>
        <DrawerBackdrop className="bg-background-overlay" />
        <DrawerViewport>
          <DrawerPopup
            className={cn(
              'justify-start bg-components-panel-bg! p-0! shadow-xl data-[swipe-direction=right]:top-6 data-[swipe-direction=right]:right-2 data-[swipe-direction=right]:bottom-6 data-[swipe-direction=right]:h-auto data-[swipe-direction=right]:w-[560px] data-[swipe-direction=right]:max-w-[560px] data-[swipe-direction=right]:rounded-2xl data-[swipe-direction=right]:border-[0.5px] data-[swipe-direction=right]:border-components-panel-border',
            )}
          >
            <DrawerContent className="flex min-h-0 flex-1 flex-col p-0 pb-0">
              <div className="relative border-b border-divider-subtle p-4 pb-3">
                <div className="absolute top-3 right-3">
                  <ActionButton onClick={onClose} aria-label={t(($) => $['modelConfig.form.cancel'], { ns: 'common' })}>
                    <span aria-hidden className="i-ri-close-line size-4" />
                  </ActionButton>
                </div>
                <div className="system-lg-semibold text-text-primary">
                  {t(($) => $['modelConfig.import.title'], { ns: 'common' })}
                </div>
                <div className="mt-1 system-xs-regular text-text-tertiary">
                  {t(($) => $['modelConfig.import.description'], { ns: 'common' })}
                </div>
              </div>

              <ScrollArea className="min-h-0 flex-1">
                <div className="flex flex-col gap-3 p-4">
                  {preview.items.map((item) => {
                    const key = `${item.source.credential_id}:${item.source.model ?? ''}:${item.target.name}`
                    return (
                      <div
                        key={key}
                        className="flex flex-col gap-1 rounded-xl border border-divider-subtle p-3"
                        data-testid="import-item"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="truncate system-sm-medium text-text-primary">{item.target.name}</span>
                          <span
                            className={cn(
                              'shrink-0 rounded-md px-1.5 py-0.5 system-2xs-medium-uppercase',
                              item.action === 'create'
                                ? 'bg-components-badge-status-light-success-bg text-text-success'
                                : 'bg-components-badge-bg-gray text-text-tertiary',
                            )}
                          >
                            {item.action === 'create'
                              ? t(($) => $['modelConfig.import.actionCreate'], { ns: 'common' })
                              : t(($) => $['modelConfig.import.actionReuse'], { ns: 'common' })}
                          </span>
                        </div>
                        <div className="system-xs-regular text-text-tertiary">
                          {t(($) => $['modelConfig.import.sourceLabel'], { ns: 'common' })}
                          {'：'}
                          {item.source.credential_name}
                          {item.source.model ? ` · ${item.source.model}` : ''}
                          {item.source.api_url ? ` · ${item.source.api_url}` : ''}
                        </div>
                        <div className="truncate system-xs-regular text-text-secondary">
                          {item.target.litellm_provider}
                          {' · '}
                          {item.target.model}
                          {' · '}
                          {item.target.api_base}
                        </div>
                        {/* TRD 风险条：预览逐条展示迁移写入的头键（只出键名，值 secret 加密落库）。 */}
                        {item.target.extra_header_keys.length > 0 && (
                          <div className="truncate system-xs-regular text-text-tertiary">
                            {t(($) => $['modelConfig.form.extraHeaders'], { ns: 'common' })}
                            {'：'}
                            {item.target.extra_header_keys.join(', ')}
                          </div>
                        )}
                      </div>
                    )
                  })}

                  {preview.skipped.length > 0 && (
                    <div className="flex flex-col gap-2">
                      <div className="system-sm-semibold text-text-secondary">
                        {t(($) => $['modelConfig.import.skippedTitle'], { ns: 'common', count: preview.skipped.length })}
                      </div>
                      {preview.skipped.map((skippedItem) => {
                        const labelKey = SKIP_REASON_LABEL_KEYS[skippedItem.reason] ?? 'modelConfig.import.skipInvalid'
                        const key = `${skippedItem.source.credential_id}:${skippedItem.source.model ?? ''}`
                        return (
                          <div
                            key={key}
                            className="flex flex-col gap-0.5 rounded-xl border border-divider-subtle p-3 opacity-70"
                            data-testid="import-skipped"
                          >
                            <div className="system-xs-regular text-text-tertiary">
                              {skippedItem.source.credential_name}
                              {skippedItem.source.model ? ` · ${skippedItem.source.model}` : ''}
                            </div>
                            <div className="system-xs-regular text-text-warning">
                              {t(($) => $[labelKey], { ns: 'common' })}
                            </div>
                          </div>
                        )
                      })}
                    </div>
                  )}
                </div>
              </ScrollArea>

              <div className="border-t border-divider-subtle p-4">
                {error && (
                  <div role="alert" className="mb-3 rounded-lg bg-components-input-bg-destructive p-3 system-xs-regular text-text-destructive">
                    {error}
                  </div>
                )}
                <div className="flex items-center justify-end gap-2">
                  <Button variant="secondary" onClick={onClose} disabled={confirmImport.isPending}>
                    {t(($) => $['modelConfig.form.cancel'], { ns: 'common' })}
                  </Button>
                  <Button variant="primary" onClick={handleConfirm} disabled={confirmImport.isPending || createCount === 0}>
                    {confirmImport.isPending
                      ? t(($) => $['modelConfig.import.confirming'], { ns: 'common' })
                      : t(($) => $['modelConfig.import.confirm'], { ns: 'common', count: createCount })}
                  </Button>
                </div>
              </div>
            </DrawerContent>
          </DrawerPopup>
        </DrawerViewport>
      </DrawerPortal>
    </Drawer>
  )
}

export default ImportDrawer
