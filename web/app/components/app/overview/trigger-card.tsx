'use client'
import type { TriggerWithProvider } from '@/app/components/workflow-shared/block-selector/types'
import type { AppTrigger } from '@/service/use-tools'
import type { I18nKeysByPrefix } from '@/types/i18n'
import {
  AlertDialog,
  AlertDialogActions,
  AlertDialogCancelButton,
  AlertDialogConfirmButton,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogTitle,
} from '@langgenius/dify-ui/alert-dialog'
import { Button } from '@langgenius/dify-ui/button'
import { Dialog, DialogContent } from '@langgenius/dify-ui/dialog'
import { Input } from '@langgenius/dify-ui/input'
import { StatusDot } from '@langgenius/dify-ui/status-dot'
import { Switch } from '@langgenius/dify-ui/switch'
import { RiDeleteBinLine } from '@remixicon/react'
import { useAtomValue } from 'jotai'
import * as React from 'react'
import { useTranslation } from 'react-i18next'
import CopyFeedback from '@/app/components/base/copy-feedback'
import BlockIcon from '@/app/components/workflow-shared/block-icon'
import { useTriggerStatusStore } from '@/app/components/workflow-shared/store/trigger-status'
import { BlockEnum } from '@/app/components/workflow-shared/types'
import { userProfileIdAtom } from '@/context/account-state'
import { useDocLink } from '@/context/i18n'
import { workspacePermissionKeysAtom } from '@/context/permission-state'
import Link from '@/next/link'
import {
  useAppTriggers,
  useCreateSchedule,
  useCreateWebhook,
  useDeleteSchedule,
  useDeleteWebhook,
  useInvalidateAppTriggers,
  useUpdateSchedule,
  useUpdateTriggerStatus,
} from '@/service/use-tools'
import { useAllTriggerPlugins } from '@/service/use-triggers'
import { canFindTool } from '@/utils'
import { getAppACLCapabilities } from '@/utils/permission'

type TriggerCardAppInfo = {
  id: string
  mode?: string
  permission_keys?: readonly string[] | null
  maintainer?: string | null
}

type ITriggerCardProps = {
  appInfo: TriggerCardAppInfo
  appId?: string
  onToggleResult?: (err: Error | null, message?: I18nKeysByPrefix<'common', 'actionMsg.'>) => void
}

const getTriggerIcon = (trigger: AppTrigger, triggerPlugins: TriggerWithProvider[]) => {
  const { trigger_type, status, provider_name } = trigger

  // Get BlockEnum type from trigger_type
  let blockType: BlockEnum
  switch (trigger_type) {
    case 'trigger-webhook':
      blockType = BlockEnum.TriggerWebhook
      break
    case 'trigger-schedule':
      blockType = BlockEnum.TriggerSchedule
      break
    case 'trigger-plugin':
      blockType = BlockEnum.TriggerPlugin
      break
    default:
      blockType = BlockEnum.TriggerWebhook
  }

  let triggerIcon: string | undefined
  if (trigger_type === 'trigger-plugin' && provider_name) {
    const targetTriggers = triggerPlugins || []
    const foundTrigger = targetTriggers.find(
      (triggerWithProvider) =>
        canFindTool(triggerWithProvider.id, provider_name) ||
        triggerWithProvider.id.includes(provider_name) ||
        triggerWithProvider.name === provider_name,
    )
    triggerIcon = typeof foundTrigger?.icon === 'string' ? foundTrigger.icon : undefined
  }

  return (
    <div className="relative">
      <BlockIcon type={blockType} size="md" toolIcon={triggerIcon} />
      <StatusDot
        className="absolute -top-0.5 -left-0.5"
        size="small"
        status={status === 'enabled' ? 'success' : 'disabled'}
      />
    </div>
  )
}

type ScheduleFormProps = {
  open: boolean
  onClose: () => void
  onSubmit: (cronExpression: string, timezone: string) => Promise<void>
  initialCron?: string
  initialTimezone?: string
  isPending: boolean
}

