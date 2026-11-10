'use client'
/**
 * 配置表单端点区：api_base + api_key + extra_headers 键值编辑。
 *
 * secret 语义：编辑态 api_key 留空 = 保留不覆盖（后端 merge：None=保留）；
 * extra_headers 行 value 留空 = 保留既有值且不随 payload 上送，删除行则携带空串键由后端删除。
 */
import type { ModelProviderApiBaseMode } from './provider-options'
import { Button } from '@langgenius/dify-ui/button'
import { Input } from '@langgenius/dify-ui/input'
import { useTranslation } from 'react-i18next'

export type ExtraHeaderRow = {
  key: string
  value: string
}

type EndpointFieldsProps = {
  apiBase: string
  apiBaseMode: ModelProviderApiBaseMode
  apiKey: string
  editing: boolean
  headerRows: ExtraHeaderRow[]
  onApiBaseChange: (value: string) => void
  onApiKeyChange: (value: string) => void
  onHeaderRowsChange: (rows: ExtraHeaderRow[]) => void
}

function EndpointFields({
  apiBase,
  apiBaseMode,
  apiKey,
  editing,
  headerRows,
  onApiBaseChange,
  onApiKeyChange,
  onHeaderRowsChange,
}: EndpointFieldsProps) {
  const { t } = useTranslation()

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-col gap-1">
        <label className="system-sm-medium text-text-secondary" htmlFor="model-config-api-base">
          API Base
          <span className="ml-1 system-xs-regular text-text-tertiary">
            {apiBaseMode === 'required'
              ? t(($) => $['modelConfig.form.apiBaseRequired'], { ns: 'common' })
              : t(($) => $['modelConfig.form.apiBaseOptional'], { ns: 'common' })}
          </span>
        </label>
        <Input
          id="model-config-api-base"
          value={apiBase}
          placeholder="https://gateway.example.com/v1"
          onValueChange={onApiBaseChange}
        />
        {apiBaseMode === 'optional' && (
          <p className="system-xs-regular text-text-tertiary">
            {t(($) => $['modelConfig.form.apiBaseAutoHint'], { ns: 'common' })}
          </p>
        )}
      </div>

      <div className="flex flex-col gap-1">
        <label className="system-sm-medium text-text-secondary" htmlFor="model-config-api-key">
          API Key
        </label>
        <Input
          id="model-config-api-key"
          type="password"
          value={apiKey}
          placeholder={editing ? t(($) => $['modelConfig.form.apiKeyKeepHint'], { ns: 'common' }) : 'sk-...'}
          autoComplete="new-password"
          onValueChange={onApiKeyChange}
        />
        {editing && (
          <p className="system-xs-regular text-text-tertiary">
            {t(($) => $['modelConfig.form.apiKeyKeepHint'], { ns: 'common' })}
          </p>
        )}
      </div>

      <div className="flex flex-col gap-2">
        <span className="system-sm-medium text-text-secondary">
          {t(($) => $['modelConfig.form.extraHeaders'], { ns: 'common' })}
        </span>
        {headerRows.map((row, index) => (
          <div key={index} className="flex items-center gap-2">
            <Input
              aria-label={t(($) => $['modelConfig.form.headerKey'], { ns: 'common' })}
              value={row.key}
              placeholder={t(($) => $['modelConfig.form.headerKey'], { ns: 'common' })}
              onValueChange={(value) => {
                const next = headerRows.slice()
                next[index] = { ...row, key: value }
                onHeaderRowsChange(next)
              }}
            />
            <Input
              aria-label={t(($) => $['modelConfig.form.headerValue'], { ns: 'common' })}
              type="password"
              value={row.value}
              placeholder={
                editing
                  ? t(($) => $['modelConfig.form.headerValueKeepHint'], { ns: 'common' })
                  : t(($) => $['modelConfig.form.headerValue'], { ns: 'common' })
              }
              autoComplete="off"
              onValueChange={(value) => {
                const next = headerRows.slice()
                next[index] = { ...row, value }
                onHeaderRowsChange(next)
              }}
            />
            <Button
              type="button"
              variant="ghost"
              aria-label={t(($) => $['modelConfig.delete'], { ns: 'common' })}
              onClick={() => onHeaderRowsChange(headerRows.filter((_, i) => i !== index))}
            >
              <span aria-hidden className="i-ri-delete-bin-line size-4" />
            </Button>
          </div>
        ))}
        <div>
          <Button
            type="button"
            variant="secondary"
            onClick={() => onHeaderRowsChange([...headerRows, { key: '', value: '' }])}
          >
            <span aria-hidden className="i-ri-add-line size-4" />
            {t(($) => $['modelConfig.form.addHeader'], { ns: 'common' })}
          </Button>
        </div>
      </div>
    </div>
  )
}

export default EndpointFields
