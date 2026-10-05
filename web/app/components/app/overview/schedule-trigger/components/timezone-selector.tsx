import {
  Combobox,
  ComboboxCollection,
  ComboboxContent,
  ComboboxEmpty,
  ComboboxInput,
  ComboboxInputGroup,
  ComboboxItem,
  ComboboxItemIndicator,
  ComboboxItemText,
  ComboboxList,
  ComboboxTrigger,
  ComboboxValue,
} from '@langgenius/dify-ui/combobox'
import { useTranslation } from 'react-i18next'
import { timezones } from '@/utils/timezone'

type TimezoneSelectorProps = {
  value?: string
  onChange: (timezone: string) => void
}

const getTimezoneLabel = (item: (typeof timezones)[number]) => item.name
const getTimezoneValue = (item: (typeof timezones)[number]) => item.value

const TimezoneSelector = ({ value, onChange }: TimezoneSelectorProps) => {
  const { t } = useTranslation()
  const selected = timezones.find((item) => item.value === value) ?? null

  return (
    <Combobox
      items={timezones}
      value={selected}
      onValueChange={(nextValue) => {
        if (!nextValue) return
        onChange(nextValue.value)
      }}
      itemToStringLabel={getTimezoneLabel}
      itemToStringValue={getTimezoneValue}
    >
      <ComboboxTrigger className="h-8 min-h-8 w-full px-2">
        <ComboboxValue placeholder={t(($) => $['placeholder.select'], { ns: 'common' })}>
          {(item: (typeof timezones)[number] | null) =>
            item?.name ?? t(($) => $['placeholder.select'], { ns: 'common' })
          }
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
              aria-label={t(($) => $['timezone.search'], { ns: 'appOverview' })}
              placeholder={t(($) => $['timezone.search'], { ns: 'appOverview' })}
              className="block h-4.5 grow px-1 py-0 system-sm-regular text-components-input-text-filled"
            />
          </ComboboxInputGroup>
        </div>
        <ComboboxList>
          <ComboboxCollection>
            {(item: (typeof timezones)[number]) => (
              <ComboboxItem key={item.value} value={item}>
                <ComboboxItemText>{item.name}</ComboboxItemText>
                <ComboboxItemIndicator />
              </ComboboxItem>
            )}
          </ComboboxCollection>
        </ComboboxList>
        <ComboboxEmpty>{t(($) => $['timezone.noResults'], { ns: 'appOverview' })}</ComboboxEmpty>
      </ComboboxContent>
    </Combobox>
  )
}

export default TimezoneSelector
