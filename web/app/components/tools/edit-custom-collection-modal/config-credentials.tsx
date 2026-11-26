'use client'
import type { Credential } from '@/app/components/tools/types'
import { Button } from '@langgenius/dify-ui/button'
import { cn } from '@langgenius/dify-ui/cn'
import {
  Drawer,
  DrawerBackdrop,
  DrawerCloseButton,
  DrawerContent,
  DrawerPopup,
  DrawerPortal,
  DrawerTitle,
  DrawerViewport,
} from '@langgenius/dify-ui/drawer'
import { Field, FieldItem, FieldLabel } from '@langgenius/dify-ui/field'
import { Fieldset, FieldsetLegend } from '@langgenius/dify-ui/fieldset'
import { Input } from '@langgenius/dify-ui/input'
import { Radio, RadioGroup } from '@langgenius/dify-ui/radio'
import { ScrollArea } from '@langgenius/dify-ui/scroll-area'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { v4 as uuid } from 'uuid'
import { Infotip } from '@/app/components/base/infotip'
import type { HeaderItem } from '@/app/components/tools/mcp/headers-input'
import HeadersInput from '@/app/components/tools/mcp/headers-input'
import { AuthType } from '@/app/components/tools/types'

type Props = Readonly<{
  positionCenter?: boolean
  credential: Credential
  onChange: (credential: Credential) => void
  onHide: () => void
}>

type ItemProps<Value = string> = {
  text: string
  value: Value
  isChecked: boolean
}

function isHeaderAuth(authType: AuthType) {
  return authType === AuthType.apiKeyHeader || authType === AuthType.apiKey
}

function emptyHeaderItem(): HeaderItem {
  return { id: uuid(), key: '', value: '' }
}

function headerItemsFromCredential(credential: Credential): HeaderItem[] {
  const headers = credential.headers
  if (headers && Object.keys(headers).length > 0) {
    return Object.entries(headers).map(([key, value]) => ({
      id: uuid(),
      key,
      value,
    }))
  }
  if (credential.auth_type === AuthType.apiKeyQuery)
    return [emptyHeaderItem()]
  if (credential.api_key_header || credential.api_key_value) {
    return [
      {
        id: uuid(),
        key: credential.api_key_header || 'Authorization',
        value: credential.api_key_value || '',
      },
    ]
  }
  return [emptyHeaderItem()]
}

function headersFromItems(items: HeaderItem[]): Record<string, string> {
  const headers: Record<string, string> = {}
  const seen = new Set<string>()
  for (const item of items) {
    const key = item.key.trim()
    const identity = key.toLowerCase()
    if (!key || item.value === '' || seen.has(identity)) continue
    seen.add(identity)
    headers[key] = item.value
  }
  return headers
}

function headerFormError(
  items: HeaderItem[],
  translate: (key: 'headerRequired' | 'headerIncomplete' | 'headerDuplicate') => string,
): string | null {
  const active = items.filter((item) => item.key.trim() !== '' || item.value !== '')
  if (active.length === 0) return translate('headerRequired')

  const seen = new Set<string>()
  for (const item of active) {
    const key = item.key.trim()
    const identity = key.toLowerCase()
    if (!key || item.value === '') {
      return key ? `${key}: ${translate('headerIncomplete')}` : translate('headerIncomplete')
    }
    if (seen.has(identity)) return `${key}: ${translate('headerDuplicate')}`
    seen.add(identity)
  }
  return null
}

function SelectItem<Value = string>({ text, value, isChecked }: ItemProps<Value>) {
  return (
    <FieldItem>
      <FieldLabel
        className={cn(
          isChecked
            ? 'border-2 border-util-colors-indigo-indigo-600 bg-components-panel-on-panel-item-bg shadow-sm'
            : 'border border-components-card-border',
          'flex h-9 w-full min-w-0 cursor-pointer items-center gap-2 rounded-xl bg-components-panel-on-panel-item-bg px-3 text-left outline-hidden hover:bg-components-panel-on-panel-item-bg-hover focus-visible:ring-1 focus-visible:ring-components-input-border-hover',
        )}
      >
        <Radio<Value> value={value} />
        <div className="min-w-0 truncate system-sm-regular text-text-primary">{text}</div>
      </FieldLabel>
    </FieldItem>
  )
}

