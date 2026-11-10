'use client'
/**
 * 配置库条目选择器（agent-model-config ADR-9）。
 *
 * 供两处消费：Agent 编辑器模型字段（4.4）与账户设置默认模型区块（4.3）。
 * 选项 = 配置库条目；选中身份全走 entry.id（credential_ref），与插件形态无关。
 */
import type { ModelConfigEntry } from '@/service/use-model-configs'
import {
  Combobox,
  ComboboxContent,
  ComboboxEmpty,
  ComboboxInput,
  ComboboxInputGroup,
  ComboboxItem,
  ComboboxItemIndicator,
  ComboboxItemText,
  ComboboxList,
  ComboboxCollection,
  ComboboxTrigger,
  ComboboxValue,
} from '@langgenius/dify-ui/combobox'
import { cn } from '@langgenius/dify-ui/cn'
import { useMemo } from 'react'
import { useTranslation } from 'react-i18next'

export type ModelConfigSelectValue = {
  provider: string
  model: string
  credential_ref?: { type: string; id?: string | null; provider?: string | null } | null
}

type ModelConfigSelectProps = {
  entries: ModelConfigEntry[]
  value?: ModelConfigSelectValue | null
  onSelect: (entry: ModelConfigEntry) => void
  placeholder?: string
  triggerClassName?: string
  disabled?: boolean
}

/** value → 选中条目：credential_ref.id 精确优先，其次 litellm_provider + model 列匹配。 */
export const resolveSelectedEntry = (
  entries: ModelConfigEntry[],
  value?: ModelConfigSelectValue | null,
): ModelConfigEntry | undefined => {
  if (!value) return undefined
  const refId = value.credential_ref?.id
  if (refId) {
    const byId = entries.find((entry) => entry.id === refId)
    if (byId) return byId
  }
  return entries.find((entry) => entry.litellm_provider === value.provider && entry.model === value.model)
}

const entryLabel = (entry: ModelConfigEntry) => `${entry.name} · ${entry.litellm_provider} · ${entry.model}`

function ModelConfigSelect({ entries, value, onSelect, placeholder, triggerClassName, disabled }: ModelConfigSelectProps) {
  const { t } = useTranslation()
  const selected = useMemo(() => resolveSelectedEntry(entries, value) ?? null, [entries, value])
  const resolvedPlaceholder = placeholder ?? t(($) => $['modelConfig.selectPlaceholder'], { ns: 'common' })

  return (
    <Combobox
      items={entries}
      value={selected}
      onValueChange={(nextValue) => {
        if (!nextValue) return
        onSelect(nextValue)
      }}
      itemToStringLabel={(item: ModelConfigEntry) => entryLabel(item)}
      itemToStringValue={(item: ModelConfigEntry) => item.id}
      disabled={disabled}
    >
      <ComboboxTrigger className={cn('h-8 min-h-8 w-full px-2', triggerClassName)} aria-label={resolvedPlaceholder}>
        <ComboboxValue placeholder={resolvedPlaceholder}>
          {() => selected?.name ?? value?.model ?? resolvedPlaceholder}
        </ComboboxValue>
      </ComboboxTrigger>
      <ComboboxContent popupClassName="w-[var(--anchor-width)]">
        <div className="p-1 pb-0">
          <ComboboxInputGroup className="h-8 min-h-8 px-2">
            <span
              aria-hidden
              className="mr-0.5 i-ri-search-line size-4 shrink-0 text-components-input-text-placeholder"
            />
            <ComboboxInput
              aria-label={t(($) => $['modelConfig.searchPlaceholder'], { ns: 'common' })}
              placeholder={t(($) => $['modelConfig.searchPlaceholder'], { ns: 'common' })}
              className="block h-4.5 grow px-1 py-0 system-sm-regular text-components-input-text-filled"
            />
          </ComboboxInputGroup>
        </div>
        <ComboboxList>
          <ComboboxCollection>
            {(entry: ModelConfigEntry) => (
              <ComboboxItem key={entry.id} value={entry}>
                <ComboboxItemText>
                  <span className="flex min-w-0 flex-col">
                    <span className="truncate system-sm-medium">{entry.name}</span>
                    <span className="truncate system-xs-regular text-text-tertiary">
                      {entry.litellm_provider} · {entry.model}
                    </span>
                  </span>
                </ComboboxItemText>
                <ComboboxItemIndicator />
              </ComboboxItem>
            )}
          </ComboboxCollection>
        </ComboboxList>
        <ComboboxEmpty>{t(($) => $['modelConfig.noResults'], { ns: 'common' })}</ComboboxEmpty>
      </ComboboxContent>
    </Combobox>
  )
}

export default ModelConfigSelect