function ScheduleFormDialog({
  open,
  onClose,
  onSubmit,
  initialCron = '',
  initialTimezone = 'UTC',
  isPending,
}: ScheduleFormProps) {
  const { t } = useTranslation()
  const [cronExpression, setCronExpression] = React.useState(initialCron)
  const [timezone, setTimezone] = React.useState(initialTimezone)

  const handleSubmit = async () => {
    await onSubmit(cronExpression, timezone)
  }

  const canSubmit = cronExpression.trim().length > 0 && !isPending

  return (
    <Dialog open={open} onOpenChange={onClose}>
      <DialogContent className="sm:max-w-md">
        <div className="flex flex-col gap-4">
          <div className="system-md-semibold text-text-primary">
            {t(($) => $['overview.triggerInfo.cronExpression'], { ns: 'appOverview' })}
          </div>
          <div className="flex flex-col gap-2">
            <Input
              value={cronExpression}
              onChange={(e) => setCronExpression(e.target.value)}
              placeholder={t(($) => $['overview.triggerInfo.cronPlaceholder'], {
                ns: 'appOverview',
              })!}
            />
            <div className="system-xs-regular text-text-tertiary">
              {t(($) => $['overview.triggerInfo.timezone'], { ns: 'appOverview' })}
            </div>
            <Input
              value={timezone}
              onChange={(e) => setTimezone(e.target.value)}
              placeholder="UTC"
            />
          </div>
          <div className="flex justify-end gap-2">
            <Button variant="ghost" onClick={onClose}>
              {t(($) => $['operation.cancel'], { ns: 'common' })}
            </Button>
            <Button disabled={!canSubmit} onClick={handleSubmit}>
              {t(($) => $['operation.save'], { ns: 'common' })}
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  )
}

