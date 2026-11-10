'use client'
/**
 * 默认模型区块（4.3，ADR-7）：每种 model_type 一行下拉，选项 = 配置库该类型的活跃条目。
 *
 * 保存仍走既有 POST /workspaces/current/default-model，请求形状不变
 * （model_settings: [{model_type, provider, model}]），provider=litellm_provider、
 * model=配置条目 name（后端白名单分支按 name 解析回条目，见 ADR-7 重定向）。
 */
import type { ModelConfigEntry, ModelConfigModelType } from '@/service/use-model-configs'
import { Button } from '@langgenius/dify-ui/button'
import { cn } from '@langgenius/dify-ui/cn'
import { Collapsible, CollapsiblePanel, CollapsibleTrigger } from '@langgenius/dify-ui/collapsible'
import { toast } from '@langgenius/dify-ui/toast'
import { useQueryClient } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { updateDefaultModel } from '@/service/common'
import { commonQueryKeys } from '@/service/use-common'
import { ModelTypeEnum } from '../declarations'
import { useDefaultModel } from '../hooks'
import ModelConfigSelect from './model-config-select'

const DEFAULT_MODEL_ROWS: Array<{
  modelTypeEnum: ModelTypeEnum
  configModelType: ModelConfigModelType
  labelKey: `modelConfig.types.${ModelConfigModelType}`
}> = [
  { modelTypeEnum: ModelTypeEnum.textGeneration, configModelType: 'llm', labelKey: 'modelConfig.types.llm' },
  { modelTypeEnum: ModelTypeEnum.textEmbedding, configModelType: 'text_embedding', labelKey: 'modelConfig.types.text_embedding' },
  { modelTypeEnum: ModelTypeEnum.rerank, configModelType: 'rerank', labelKey: 'modelConfig.types.rerank' },
  { modelTypeEnum: ModelTypeEnum.speech2text, configModelType: 'speech2text', labelKey: 'modelConfig.types.speech2text' },
  { modelTypeEnum: ModelTypeEnum.tts, configModelType: 'tts', labelKey: 'modelConfig.types.tts' },
]

type DefaultModelRowProps = {
  modelTypeEnum: ModelTypeEnum
  configModelType: ModelConfigModelType
  labelKey: `modelConfig.types.${ModelConfigModelType}`
  entries: ModelConfigEntry[]
  selected?: ModelConfigEntry
  onSelect: (modelTypeEnum: ModelTypeEnum, entry: ModelConfigEntry) => void
}

function DefaultModelRow({
  modelTypeEnum,
  configModelType,
  labelKey,
  entries,
  selected,
  onSelect,
}: DefaultModelRowProps) {
  const { t } = useTranslation()
  const { data: defaultModel } = useDefaultModel(modelTypeEnum)

  // 当前值：草稿选择优先，否则 GET 重定向后的 {provider: litellm_provider, model: 条目 name}。
  // ModelConfigSelect 解析失败时 trigger 直接展示 value.model（即条目 name），无需额外映射。
  const value = selected
    ? { provider: selected.litellm_provider, model: selected.model, credential_ref: { type: 'model_config', id: selected.id } }
    : defaultModel
      ? { provider: defaultModel.provider.provider, model: defaultModel.model }
      : undefined

  return (
    <div className="flex items-center gap-3">
      <span className="w-28 shrink-0 system-sm-medium text-text-secondary">
        {t(($) => $[labelKey], { ns: 'common' })}
      </span>
      <div className="min-w-0 flex-1">
        <ModelConfigSelect
          entries={entries.filter(entry => entry.model_type === configModelType)}
          value={value}
          placeholder={t(($) => $['modelConfig.defaultBlock.unset'], { ns: 'common' })}
          onSelect={entry => onSelect(modelTypeEnum, entry)}
        />
      </div>
    </div>
  )
}

type DefaultModelBlockProps = {
  entries: ModelConfigEntry[]
}

function DefaultModelBlock({ entries }: DefaultModelBlockProps) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  // 默认模型是低频入口（见需求反馈），默认收起，点击标题展开。
  const [open, setOpen] = useState(false)
  const [draft, setDraft] = useState<Partial<Record<ModelTypeEnum, ModelConfigEntry>>>({})
  const [saving, setSaving] = useState(false)
  const activeEntries = useMemo(() => entries.filter(entry => entry.is_active), [entries])
  const dirty = Object.keys(draft).length > 0

  const handleSave = async () => {
    setSaving(true)
    try {
      // 请求形状不变（ADR-7）：只携带已选行，缺省行后端跳过。
      const modelSettings = DEFAULT_MODEL_ROWS
        .map(({ modelTypeEnum }) => {
          const entry = draft[modelTypeEnum]
          return entry
            ? { model_type: modelTypeEnum, provider: entry.litellm_provider, model: entry.name }
            : null
        })
        .filter(Boolean)
      await updateDefaultModel({
        url: '/workspaces/current/default-model',
        body: { model_settings: modelSettings },
      })
      DEFAULT_MODEL_ROWS.forEach(({ modelTypeEnum }) => {
        queryClient.invalidateQueries({ queryKey: commonQueryKeys.defaultModel(modelTypeEnum) })
      })
      setDraft({})
      toast.success(t(($) => $['actionMsg.modifiedSuccessfully'], { ns: 'common' }))
    }
    catch {
      toast.error(t(($) => $['modelConfig.defaultBlock.saveFailed'], { ns: 'common' }))
    }
    finally {
      setSaving(false)
    }
  }

  return (
    <Collapsible
      open={open}
      onOpenChange={setOpen}
      className="rounded-xl border-[0.5px] border-components-panel-border bg-components-panel-bg"
    >
      <CollapsibleTrigger className="min-h-0 w-full items-center justify-between rounded-none px-4 py-3 text-start">
        <h2 className="system-md-semibold text-text-primary">
          {t(($) => $['modelConfig.defaultBlock.title'], { ns: 'common' })}
        </h2>
        <span
          aria-hidden
          className={cn(
            'i-ri-arrow-down-s-line size-4 shrink-0 text-text-tertiary transition-transform',
            !open && '-rotate-90',
          )}
        />
      </CollapsibleTrigger>
      <CollapsiblePanel className="px-4 pb-4">
        <div className="flex flex-col gap-2">
          <p className="system-xs-regular text-text-tertiary">
            {t(($) => $['modelConfig.defaultBlock.hint'], { ns: 'common' })}
          </p>
          <div className="mt-1 flex flex-col gap-2">
            {DEFAULT_MODEL_ROWS.map(row => (
              <DefaultModelRow
                key={row.modelTypeEnum}
                {...row}
                entries={activeEntries}
                selected={draft[row.modelTypeEnum]}
                onSelect={(modelTypeEnum, entry) =>
                  setDraft(previous => ({ ...previous, [modelTypeEnum]: entry }))
                }
              />
            ))}
          </div>
          <div className="mt-3 flex justify-end">
            <Button variant="primary" disabled={!dirty || saving} onClick={() => void handleSave()}>
              {t(($) => $['modelConfig.defaultBlock.save'], { ns: 'common' })}
            </Button>
          </div>
        </div>
      </CollapsiblePanel>
    </Collapsible>
  )
}

export default DefaultModelBlock