export default function ConfigCredential({ positionCenter, credential, onChange, onHide }: Props) {
  const { t } = useTranslation()
  const [tempCredential, setTempCredential] = useState<Credential>(() =>
    credential.auth_type === AuthType.apiKey
      ? { ...credential, auth_type: AuthType.apiKeyHeader }
      : credential,
  )
  const [headerItems, setHeaderItems] = useState<HeaderItem[]>(() =>
    headerItemsFromCredential(credential),
  )
  const [headerError, setHeaderError] = useState<string | null>(null)
  const [queryParam, setQueryParam] = useState(credential.api_key_query_param || 'key')
  const [queryValue, setQueryValue] = useState(() =>
    isHeaderAuth(credential.auth_type) ? '' : credential.api_key_value || '',
  )
  const translateHeaderError = (key: 'headerRequired' | 'headerIncomplete' | 'headerDuplicate') => {
    if (key === 'headerRequired')
      return t(($) => $['createTool.authMethod.headerRequired'], { ns: 'tools' })
    if (key === 'headerIncomplete')
      return t(($) => $['createTool.authMethod.headerIncomplete'], { ns: 'tools' })
    return t(($) => $['createTool.authMethod.headerDuplicate'], { ns: 'tools' })
  }
  const updateHeaderItems = (items: HeaderItem[]) => {
    setHeaderItems(items)
    setHeaderError(null)
  }
  const handleAuthTypeChange = (value: AuthType) => {
    if (value === AuthType.none) {
      setTempCredential({ auth_type: value })
      return
    }

    if (value === AuthType.apiKeyHeader) {
      setHeaderError(null)
      setTempCredential({ auth_type: value })
      return
    }

    setTempCredential({
      auth_type: value,
      api_key_query_param: queryParam || 'key',
      api_key_value: queryValue,
    })
  }

  return (
    <Drawer
      open
      modal
      disablePointerDismissal
      swipeDirection="right"
      onOpenChange={(open) => {
        if (!open) onHide()
      }}
    >
      <DrawerPortal>
        <DrawerBackdrop forceRender />
        <DrawerViewport>
          <DrawerPopup
            className={cn(
              'data-[swipe-direction=right]:top-2 data-[swipe-direction=right]:bottom-auto data-[swipe-direction=right]:h-fit data-[swipe-direction=right]:max-h-[calc(100dvh-1rem)] data-[swipe-direction=right]:w-130 data-[swipe-direction=right]:max-w-[calc(100vw-1rem)] data-[swipe-direction=right]:rounded-xl data-[swipe-direction=right]:border-r-[0.5px] data-[swipe-direction=right]:border-divider-subtle',
              positionCenter
                ? 'data-[swipe-direction=right]:right-[max(0.5rem,calc(50%-260px))]'
                : 'data-[swipe-direction=right]:right-2',
            )}
          >
            <DrawerContent className="flex min-h-0 flex-1 flex-col overflow-hidden p-0 pb-0">
              <div className="shrink-0 border-b border-divider-regular py-4">
                <div className="flex h-6 items-center justify-between pr-5 pl-6">
                  <DrawerTitle className="min-w-0 truncate system-xl-semibold text-text-primary">
                    {t(($) => $['createTool.authMethod.title'], { ns: 'tools' })}
                  </DrawerTitle>
                  <DrawerCloseButton
                    aria-label={t(($) => $['operation.close'], { ns: 'common' })}
                    className="size-6 rounded-md"
                  />
                </div>
              </div>
              <ScrollArea
                className="min-h-0 flex-1 overflow-hidden"
                slotClassNames={{
                  viewport: 'overscroll-contain',
                  content: 'space-y-4 pt-2 pr-8 pl-6',
                }}
              >
                <Field name="auth_type" className="contents">
                  <Fieldset
                    render={
                      <RadioGroup<AuthType>
                        className="grid grid-cols-[repeat(auto-fit,minmax(8.5rem,1fr))] gap-2"
                        value={tempCredential.auth_type}
                        onValueChange={handleAuthTypeChange}
                      />
                    }
                  >
                    <FieldsetLegend className="col-span-full py-2 system-sm-medium text-text-primary">
                      {t(($) => $['createTool.authMethod.type'], { ns: 'tools' })}
                    </FieldsetLegend>
                    <SelectItem<AuthType>
                      text={t(($) => $['createTool.authMethod.types.none'], { ns: 'tools' })}
                      value={AuthType.none}
                      isChecked={tempCredential.auth_type === AuthType.none}
                    />
                    <SelectItem<AuthType>
                      text={t(($) => $['createTool.authMethod.types.api_key_header'], {
                        ns: 'tools',
                      })}
                      value={AuthType.apiKeyHeader}
                      isChecked={tempCredential.auth_type === AuthType.apiKeyHeader}
                    />
                    <SelectItem<AuthType>
                      text={t(($) => $['createTool.authMethod.types.api_key_query'], {
                        ns: 'tools',
                      })}
                      value={AuthType.apiKeyQuery}
                      isChecked={tempCredential.auth_type === AuthType.apiKeyQuery}
                    />
                  </Fieldset>
                </Field>
                {tempCredential.auth_type === AuthType.apiKeyHeader && (
                  <div>
                    <div className="py-2 system-sm-medium text-text-primary">
                      {t(($) => $['mcp.modal.headers'], { ns: 'tools' })}
                    </div>
                    <HeadersInput
                      headersItems={headerItems}
                      onChange={updateHeaderItems}
                      isMasked={headerItems.some((item) => item.value.includes('*'))}
                    />
                    {headerError && (
                      <div className="system-xs-regular text-text-destructive" role="alert">
                        {headerError}
                      </div>
                    )}
                  </div>
                )}
                {tempCredential.auth_type === AuthType.apiKeyQuery && (
                  <>
                    <div>
                      <div className="flex items-center py-2 system-sm-medium text-text-primary">
                        {t(($) => $['createTool.authMethod.queryParam'], { ns: 'tools' })}
                        <Infotip
                          aria-label={t(($) => $['createTool.authMethod.queryParamTooltip'], {
                            ns: 'tools',
                          })}
                          className="ml-0.5 size-4"
                          popupClassName="w-[261px] text-text-tertiary"
                        >
                          {t(($) => $['createTool.authMethod.queryParamTooltip'], { ns: 'tools' })}
                        </Infotip>
                      </div>
                      <Input
                        value={queryParam}
                        onChange={(e) => setQueryParam(e.target.value)}
                        placeholder={t(
                          ($) => $['createTool.authMethod.types.queryParamPlaceholder'],
                          {
                            ns: 'tools',
                          },
                        )!}
                      />
                    </div>
                    <div>
                      <div className="py-2 system-sm-medium text-text-primary">
                        {t(($) => $['createTool.authMethod.value'], { ns: 'tools' })}
                      </div>
                      <Input
                        value={queryValue}
                        onChange={(e) => setQueryValue(e.target.value)}
                        placeholder={t(
                          ($) => $['createTool.authMethod.types.apiValuePlaceholder'],
                          {
                            ns: 'tools',
                          },
                        )!}
                      />
                    </div>
                  </>
                )}
              </ScrollArea>
              <div className="mt-4 flex shrink-0 justify-end space-x-2 px-6 py-4">
                <Button onClick={onHide}>
                  {t(($) => $['operation.cancel'], { ns: 'common' })}
                </Button>
                <Button
                  variant="primary"
                  onClick={() => {
                    if (tempCredential.auth_type === AuthType.apiKeyHeader) {
                      const error = headerFormError(headerItems, translateHeaderError)
                      if (error) {
                        setHeaderError(error)
                        return
                      }
                      onChange({
                        auth_type: AuthType.apiKeyHeader,
                        headers: headersFromItems(headerItems),
                      })
                      onHide()
                      return
                    }
                    if (tempCredential.auth_type === AuthType.apiKeyQuery) {
                      onChange({
                        auth_type: AuthType.apiKeyQuery,
                        api_key_query_param: queryParam || 'key',
                        api_key_value: queryValue,
                      })
                      onHide()
                      return
                    }
                    onChange({ auth_type: AuthType.none })
                    onHide()
                  }}
                >
                  {t(($) => $['operation.save'], { ns: 'common' })}
                </Button>
              </div>
            </DrawerContent>
          </DrawerPopup>
        </DrawerViewport>
      </DrawerPortal>
    </Drawer>
  )
}
