'use client'

import type { WebAppAccessMember } from '@dify/contracts/api/console/apps/types.gen'
import type { PropsWithChildren } from 'react'
import type { AccessMode } from '@/models/access-control'
import { Avatar } from '@langgenius/dify-ui/avatar'
import { Button } from '@langgenius/dify-ui/button'
import { cn } from '@langgenius/dify-ui/cn'
import {
  Combobox,
  ComboboxContent,
  ComboboxEmpty,
  ComboboxInput,
  ComboboxInputGroup,
  ComboboxItem,
  ComboboxItemText,
  ComboboxList,
  ComboboxStatus,
  ComboboxTrigger,
} from '@langgenius/dify-ui/combobox'
import {
  Dialog,
  DialogCloseButton,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from '@langgenius/dify-ui/dialog'
import { RadioGroup, RadioItem } from '@langgenius/dify-ui/radio'
import { Switch } from '@langgenius/dify-ui/switch'
import { useQuery } from '@tanstack/react-query'
import { useDebounce } from 'ahooks'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { AccessMode as AppAccessMode, isAccessMode } from '@/models/access-control'
import { consoleQuery } from '@/service/client'

export type WebAppAccessControlDialogProps = {
  open: boolean
  appId: string
  initialMode?: string | null
  initialSsoEnabled?: boolean | null
  saving?: boolean
  onClose: () => void
  onSubmit: (mode: AccessMode, ssoEnabled: boolean, members: WebAppAccessMember[]) => void
}

export function WebAppAccessControlDialog({
  open,
  appId,
  initialMode,
  initialSsoEnabled,
  saving,
  onClose,
  onSubmit,
}: WebAppAccessControlDialogProps) {
  return (
    <Dialog open={open} disablePointerDismissal onOpenChange={(open) => !open && onClose()}>
      <DialogContent
        className={cn(
          'h-auto max-h-[calc(100dvh-2rem)] min-h-[323px] w-[600px] max-w-none overflow-y-auto rounded-2xl border-none bg-components-panel-bg p-0 shadow-xl transition-shadow',
        )}
      >
        <DialogCloseButton className="top-5 right-5 size-8" />
        {open && (
          <WebAppAccessControlDialogBody
            key={initialMode ?? ''}
            appId={appId}
            initialMode={initialMode}
            initialSsoEnabled={initialSsoEnabled}
            saving={saving}
            onClose={onClose}
            onSubmit={onSubmit}
          />
        )}
      </DialogContent>
    </Dialog>
  )
}

function WebAppAccessControlDialogBody({
  appId,
  initialMode,
  initialSsoEnabled,
  saving,
  onClose,
  onSubmit,
}: Omit<WebAppAccessControlDialogProps, 'open'>) {
  const { t } = useTranslation()
  const [currentMode, setCurrentMode] = useState<AccessMode>(() =>
    isAccessMode(initialMode) ? initialMode : AppAccessMode.PUBLIC,
  )
  const [ssoEnabled, setSsoEnabled] = useState(Boolean(initialSsoEnabled))
  const [members, setMembers] = useState<WebAppAccessMember[] | null>(null)

  const membersQuery = useQuery(
    consoleQuery.apps.byAppId.webappAccessControl.get.queryOptions({
      input: { params: { app_id: appId } },
      staleTime: 0,
      gcTime: 0,
      refetchOnMount: 'always',
    }),
  )

  // 白名单初值以服务端为准:首查返回前禁用确认,避免以空数组确认而误清空。
  const isLoadingMembers = membersQuery.isLoading && members === null
  const selectedMembers = members ?? membersQuery.data?.members ?? []

  const specificSelected = currentMode === AppAccessMode.SPECIFIC_GROUPS_MEMBERS
  const specificEmpty = specificSelected && selectedMembers.length === 0
  const confirmDisabled = !!saving || specificEmpty || (specificSelected && isLoadingMembers)

  const handleConfirm = () => {
    if (confirmDisabled) return
    onSubmit(currentMode, ssoEnabled, specificSelected ? selectedMembers : [])
  }

  return (
    <div className="flex flex-col gap-y-3">
      <div className="pt-6 pr-14 pb-3 pl-6">
        <DialogTitle className="title-2xl-semi-bold text-text-primary">
          {t(($) => $['accessControlDialog.title'], { ns: 'app' })}
        </DialogTitle>
        <DialogDescription className="mt-1 system-xs-regular text-text-tertiary">
          {t(($) => $['accessControlDialog.description'], { ns: 'app' })}
        </DialogDescription>
      </div>
      <RadioGroup<AccessMode>
        value={currentMode}
        onValueChange={setCurrentMode}
        className="flex flex-col items-stretch gap-y-1 px-6 pb-3"
        aria-labelledby="webapp-access-control-options-label"
        disabled={saving}
      >
        <div className="leading-6">
          <p
            id="webapp-access-control-options-label"
            className="system-sm-medium text-text-tertiary"
          >
            {t(($) => $['accessControlDialog.accessLabel'], { ns: 'app' })}
          </p>
        </div>
        <AccessControlItem type={AppAccessMode.ORGANIZATION}>
          <div className="flex items-center p-3">
            <div className="flex grow items-center gap-x-2">
              <span className="i-ri-building-line size-4 text-text-primary" aria-hidden="true" />
              <p className="system-sm-medium text-text-primary">
                {t(($) => $['accessControlDialog.accessItems.organization'], { ns: 'app' })}
              </p>
            </div>
          </div>
        </AccessControlItem>
        <AccessControlItem type={AppAccessMode.SPECIFIC_GROUPS_MEMBERS}>
          <SpecificMembersOption
            appId={appId}
            selected={specificSelected}
            members={selectedMembers}
            onChange={setMembers}
          />
        </AccessControlItem>
        <AccessControlItem type={AppAccessMode.EXTERNAL_MEMBERS}>
          <div className="flex items-center gap-x-2 p-3">
            <span className="i-ri-login-circle-line size-4 text-text-primary" aria-hidden="true" />
            <p className="system-sm-medium text-text-primary">
              {t(($) => $['accessControlDialog.accessItems.external'], { ns: 'app' })}
            </p>
          </div>
        </AccessControlItem>
        <AccessControlItem type={AppAccessMode.PUBLIC}>
          <div className="flex items-center gap-x-2 p-3">
            <span className="i-ri-global-line size-4 text-text-primary" aria-hidden="true" />
            <p className="system-sm-medium text-text-primary">
              {t(($) => $['accessControlDialog.accessItems.anyone'], { ns: 'app' })}
            </p>
          </div>
        </AccessControlItem>
      </RadioGroup>
      <div className="mx-6 flex items-center justify-between border-t-[0.5px] border-divider-subtle px-0 py-3">
        <p className="system-sm-medium text-text-primary">
          {t(($) => $['agentDetail.access.webApp.ssoEnabled'], { ns: 'agentV2' })}
        </p>
        <Switch
          aria-label={t(($) => $['agentDetail.access.webApp.ssoEnabled'], { ns: 'agentV2' })}
          checked={ssoEnabled}
          onCheckedChange={setSsoEnabled}
          disabled={saving}
        />
      </div>
      <div className="flex items-center justify-end gap-x-2 p-6 pt-5">
        <Button disabled={saving} onClick={onClose}>
          {t(($) => $['operation.cancel'], { ns: 'common' })}
        </Button>
        <Button
          disabled={confirmDisabled}
          loading={saving}
          variant="primary"
          onClick={handleConfirm}
        >
          {t(($) => $['operation.confirm'], { ns: 'common' })}
        </Button>
      </div>
    </div>
  )
}

function AccessControlItem({
  type,
  children,
  disabled,
}: PropsWithChildren<{
  type: AccessMode
  disabled?: boolean
}>) {
  return (
    <RadioItem<AccessMode>
      value={type}
      disabled={disabled}
      render={<div />}
      className={cn(
        'cursor-pointer rounded-[10px] border-[0.5px] border-components-option-card-option-border bg-components-option-card-option-bg shadow-xs transition-colors',
        'hover:border-components-option-card-option-border-hover hover:bg-components-option-card-option-bg-hover',
        'focus-visible:ring-2 focus-visible:ring-state-accent-solid focus-visible:outline-hidden',
        'data-checked:border-components-option-card-option-selected-border data-checked:bg-components-option-card-option-selected-bg data-checked:inset-ring-[0.5px] data-checked:inset-ring-components-option-card-option-selected-border',
        'data-disabled:cursor-not-allowed data-disabled:opacity-60 data-disabled:hover:border-components-option-card-option-border data-disabled:hover:bg-components-option-card-option-bg',
      )}
    >
      {children}
    </RadioItem>
  )
}

function SpecificMembersOption({
  appId,
  selected,
  members,
  onChange,
}: {
  appId: string
  selected: boolean
  members: WebAppAccessMember[]
  onChange: (members: WebAppAccessMember[]) => void
}) {
  const { t } = useTranslation()

  if (!selected) {
    return (
      <div className="flex items-center p-3">
        <div className="flex grow items-center gap-x-2">
          <span className="i-ri-lock-line size-4 text-text-primary" aria-hidden="true" />
          <p className="system-sm-medium text-text-primary">
            {t(($) => $['accessControlDialog.accessItems.specific'], { ns: 'app' })}
          </p>
        </div>
      </div>
    )
  }

  return (
    <div>
      <div className="flex items-center gap-x-1 p-3">
        <div className="flex grow items-center gap-x-1">
          <span className="i-ri-lock-line size-4 text-text-primary" aria-hidden="true" />
          <p className="system-sm-medium text-text-primary">
            {t(($) => $['accessControlDialog.accessItems.specific'], { ns: 'app' })}
          </p>
        </div>
        <MemberAddButton appId={appId} selectedMembers={members} onChange={onChange} />
      </div>
      <div className="px-1 pb-1">
        <div className="flex max-h-[300px] flex-col gap-y-2 overflow-y-auto rounded-lg bg-background-section p-2">
          {members.length <= 0 ? (
            <div className="px-2 pt-5 pb-1.5">
              <p className="text-center system-xs-regular text-text-tertiary">
                {t(($) => $['accessControlDialog.noGroupsOrMembers'], { ns: 'app' })}
              </p>
            </div>
          ) : (
            <>
              <p className="system-2xs-medium-uppercase text-text-tertiary">
                {t(($) => $['accessControlDialog.members'], {
                  ns: 'app',
                  count: members.length,
                })}
              </p>
              <div className="flex flex-row flex-wrap gap-1">
                {members.map((member) => (
                  <div
                    key={member.id}
                    className="group flex flex-row items-center gap-x-1 rounded-full border-[0.5px] border-components-panel-border-subtle bg-components-badge-white-to-dark p-1 pr-1.5 shadow-xs"
                  >
                    <div className="size-5 overflow-hidden rounded-full bg-components-icon-bg-blue-solid">
                      <div className="flex size-full items-center justify-center bg-[image:var(--color-access-app-icon-mask-bg)]">
                        <Avatar size="xxs" avatar={member.avatar ?? null} name={member.name} />
                      </div>
                    </div>
                    <p className="system-xs-regular text-text-primary">{member.name}</p>
                    <button
                      type="button"
                      aria-label={t(($) => $['operation.remove'], { ns: 'common' })}
                      className="flex size-4 items-center justify-center rounded-full text-text-quaternary hover:bg-state-base-hover hover:text-text-secondary focus-visible:ring-1 focus-visible:ring-components-input-border-active focus-visible:outline-hidden"
                      onClick={() =>
                        onChange(members.filter((selected) => selected.id !== member.id))
                      }
                    >
                      <span className="i-ri-close-line size-3" aria-hidden="true" />
                    </button>
                  </div>
                ))}
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  )
}

function MemberAddButton({
  appId,
  selectedMembers,
  onChange,
}: {
  appId: string
  selectedMembers: WebAppAccessMember[]
  onChange: (members: WebAppAccessMember[]) => void
}) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const [keyword, setKeyword] = useState('')
  const debouncedKeyword = useDebounce(keyword, { wait: 300 })
  const { isLoading, data } = useQuery(
    consoleQuery.apps.byAppId.webappAccessControl.candidates.get.queryOptions({
      input: {
        params: { app_id: appId },
        query: debouncedKeyword ? { keyword: debouncedKeyword } : {},
      },
      enabled: open,
      staleTime: 0,
      gcTime: 0,
    }),
  )
  const candidates = data?.members ?? []
  const handleOpenChange = (nextOpen: boolean) => {
    setOpen(nextOpen)
    if (!nextOpen) setKeyword('')
  }

  return (
    <Combobox<WebAppAccessMember, true>
      multiple
      open={open}
      value={selectedMembers}
      inputValue={keyword}
      items={candidates}
      itemToStringLabel={(member) => member.name}
      itemToStringValue={(member) => member.id}
      isItemEqualToValue={(a, b) => a.id === b.id}
      filter={null}
      onOpenChange={handleOpenChange}
      onInputValueChange={(inputValue, details) => {
        if (details.reason !== 'item-press') setKeyword(inputValue)
      }}
      onValueChange={onChange}
    >
      <ComboboxTrigger
        aria-label={t(($) => $['operation.add'], { ns: 'common' })}
        icon={false}
        size="small"
        onClick={() => {
          if (open) handleOpenChange(false)
        }}
        className="h-6 w-auto min-w-[52px] shrink-0 rounded-md border-0 bg-transparent px-2 py-0 text-xs font-medium text-components-button-secondary-accent-text hover:bg-state-accent-hover focus-visible:bg-state-accent-hover data-popup-open:bg-state-accent-hover"
      >
        <span className="inline-flex min-w-0 items-center justify-center gap-x-0.5 whitespace-nowrap">
          <span className="i-ri-add-circle-fill size-4 shrink-0" aria-hidden="true" />
          <span className="shrink-0">{t(($) => $['operation.add'], { ns: 'common' })}</span>
        </span>
      </ComboboxTrigger>
      <ComboboxContent
        placement="bottom-end"
        popupClassName="relative flex max-h-[320px] w-[400px] flex-col overflow-hidden rounded-xl border-[0.5px] border-components-panel-border bg-components-panel-bg-blur p-0 shadow-lg backdrop-blur-[5px]"
      >
        <div className="min-h-0 overflow-y-auto">
          <div className="sticky top-0 z-10 bg-components-panel-bg-blur p-2 pb-0.5 backdrop-blur-[5px]">
            <ComboboxInputGroup className="h-8 min-h-8 px-2">
              <span
                className="mr-0.5 i-ri-search-line size-4 shrink-0 text-text-tertiary"
                aria-hidden="true"
              />
              <ComboboxInput
                aria-label={t(
                  ($) => $['accessControlDialog.operateGroupAndMember.searchPlaceholder'],
                  { ns: 'app' },
                )}
                placeholder={t(
                  ($) => $['accessControlDialog.operateGroupAndMember.searchPlaceholder'],
                  { ns: 'app' },
                )}
                className="block h-4.5 grow px-1 py-0 text-[13px] text-text-primary"
              />
            </ComboboxInputGroup>
          </div>
          {isLoading ? (
            <ComboboxStatus className="p-1">
              <div className="flex flex-col gap-1 p-1">
                {[0, 1].map((index) => (
                  <div key={index} className="h-8 animate-pulse rounded-lg bg-background-body" />
                ))}
              </div>
            </ComboboxStatus>
          ) : candidates.length > 0 ? (
            <ComboboxList className="max-h-none p-1">
              {(member: WebAppAccessMember) => (
                <ComboboxItem
                  key={member.id}
                  value={member}
                  className="mx-0 flex min-h-8 grow grid-cols-none items-center gap-2 rounded-lg p-1 pr-3 pl-2"
                >
                  <span
                    aria-hidden="true"
                    className={cn(
                      'flex size-4 shrink-0 items-center justify-center rounded-sm shadow-xs shadow-shadow-shadow-3',
                      selectedMembers.some((selected) => selected.id === member.id)
                        ? 'bg-components-checkbox-bg text-components-checkbox-icon'
                        : 'border border-components-checkbox-border bg-components-checkbox-bg-unchecked',
                    )}
                  >
                    {selectedMembers.some((selected) => selected.id === member.id) && (
                      <span className="i-ri-check-line size-3" />
                    )}
                  </span>
                  <div className="mr-1 size-5 overflow-hidden rounded-full bg-components-icon-bg-blue-solid">
                    <div className="flex size-full items-center justify-center bg-[image:var(--color-access-app-icon-mask-bg)]">
                      <Avatar size="xxs" avatar={member.avatar ?? null} name={member.name} />
                    </div>
                  </div>
                  <ComboboxItemText className="flex grow items-center px-0">
                    <span className="mr-1 system-sm-medium text-text-secondary">{member.name}</span>
                  </ComboboxItemText>
                  <span className="system-xs-regular text-text-quaternary">{member.email}</span>
                </ComboboxItem>
              )}
            </ComboboxList>
          ) : (
            <ComboboxEmpty className="flex h-7 items-center justify-center px-2 py-0.5">
              {t(($) => $['accessControlDialog.operateGroupAndMember.noResult'], { ns: 'app' })}
            </ComboboxEmpty>
          )}
        </div>
      </ComboboxContent>
    </Combobox>
  )
}
