'use client'
/**
 * litellm provider 下拉（白名单 + 官方文档链接），替代旧插件市场的 provider 选择。
 */
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@langgenius/dify-ui/select'
import { useTranslation } from 'react-i18next'
import { LITELLM_PROVIDER_DOC_BASE, MODEL_PROVIDER_OPTIONS, modelProviderOption } from './provider-options'

type ProviderSelectProps = {
  value: string
  disabled?: boolean
  onValueChange: (value: string) => void
}

function ProviderSelect({ value, disabled, onValueChange }: ProviderSelectProps) {
  const { t } = useTranslation()
  const selectedOption = modelProviderOption(value)

  return (
    <div className="flex flex-col gap-1">
      <label className="system-sm-medium text-text-secondary" htmlFor="model-config-provider">
        {t(($) => $['modelConfig.form.provider'], { ns: 'common' })}
      </label>
      <div className="flex items-center gap-2">
        <Select value={value} disabled={disabled} onValueChange={next => next && onValueChange(next)}>
          <SelectTrigger className="w-full" id="model-config-provider">
            {/* base-ui 的 Select.Value 默认渲染原始 value（"openai"），需显式映射到 label */}
            <SelectValue placeholder={t(($) => $['modelConfig.form.provider'], { ns: 'common' })}>
              {(next: string | null) => modelProviderOption(next ?? '')?.label ?? next}
            </SelectValue>
          </SelectTrigger>
          <SelectContent>
            {MODEL_PROVIDER_OPTIONS.map(option => (
              <SelectItem key={option.value} value={option.value}>
                {option.label}
                <span className="ml-1 text-text-tertiary">{option.value}</span>
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        {selectedOption && (
          <a
            className="shrink-0 system-xs-regular text-text-accent hover:underline"
            href={`${LITELLM_PROVIDER_DOC_BASE}/${selectedOption.docPath}`}
            target="_blank"
            rel="noreferrer"
          >
            {t(($) => $['modelConfig.form.providerDocs'], { ns: 'common' })}
          </a>
        )}
      </div>
    </div>
  )
}

export default ProviderSelect
