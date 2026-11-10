'use client'
/**
 * 模型配置新建/编辑 Drawer（agent-model-config 契约 §2/§4）。
 *
 * 关键语义：
 * - 编辑态 api_key 留空 = 保留；extra_headers 行留空 = 保留旧值，删行 = 删除该键（后端按键合并）。
 * - 保存成功后立即探测（契约 §6）：失败仅展示错误详情，不回滚已保存的配置（管理员可先存后修）。
 * - secret 绝不过 console：编辑态不回填 api_key / header value 明文。
 */
import type {
  ModelConfigCreatePayload,
  ModelConfigEntry,
  ModelConfigModelType,
  ModelConfigUpdatePayload,
} from '@/service/use-model-configs'
import type { ExtraHeaderRow } from './endpoint-fields'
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
import { Input } from '@langgenius/dify-ui/input'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@langgenius/dify-ui/select'
import { ScrollArea } from '@langgenius/dify-ui/scroll-area'
import { toast } from '@langgenius/dify-ui/toast'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import ActionButton from '@/app/components/base/action-button'
import {
  extractModelConfigError,
  useCreateModelConfig,
  useUpdateModelConfig,
  useValidateModelConfig,
} from '@/service/use-model-configs'
import EndpointFields from './endpoint-fields'
import {
  MODEL_CONFIG_TYPE_LABEL_KEYS,
  MODEL_CONFIG_TYPES,
  modelConfigTypeLabelKey,
} from './model-config-types'
import ModelInfoFields from './model-info-fields'
import ProviderSelect from './provider-select'
import { modelProviderOption } from './provider-options'

export { MODEL_CONFIG_TYPES }

const HTTP_URL_RE = /^https?:\/\/\S+$/i

/** 编辑态把后端只读的 secret 布局还原为表单行：key 明文 + value 留空（= 保留）。 */
const toInitialHeaderRows = (entry?: ModelConfigEntry | null): ExtraHeaderRow[] =>
  (entry?.extra_header_keys ?? []).map(key => ({ key, value: '' }))

const toJsonText = (value: Record<string, unknown> | null | undefined): string =>
  value && Object.keys(value).length > 0 ? JSON.stringify(value, null, 2) : ''

const parseJsonObject = (text: string): Record<string, unknown> | undefined => {
  const trimmed = text.trim()
  if (!trimmed) return undefined
  const parsed: unknown = JSON.parse(trimmed)
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) throw new Error('not an object')
  return parsed as Record<string, unknown>
}

/**
 * extra_headers payload 组装（后端按键合并）：
 * - 有值的行 → 覆盖/新增；既有键被整行删除 → 空串（删除）；既有键行留空 → 不上送（保留）。
 * - 全部无变化 → undefined（不动 secret）。
 */
export const buildExtraHeadersPayload = (
  rows: ExtraHeaderRow[],
  editing: boolean,
  originalKeys: string[],
): Record<string, string> | undefined => {
  const record: Record<string, string> = {}
  const seenKeys = new Set<string>()
  rows.forEach((row) => {
    const key = row.key.trim()
    if (!key) return
    seenKeys.add(key)
    if (row.value !== '') record[key] = row.value
  })
  if (editing) {
    originalKeys.forEach((key) => {
      if (!seenKeys.has(key)) record[key] = ''
    })
    return Object.keys(record).length > 0 ? record : undefined
  }
  return record
}

type ModelConfigFormProps = {
  /** null = 新建；否则编辑该条目。 */
  entry?: ModelConfigEntry | null
  defaultModelType?: ModelConfigModelType
  onClose: () => void
}