function TriggerCard({ appInfo, appId: injectedAppId, onToggleResult }: ITriggerCardProps) {
  const { t } = useTranslation()
  const docLink = useDocLink()
  const appId = injectedAppId ?? appInfo.id
  const currentUserId = useAtomValue(userProfileIdAtom)
  const workspacePermissionKeys = useAtomValue(workspacePermissionKeysAtom)
  const canEditApp = React.useMemo(
    () =>
      getAppACLCapabilities(appInfo.permission_keys, {
        currentUserId,
        resourceMaintainer: appInfo.maintainer,
        workspacePermissionKeys,
      }).canEdit,
    [appInfo.maintainer, appInfo.permission_keys, currentUserId, workspacePermissionKeys],
  )
  const { data: triggersResponse, isLoading } = useAppTriggers(appId)
  const { mutateAsync: updateTriggerStatus } = useUpdateTriggerStatus()
  const { mutateAsync: createSchedule, isPending: creatingSchedule } = useCreateSchedule()
  const { mutateAsync: createWebhook, isPending: creatingWebhook } = useCreateWebhook()
  const { mutateAsync: updateSchedule } = useUpdateSchedule()
  const { mutateAsync: deleteSchedule } = useDeleteSchedule()
  const { mutateAsync: deleteWebhook } = useDeleteWebhook()
  const invalidateAppTriggers = useInvalidateAppTriggers()
  // The plugin-provider list is only needed to draw a `trigger-plugin` icon; a webhook/schedule
  // trigger has no provider, and that endpoint is currently a dead stub, so only query once we
  // actually see a plugin-type trigger in the list (which never happens for these two kinds).
  const hasPluginTrigger =
    triggersResponse?.data?.some((t) => t.trigger_type === 'trigger-plugin') ?? false
  const { data: triggerPlugins } = useAllTriggerPlugins(hasPluginTrigger)

  // Zustand store for trigger status sync
  const { setTriggerStatus, setTriggerStatuses } = useTriggerStatusStore()

  const triggers = React.useMemo(() => triggersResponse?.data || [], [triggersResponse?.data])
  const triggerCount = triggers.length

  const [scheduleDialogOpen, setScheduleDialogOpen] = React.useState(false)
  const [editingSchedule, setEditingSchedule] = React.useState<AppTrigger | null>(null)
  const [editingCron, setEditingCron] = React.useState('')
  const [editingTimezone, setEditingTimezone] = React.useState('UTC')
  const [webhookDeleteTarget, setWebhookDeleteTarget] = React.useState<AppTrigger | null>(null)

  // Sync trigger statuses to Zustand store when data loads initially or after API calls
  React.useEffect(() => {
    if (triggers.length > 0) {
      const statusMap = triggers.reduce(
        (acc, trigger) => {
          // Map API status to EntryNodeStatus: only 'enabled' shows green, others show gray
          acc[trigger.id] = trigger.status === 'enabled' ? 'enabled' : 'disabled'
          return acc
        },
        {} as Record<string, 'enabled' | 'disabled'>,
      )

      // Only update if there are actual changes to prevent overriding optimistic updates
      setTriggerStatuses(statusMap)
    }
  }, [triggers, setTriggerStatuses])

  const onToggleTrigger = async (trigger: AppTrigger, enabled: boolean) => {
    if (!canEditApp) return

    try {
      // Immediately update Zustand store for real-time UI sync
      const newStatus = enabled ? 'enabled' : 'disabled'
      setTriggerStatus(trigger.id, newStatus)

      await updateTriggerStatus({
        appId,
        triggerId: trigger.id,
        enableTrigger: enabled,
      })
      invalidateAppTriggers(appId)

      // Success toast notification
      onToggleResult?.(null)
    } catch (error) {
      // Rollback Zustand store state on error
      const rollbackStatus = enabled ? 'disabled' : 'enabled'
      setTriggerStatus(trigger.id, rollbackStatus)

      // Error toast notification
      onToggleResult?.(error as Error)
    }
  }

  const onCreateWebhook = async () => {
    if (!canEditApp) return
    try {
      await createWebhook({ appId })
      invalidateAppTriggers(appId)
      onToggleResult?.(null)
    } catch (error) {
      onToggleResult?.(error as Error)
    }
  }

  const onOpenCreateSchedule = () => {
    setEditingSchedule(null)
    setEditingCron('')
    setEditingTimezone('UTC')
    setScheduleDialogOpen(true)
  }

  const onOpenEditSchedule = (trigger: AppTrigger) => {
    setEditingSchedule(trigger)
    setEditingCron(trigger.cron_expression || '')
    setEditingTimezone(trigger.timezone || 'UTC')
    setScheduleDialogOpen(true)
  }

  const onSubmitSchedule = async (cronExpression: string, timezone: string) => {
    if (!canEditApp) return
    try {
      if (editingSchedule) {
        await updateSchedule({
          appId,
          scheduleId: editingSchedule.source_id ?? editingSchedule.id,
          cronExpression,
          timezone,
        })
      } else {
        await createSchedule({ appId, cronExpression, timezone })
      }
      invalidateAppTriggers(appId)
      setScheduleDialogOpen(false)
      onToggleResult?.(null)
    } catch (error) {
      onToggleResult?.(error as Error)
    }
  }

  const onDeleteSchedule = async (trigger: AppTrigger) => {
    if (!canEditApp) return
    try {
      await deleteSchedule({ appId, scheduleId: trigger.source_id ?? trigger.id })
      invalidateAppTriggers(appId)
      onToggleResult?.(null)
    } catch (error) {
      onToggleResult?.(error as Error)
    }
  }

  const onDeleteWebhook = (trigger: AppTrigger) => {
    if (!canEditApp) return
    setWebhookDeleteTarget(trigger)
  }

  const onConfirmDeleteWebhook = async () => {
    if (!webhookDeleteTarget) return
    const trigger = webhookDeleteTarget
    try {
      await deleteWebhook({ appId, webhookId: trigger.source_id ?? trigger.id })
      invalidateAppTriggers(appId)
      onToggleResult?.(null)
    } catch (error) {
      onToggleResult?.(error as Error)
    } finally {
      setWebhookDeleteTarget(null)
    }
  }

  if (isLoading) {
    return (
      <div className="w-full max-w-full rounded-xl border-t border-l-[0.5px] border-effects-highlight">
        <div className="rounded-xl bg-background-default">
          <div className="flex w-full flex-col items-start justify-center gap-3 self-stretch border-b-[0.5px] border-divider-subtle p-3">
            <div className="h-6 w-full animate-pulse rounded-sm bg-components-input-bg-normal"></div>
          </div>
        </div>
      </div>
    )
  }

  return (
    <div className="w-full max-w-full rounded-xl border-t border-l-[0.5px] border-effects-highlight">
      <div className="rounded-xl bg-background-default">
        <div className="flex w-full flex-col items-start justify-center gap-3 self-stretch border-b-[0.5px] border-divider-subtle p-3">
          <div className="flex w-full items-center gap-3 self-stretch">
            <div className="flex grow items-center">
              <div className="mr-2 shrink-0 rounded-lg border-[0.5px] border-divider-subtle bg-util-colors-purple-purple-500 p-1 shadow-md">
                <div className="i-custom-vender-workflow-trigger-all size-4 text-text-primary-on-surface" />
              </div>
              <div className="group w-full">
                <div className="min-w-0 overflow-hidden system-md-semibold break-normal text-ellipsis text-text-secondary group-hover:text-text-primary">
                  {triggerCount > 0
                    ? t(($) => $['overview.triggerInfo.triggersAdded'], {
                        ns: 'appOverview',
                        count: triggerCount,
                      })
                    : t(($) => $['overview.triggerInfo.noTriggerAdded'], { ns: 'appOverview' })}
                </div>
              </div>
            </div>
          </div>
        </div>

        {triggerCount > 0 && (
          <div className="flex flex-col gap-2 p-3">
            {triggers.map((trigger) => (
              <div key={trigger.id} className="flex w-full items-center gap-3">
                <div className="flex min-w-0 flex-1 items-center gap-2">
                  <div className="shrink-0">{getTriggerIcon(trigger, triggerPlugins || [])}</div>
                  <div className="min-w-0 flex-1 truncate system-sm-medium text-text-secondary">
                    {trigger.title}
                  </div>
                </div>
                {trigger.trigger_type === 'trigger-webhook' && trigger.webhook_url && (
                  <div className="flex shrink-0 items-center gap-1">
                    <span className="max-w-[160px] truncate system-xs-regular text-text-tertiary">
                      {trigger.webhook_url}
                    </span>
                    <CopyFeedback content={trigger.webhook_url} />
                    {canEditApp && (
                      <Button
                        variant="ghost"
                        size="small"
                        className="gap-1 text-text-tertiary"
                        onClick={() => onDeleteWebhook(trigger)}
                      >
                        <RiDeleteBinLine className="size-3.5" />
                        {t(($) => $['overview.triggerInfo.deleteWebhook'], { ns: 'appOverview' })}
                      </Button>
                    )}
                  </div>
                )}
                {trigger.trigger_type === 'trigger-schedule' && (
                  <div className="flex shrink-0 items-center gap-1">
                    {canEditApp && (
                      <>
                        <Button
                          variant="ghost"
                          size="small"
                          onClick={() => onOpenEditSchedule(trigger)}
                        >
                          {t(($) => $['overview.triggerInfo.editSchedule'], { ns: 'appOverview' })}
                        </Button>
                        <Button
                          variant="ghost"
                          size="small"
                          onClick={() => onDeleteSchedule(trigger)}
                        >
                          {t(($) => $['overview.triggerInfo.deleteSchedule'], {
                            ns: 'appOverview',
                          })}
                        </Button>
                      </>
                    )}
                  </div>
                )}
                <div className="flex shrink-0 items-center">
                  <div
                    className={`${trigger.status === 'enabled' ? 'text-text-success' : 'text-text-warning'} system-xs-semibold-uppercase whitespace-nowrap`}
                  >
                    {trigger.status === 'enabled'
                      ? t(($) => $['overview.status.running'], { ns: 'appOverview' })
                      : t(($) => $['overview.status.disable'], { ns: 'appOverview' })}
                  </div>
                </div>
                <div className="shrink-0">
                  <Switch
                    checked={trigger.status === 'enabled'}
                    onCheckedChange={(enabled) => onToggleTrigger(trigger, enabled)}
                    disabled={!canEditApp}
                  />
                </div>
              </div>
            ))}
          </div>
        )}

        {triggerCount > 0 && canEditApp && (
          <div className="flex flex-col gap-2 p-3">
            <Button variant="ghost" size="small" onClick={onOpenCreateSchedule}>
              {t(($) => $['overview.triggerInfo.createSchedule'], { ns: 'appOverview' })}
            </Button>
            <Button
              variant="ghost"
              size="small"
              onClick={onCreateWebhook}
              disabled={creatingWebhook}
            >
              {t(($) => $['overview.triggerInfo.generateWebhook'], { ns: 'appOverview' })}
            </Button>
          </div>
        )}

        {triggerCount === 0 && (
          <div className="p-3">
            <div className="system-xs-regular leading-4 text-text-tertiary">
              {t(($) => $['overview.triggerInfo.triggerStatusDescription'], { ns: 'appOverview' })}{' '}
              <Link
                href={docLink('/use-dify/nodes/trigger/overview')}
                target="_blank"
                rel="noopener noreferrer"
                className="text-text-accent hover:underline"
              >
                {t(($) => $['overview.triggerInfo.learnAboutTriggers'], { ns: 'appOverview' })}
              </Link>
            </div>
            {canEditApp && (
              <div className="mt-3 flex flex-col gap-2">
                <Button variant="ghost" size="small" onClick={onOpenCreateSchedule}>
                  {t(($) => $['overview.triggerInfo.createSchedule'], { ns: 'appOverview' })}
                </Button>
                <Button
                  variant="ghost"
                  size="small"
                  onClick={onCreateWebhook}
                  disabled={creatingWebhook}
                >
                  {t(($) => $['overview.triggerInfo.generateWebhook'], { ns: 'appOverview' })}
                </Button>
              </div>
            )}
          </div>
        )}

        <ScheduleFormDialog
          key={`${scheduleDialogOpen}-${editingSchedule?.id ?? 'new'}`}
          open={scheduleDialogOpen}
          onClose={() => setScheduleDialogOpen(false)}
          onSubmit={onSubmitSchedule}
          initialCron={editingCron}
          initialTimezone={editingTimezone}
          isPending={creatingSchedule}
        />

        <AlertDialog
          open={!!webhookDeleteTarget}
          onOpenChange={(open) => !open && setWebhookDeleteTarget(null)}
        >
          <AlertDialogContent>
            <div className="flex flex-col gap-2 px-6 pt-6 pb-4">
              <AlertDialogTitle className="w-full truncate title-2xl-semi-bold text-text-primary">
                {t(($) => $['overview.triggerInfo.deleteWebhook'], { ns: 'appOverview' })}
              </AlertDialogTitle>
              <AlertDialogDescription className="w-full system-md-regular wrap-break-word whitespace-pre-wrap text-text-tertiary">
                {t(($) => $['overview.triggerInfo.deleteWebhookConfirm'], { ns: 'appOverview' })}
              </AlertDialogDescription>
            </div>
            <AlertDialogActions>
              <AlertDialogCancelButton>
                {t(($) => $['operation.cancel'], { ns: 'common' })}
              </AlertDialogCancelButton>
              <AlertDialogConfirmButton onClick={onConfirmDeleteWebhook}>
                {t(($) => $['operation.confirm'], { ns: 'common' })}
              </AlertDialogConfirmButton>
            </AlertDialogActions>
          </AlertDialogContent>
        </AlertDialog>
      </div>
    </div>
  )
}

export default TriggerCard
