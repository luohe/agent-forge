'use client'
/**
 * 配置表单模型信息区：model 名称 + 可折叠高级覆盖（default_model_parameters /
 * model_info，JSON 形态；留空 = 自动走 litellm 内置语义）。
 */
import { cn } from '@langgenius/dify-ui/cn'
import { Input } from '@langgenius/dify-ui/input'
import { Textarea } from '@langgenius/dify-ui/textarea'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'

type ModelInfoFieldsProps = {
  model: string
  defaultParamsJson: string
  modelInfoJson: string
  onModelChange: (value: string) => void
  onDefaultParamsJsonChange: (value: string) => void
  onModelInfoJsonChange: (value: string) => void
}

function ModelInfoFields({
  model,
  defaultParamsJson,
  modelInfoJson,
  onModelChange,
  onDefaultParamsJsonChange,
  onModelInfoJsonChange,
}: ModelInfoFieldsProps) {
  const { t } = useTranslation()
  const [advancedOpen, setAdvancedOpen] = useState(false)

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-col gap-1">
        <label className="system-sm-medium text-text-secondary" htmlFor="model-config-model">
          {t(($) => $['modelConfig.form.model'], { ns: 'common' })}
        </label>
        <Input
          id="model-config-model"
          value={model}
          placeholder={t(($) => $['modelConfig.form.modelPlaceholder'], { ns: 'common' })}
          onValueChange={onModelChange}
        />
      </div>

      <div className="flex flex-col gap-2">
        <button
          type="button"
          className="flex items-center gap-1 system-sm-medium text-text-secondary"
          aria-expanded={advancedOpen}
          onClick={() => setAdvancedOpen(open => !open)}
        >
          <span
            aria-hidden
            className={cn('i-ri-arrow-right-s-line size-4 transition-transform', advancedOpen && 'rotate-90')}
          />
          {t(($) => $['modelConfig.form.advanced'], { ns: 'common' })}
        </button>
        {advancedOpen && (
          <div className="flex flex-col gap-4 rounded-lg border border-divider-subtle p-3">
            <div className="flex flex-col gap-1">
              <label className="system-xs-medium text-text-secondary" htmlFor="model-config-default-params">
                {t(($) => $['modelConfig.form.defaultParams'], { ns: 'common' })}
              </label>
              <Textarea
                id="model-config-default-params"
                value={defaultParamsJson}
                placeholder='{"temperature": 0.7}'
                rows={3}
                onValueChange={onDefaultParamsJsonChange}
              />
            </div>
            <div className="flex flex-col gap-1">
              <label className="system-xs-medium text-text-secondary" htmlFor="model-config-model-info">
                {t(($) => $['modelConfig.form.modelInfo'], { ns: 'common' })}
              </label>
              <Textarea
                id="model-config-model-info"
                value={modelInfoJson}
                placeholder='{"max_input_tokens": 128000}'
                rows={3}
                onValueChange={onModelInfoJsonChange}
              />
            </div>
            <p className="system-xs-regular text-text-tertiary">
              {t(($) => $['modelConfig.form.autoHint'], { ns: 'common' })}
            </p>
          </div>
        )}
      </div>
    </div>
  )
}

export default ModelInfoFields