function ModelConfigForm({ entry, defaultModelType, onClose }: ModelConfigFormProps) {
  const { t } = useTranslation()
  const editing = !!entry

  const [name, setName] = useState(entry?.name ?? '')
  const [modelType, setModelType] = useState<ModelConfigModelType>(
    entry?.model_type as ModelConfigModelType ?? defaultModelType ?? 'llm',
  )
  const [provider, setProvider] = useState(entry?.litellm_provider ?? 'openai')
  const [model, setModel] = useState(entry?.model ?? '')
  const [apiBase, setApiBase] = useState(entry?.api_base ?? '')
  const [apiKey, setApiKey] = useState('')
  const [headerRows, setHeaderRows] = useState<ExtraHeaderRow[]>(() => toInitialHeaderRows(entry))
  const [defaultParamsJson, setDefaultParamsJson] = useState(toJsonText(entry?.default_model_parameters))
  const [modelInfoJson, setModelInfoJson] = useState(toJsonText(entry?.model_info))
  const [formError, setFormError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)

  const createMutation = useCreateModelConfig()
  const updateMutation = useUpdateModelConfig(entry?.id ?? '')
  const validateMutation = useValidateModelConfig()

  const apiBaseMode = modelProviderOption(provider)?.apiBase ?? 'optional'

  const validateForm = (): string | null => {
    if (!name.trim()) return t(($) => $['modelConfig.form.nameRequired'], { ns: 'common' })
    if (!model.trim()) return t(($) => $['modelConfig.form.modelRequired'], { ns: 'common' })
    const trimmedBase = apiBase.trim()
    if (apiBaseMode === 'required' && !trimmedBase)
      return t(($) => $['modelConfig.form.apiBaseInvalid'], { ns: 'common' })
    if (trimmedBase && !HTTP_URL_RE.test(trimmedBase))
      return t(($) => $['modelConfig.form.apiBaseInvalid'], { ns: 'common' })
    if (!editing && !apiKey)
      return t(($) => $['modelConfig.form.apiKeyRequired'], { ns: 'common' })
    try {
      parseJsonObject(defaultParamsJson)
      parseJsonObject(modelInfoJson)
    }
    catch {
      return t(($) => $['modelConfig.form.invalidJson'], { ns: 'common' })
    }
    return null
  }

  /** 保存后探测（契约 §6）：结果只用 toast 呈现，不阻塞保存结果。 */
  const probeAfterSave = (configId: string) => {
    validateMutation
      .mutateAsync(configId)
      .then(() => {
        toast.success(t(($) => $['modelConfig.validateSuccess'], { ns: 'common' }))
      })
      .catch(async (error) => {
        const body = await extractModelConfigError(error)
        toast.error(
          `${t(($) => $['modelConfig.validateFailed'], { ns: 'common' })}: ${body.message || body.code}`,
        )
      })
  }

  const handleSave = async () => {
    const errorText = validateForm()
    if (errorText) {
      setFormError(errorText)
      return
    }
    setFormError(null)
    setSaving(true)
    const extraHeaders = buildExtraHeadersPayload(headerRows, editing, entry?.extra_header_keys ?? [])
    try {
      let saved: ModelConfigEntry
      if (editing && entry) {
        const payload: ModelConfigUpdatePayload = {
          name: name.trim(),
          litellm_provider: provider,
          model: model.trim(),
          // api_base 为空串时不上送：PUT 语义 None=不动（无法表达"清空"，见契约 §4）。
          // 同理 default_model_parameters/model_info 留空即省略（PUT None=不动，无法清空）。
          ...(apiBase.trim() ? { api_base: apiBase.trim() } : {}),
          ...(apiKey ? { api_key: apiKey } : {}),
          ...(extraHeaders ? { extra_headers: extraHeaders } : {}),
          ...(parseJsonObject(defaultParamsJson)
            ? { default_model_parameters: parseJsonObject(defaultParamsJson) }
            : {}),
          ...(parseJsonObject(modelInfoJson) ? { model_info: parseJsonObject(modelInfoJson) } : {}),
        }
        saved = await updateMutation.mutateAsync(payload)
      }
      else {
        const payload: ModelConfigCreatePayload = {
          name: name.trim(),
          model_type: modelType,
          litellm_provider: provider,
          model: model.trim(),
          api_base: apiBase.trim() || null,
          api_key: apiKey,
          extra_headers: extraHeaders ?? {},
          ...(parseJsonObject(defaultParamsJson)
            ? { default_model_parameters: parseJsonObject(defaultParamsJson) }
            : {}),
          ...(parseJsonObject(modelInfoJson) ? { model_info: parseJsonObject(modelInfoJson) } : {}),
        }
        saved = await createMutation.mutateAsync(payload)
      }
      toast.success(t(($) => $['actionMsg.modifiedSuccessfully'], { ns: 'common' }))
      onClose()
      probeAfterSave(saved.id)
    }
    catch (error) {
      const body = await extractModelConfigError(error)
      setFormError(body.message || body.code || t(($) => $['modelConfig.form.saveFailed'], { ns: 'common' }))
    }
    finally {
      setSaving(false)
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
              'justify-start bg-components-panel-bg! p-0! shadow-xl data-[swipe-direction=right]:top-6 data-[swipe-direction=right]:right-2 data-[swipe-direction=right]:bottom-6 data-[swipe-direction=right]:h-auto data-[swipe-direction=right]:w-[480px] data-[swipe-direction=right]:max-w-[480px] data-[swipe-direction=right]:rounded-2xl data-[swipe-direction=right]:border-[0.5px] data-[swipe-direction=right]:border-components-panel-border',
            )}
          >
            <DrawerContent className="flex min-h-0 flex-1 flex-col p-0 pb-0">
              <div className="relative border-b border-divider-subtle p-4 pb-3">
                <div className="absolute top-3 right-3">
                  <ActionButton onClick={onClose}>
                    <span aria-hidden className="i-ri-close-line size-4" />
                  </ActionButton>
                </div>
                <div className="system-lg-semibold text-text-primary">
                  {editing
                    ? t(($) => $['modelConfig.form.editTitle'], { ns: 'common' })
                    : t(($) => $['modelConfig.form.createTitle'], { ns: 'common' })}
                </div>
              </div>

              <ScrollArea className="min-h-0 flex-1">
                <div className="flex flex-col gap-4 p-4">
                  <div className="flex flex-col gap-1">
                    <label className="system-sm-medium text-text-secondary" htmlFor="model-config-name">
                      {t(($) => $['modelConfig.form.name'], { ns: 'common' })}
                    </label>
                    <Input
                      id="model-config-name"
                      value={name}
                      placeholder={t(($) => $['modelConfig.form.namePlaceholder'], { ns: 'common' })}
                      onValueChange={setName}
                    />
                  </div>

                  <div className="flex flex-col gap-1">
                    <label className="system-sm-medium text-text-secondary" htmlFor="model-config-type">
                      {t(($) => $['modelConfig.form.modelType'], { ns: 'common' })}
                    </label>
                    <Select
                      value={modelType}
                      disabled={editing}
                      onValueChange={next => next && setModelType(next as ModelConfigModelType)}
                    >
                      <SelectTrigger className="w-full" id="model-config-type">
                        {/* base-ui 的 Select.Value 默认渲染原始 value（"llm"），需显式映射到 i18n label */}
                        <SelectValue>
                          {(next: string | null) =>
                            t(($) => $[modelConfigTypeLabelKey(next ?? 'llm')], { ns: 'common' })}
                        </SelectValue>
                      </SelectTrigger>
                      <SelectContent>
                        {MODEL_CONFIG_TYPES.map(type => (
                          <SelectItem key={type} value={type}>
                            {t(($) => $[MODEL_CONFIG_TYPE_LABEL_KEYS[type]], { ns: 'common' })}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </div>

                  <ProviderSelect value={provider} onValueChange={setProvider} />

                  <EndpointFields
                    apiBase={apiBase}
                    apiBaseMode={apiBaseMode}
                    apiKey={apiKey}
                    editing={editing}
                    headerRows={headerRows}
                    onApiBaseChange={setApiBase}
                    onApiKeyChange={setApiKey}
                    onHeaderRowsChange={setHeaderRows}
                  />

                  <ModelInfoFields
                    model={model}
                    defaultParamsJson={defaultParamsJson}
                    modelInfoJson={modelInfoJson}
                    onModelChange={setModel}
                    onDefaultParamsJsonChange={setDefaultParamsJson}
                    onModelInfoJsonChange={setModelInfoJson}
                  />

                  {formError && (
                    <p role="alert" className="system-sm-regular text-text-destructive">
                      {formError}
                    </p>
                  )}
                </div>
              </ScrollArea>

              <div className="flex items-center justify-end gap-2 border-t border-divider-subtle p-4">
                <Button variant="secondary" disabled={saving} onClick={onClose}>
                  {t(($) => $['modelConfig.form.cancel'], { ns: 'common' })}
                </Button>
                <Button variant="primary" disabled={saving} onClick={() => void handleSave()}>
                  {saving
                    ? t(($) => $['modelConfig.form.saving'], { ns: 'common' })
                    : t(($) => $['modelConfig.form.save'], { ns: 'common' })}
                </Button>
              </div>
            </DrawerContent>
          </DrawerPopup>
        </DrawerViewport>
      </DrawerPortal>
    </Drawer>
  )
}

export default ModelConfigForm
