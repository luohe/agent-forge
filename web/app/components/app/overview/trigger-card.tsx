'use client'
import type {
  ScheduleFrequency,
  ScheduleMode,
  ScheduleTriggerPayload,
} from './schedule-trigger/types'
import type { ConversationStrategyValue } from './trigger-conversation-strategy'
import type { TriggerEditTab } from './trigger-login-binding/trigger-edit-tabs'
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
import { cn } from '@langgenius/dify-ui/cn'
import { Dialog, DialogContent } from '@langgenius/dify-ui/dialog'
import { Input } from '@langgenius/dify-ui/input'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectItemIndicator,
  SelectItemText,
  SelectTrigger,
  SelectValue,
} from '@langgenius/dify-ui/select'
import { StatusDot } from '@langgenius/dify-ui/status-dot'
import { Switch } from '@langgenius/dify-ui/switch'
import { Textarea } from '@langgenius/dify-ui/textarea'
import { RiDeleteBinLine } from '@remixicon/react'
import { useClipboard } from 'foxact/use-clipboard'
import { useAtomValue } from 'jotai'
import * as React from 'react'
import { useTranslation } from 'react-i18next'
import CopyFeedback from '@/app/components/base/copy-feedback'
import TimePicker from '@/app/components/base/date-and-time-picker/time-picker'
import BlockIcon from '@/app/components/workflow-shared/block-icon'
import { useTriggerStatusStore } from '@/app/components/workflow-shared/store/trigger-status'
import { BlockEnum } from '@/app/components/workflow-shared/types'
import { userProfileIdAtom } from '@/context/account-state'
import { useDocLink, useGetLanguage } from '@/context/i18n'
import { workspacePermissionKeysAtom } from '@/context/permission-state'
import Link from '@/next/link'
import {
  useAppTriggers,
  useCreatePluginTrigger,
  useCreateSchedule,
  useCreateWebhook,
  useDeletePluginTrigger,
  useDeleteSchedule,
  useDeleteWebhook,
  useInvalidateAppTriggers,
  useUpdatePluginTrigger,
  useUpdateSchedule,
  useUpdateTriggerStatus,
  useUpdateWebhook,
} from '@/service/use-tools'
import { useAllTriggerPlugins, useTriggerSubscriptions } from '@/service/use-triggers'
import { canFindTool } from '@/utils'
import { getAppACLCapabilities } from '@/utils/permission'
import { getBrowserTimezone } from '@/utils/timezone'
import FrequencySelector from './schedule-trigger/components/frequency-selector'
import ModeToggle from './schedule-trigger/components/mode-toggle'
import MonthlyDaysSelector from './schedule-trigger/components/monthly-days-selector'
import NextExecutionTimes from './schedule-trigger/components/next-execution-times'
import OnMinuteSelector from './schedule-trigger/components/on-minute-selector'
import TimezoneSelector from './schedule-trigger/components/timezone-selector'
import WeekdaySelector from './schedule-trigger/components/weekday-selector'
import {
  ConversationStrategyEditor,
  conversationStrategyFromTrigger,
  conversationStrategyToPatch,
} from './trigger-conversation-strategy'
import { LoginBindingPanel } from './trigger-login-binding'
import { TriggerEditTabBar } from './trigger-login-binding/trigger-edit-tabs'

type TriggerCardAppInfo = {
  id: string
  mode?: string
  permission_keys?: readonly string[] | null
  maintainer?: string | null
}

type ITriggerCardProps = {
  appInfo: TriggerCardAppInfo
  appId?: string
  variant?: 'surface'
  /** 仅 surface variant 生效:追加到底部操作区(create 按钮之后),供 agent-v2
      access 页注入 scope 一键授权等入口。overview 调用方不传,行为不变。 */
  footerActions?: React.ReactNode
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

type ScheduleSubmitValue = {
  title: string
  mode: ScheduleMode
  cronExpression?: string
  timezone: string
  frequency?: ScheduleFrequency
  visualConfig?: ScheduleTriggerPayload['visual_config']
  prompt: string
  conversationStrategy: ConversationStrategyValue
}

type ScheduleFormProps = {
  open: boolean
  onClose: () => void
  onSubmit: (value: ScheduleSubmitValue) => Promise<void>
  initialTitle?: string
  initialMode?: ScheduleMode
  initialFrequency?: ScheduleFrequency
  initialVisualConfig?: ScheduleTriggerPayload['visual_config']
  initialCron?: string
  initialTimezone?: string
  initialPrompt?: string
  initialStrategy?: ConversationStrategyValue
  isPending: boolean
  /** Present only when editing an existing trigger; enables the "Login state" tab. */
  appId: string
  triggerId?: string | null
}

const DEFAULT_VISUAL_CONFIG = {
  time: '12:00 AM',
  weekdays: ['sun'],
  on_minute: 0,
  monthly_days: [1],
} as const satisfies ScheduleTriggerPayload['visual_config']

function ScheduleFormDialog({
  open,
  onClose,
  onSubmit,
  initialTitle = '',
  initialMode = 'visual',
  initialFrequency = 'daily',
  initialVisualConfig,
  initialCron = '',
  initialTimezone = 'UTC',
  initialPrompt = '',
  initialStrategy,
  isPending,
  appId,
  triggerId,
}: ScheduleFormProps) {
  const { t } = useTranslation()
  const [title, setTitle] = React.useState(initialTitle)
  const [mode, setMode] = React.useState<ScheduleMode>(initialMode)
  const [cronExpression, setCronExpression] = React.useState(initialCron)
  const [timezone, setTimezone] = React.useState(initialTimezone)
  const [frequency, setFrequency] = React.useState<ScheduleFrequency>(initialFrequency)
  const [prompt, setPrompt] = React.useState(initialPrompt)
  const [promptError, setPromptError] = React.useState(false)
  const [strategy, setStrategy] = React.useState<ConversationStrategyValue>(
    initialStrategy ?? conversationStrategyFromTrigger({}),
  )
  const [visualConfig, setVisualConfig] = React.useState<
    NonNullable<ScheduleTriggerPayload['visual_config']>
  >({
    ...DEFAULT_VISUAL_CONFIG,
    ...initialVisualConfig,
  })

  const handleModeChange = (next: ScheduleMode) => setMode(next)

  const handleFrequencyChange = (next: ScheduleFrequency) => {
    setFrequency(next)
    if (next === 'hourly') setVisualConfig((prev) => ({ ...prev, on_minute: prev.on_minute ?? 0 }))
  }

  const buildVisualConfig = (): NonNullable<ScheduleTriggerPayload['visual_config']> => {
    switch (frequency) {
      case 'hourly':
        return { on_minute: visualConfig.on_minute ?? 0 }
      case 'daily':
        return { time: visualConfig.time }
      case 'weekly':
        return { time: visualConfig.time, weekdays: visualConfig.weekdays ?? ['sun'] }
      case 'monthly':
        return { time: visualConfig.time, monthly_days: visualConfig.monthly_days ?? [1] }
    }
  }

  const handleSubmit = async () => {
    const timezone_ = timezone.trim() || 'UTC'
    const title_ = title.trim() || ''
    const prompt_ = prompt.trim()
    if (!prompt_) {
      setPromptError(true)
      return
    }
    setPromptError(false)
    if (mode === 'cron') {
      await onSubmit({
        title: title_,
        mode,
        cronExpression: cronExpression.trim(),
        timezone: timezone_,
        prompt: prompt_,
        conversationStrategy: strategy,
      })
    } else {
      await onSubmit({
        title: title_,
        mode,
        timezone: timezone_,
        frequency,
        visualConfig: buildVisualConfig(),
        prompt: prompt_,
        conversationStrategy: strategy,
      })
    }
  }

  // For live preview + submit gating, expose the data currently being authored.
  const previewPayload: ScheduleTriggerPayload = React.useMemo(() => {
    const timezone_ = timezone.trim() || 'UTC'
    if (mode === 'cron')
      return { mode, cron_expression: cronExpression.trim(), timezone: timezone_ }
    return { mode, frequency, timezone: timezone_, visual_config: buildVisualConfig() }
  }, [mode, cronExpression, timezone, frequency, visualConfig])

  const canSubmit = !isPending && prompt.trim().length > 0
  const [activeTab, setActiveTab] = React.useState<TriggerEditTab>('configuration')

  return (
    <Dialog open={open} onOpenChange={onClose}>
      <DialogContent className="sm:max-w-md">
        <div className="flex flex-col gap-4">
          <TriggerEditTabBar
            appId={appId}
            triggerId={triggerId}
            value={activeTab}
            onChange={setActiveTab}
          />

          <div className="flex items-center justify-between">
            <div className="system-md-semibold text-text-primary">
              {t(($) => $['nodes.triggerSchedule.title'], { ns: 'workflow' })}
            </div>
            {activeTab === 'configuration' && (
              <ModeToggle mode={mode} onChange={handleModeChange} />
            )}
          </div>

          {activeTab === 'login-binding' && triggerId && (
            <LoginBindingPanel appId={appId} triggerId={triggerId} />
          )}

          {activeTab === 'configuration' && (
            <>
              <div className="flex flex-col gap-2">
                <label className="mb-2 block text-xs font-medium text-text-tertiary">
                  {t(($) => $['overview.triggerInfo.scheduleTitle'], { ns: 'appOverview' })}
                </label>
                <Input
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                  placeholder={t(($) => $['overview.triggerInfo.scheduleTitlePlaceholder'], {
                    ns: 'appOverview',
                  })}
                />
              </div>

              {mode === 'visual' && (
                <div className="flex flex-col gap-3">
                  <div className="grid grid-cols-3 gap-3">
                    <div>
                      <label className="mb-2 block text-xs font-medium text-text-tertiary">
                        {t(($) => $['nodes.triggerSchedule.frequencyLabel'], { ns: 'workflow' })}
                      </label>
                      <FrequencySelector frequency={frequency} onChange={handleFrequencyChange} />
                    </div>
                    <div className="col-span-2">
                      {frequency === 'hourly' ? (
                        <OnMinuteSelector
                          value={visualConfig.on_minute}
                          onChange={(value) =>
                            setVisualConfig((prev) => ({ ...prev, on_minute: value }))
                          }
                        />
                      ) : (
                        <>
                          <label className="mb-2 block text-xs font-medium text-text-tertiary">
                            {t(($) => $['nodes.triggerSchedule.time'], { ns: 'workflow' })}
                          </label>
                          <TimePicker
                            notClearable
                            timezone={timezone || 'UTC'}
                            value={visualConfig.time || '12:00 AM'}
                            triggerFullWidth
                            onChange={(time) => {
                              if (time)
                                setVisualConfig((prev) => ({
                                  ...prev,
                                  time: time.format('h:mm A'),
                                }))
                            }}
                            onClear={() =>
                              setVisualConfig((prev) => ({ ...prev, time: '12:00 AM' }))
                            }
                            placeholder={t(($) => $['nodes.triggerSchedule.selectTime'], {
                              ns: 'workflow',
                            })}
                            showTimezone
                          />
                        </>
                      )}
                    </div>
                  </div>

                  {frequency === 'weekly' && (
                    <WeekdaySelector
                      selectedDays={visualConfig.weekdays ?? []}
                      onChange={(days) => setVisualConfig((prev) => ({ ...prev, weekdays: days }))}
                    />
                  )}

                  {frequency === 'monthly' && (
                    <MonthlyDaysSelector
                      selectedDays={visualConfig.monthly_days ?? [1]}
                      onChange={(days) =>
                        setVisualConfig((prev) => ({ ...prev, monthly_days: days }))
                      }
                    />
                  )}
                </div>
              )}

              {mode === 'cron' && (
                <div className="flex flex-col gap-2">
                  <label className="mb-2 block text-xs font-medium text-text-tertiary">
                    {t(($) => $['nodes.triggerSchedule.cronExpression'], { ns: 'workflow' })}
                  </label>
                  <Input
                    value={cronExpression}
                    onChange={(e) => setCronExpression(e.target.value)}
                    placeholder="0 0 * * *"
                    className="font-mono"
                  />
                </div>
              )}

              <div className="flex flex-col gap-2">
                <label className="block text-xs font-medium text-text-tertiary">
                  {t(($) => $['nodes.triggerSchedule.timezone'], { ns: 'workflow' })}
                </label>
                <TimezoneSelector value={timezone} onChange={setTimezone} />
              </div>

              <div className="flex flex-col gap-2 border-t border-divider-subtle pt-4">
                <label className="block text-xs font-medium text-text-tertiary">
                  {t(($) => $['overview.triggerInfo.promptLabel'], { ns: 'appOverview' })}
                </label>
                <div className="flex flex-col gap-1">
                  <span className="system-xs-regular text-text-tertiary">
                    {t(($) => $['overview.triggerInfo.promptTip'], { ns: 'appOverview' })}
                  </span>
                </div>
                <Textarea
                  value={prompt}
                  onValueChange={(value) => {
                    setPrompt(value)
                    setPromptError(false)
                  }}
                  rows={4}
                  placeholder={t(($) => $['overview.triggerInfo.promptPlaceholder'], {
                    ns: 'appOverview',
                  })}
                  className={cn(
                    'data-invalid:border-components-input-border-destructive',
                    promptError && 'border-components-input-border-destructive',
                  )}
                />
                {promptError && (
                  <span className="system-xs-regular text-text-destructive">
                    {t(($) => $['overview.triggerInfo.promptRequired'], { ns: 'appOverview' })}
                  </span>
                )}
              </div>

              <ConversationStrategyEditor
                triggerType="trigger-schedule"
                value={strategy}
                onChange={setStrategy}
              />

              <NextExecutionTimes data={previewPayload} />
            </>
          )}

          {activeTab === 'configuration' && (
            <div className="flex justify-end gap-2">
              <Button variant="ghost" onClick={onClose}>
                {t(($) => $['operation.cancel'], { ns: 'common' })}
              </Button>
              <Button disabled={!canSubmit} onClick={handleSubmit}>
                {t(($) => $['operation.save'], { ns: 'common' })}
              </Button>
            </div>
          )}
        </div>
      </DialogContent>
    </Dialog>
  )
}

type WebhookFormProps = {
  open: boolean
  onClose: () => void
  onSubmit: (value: {
    title: string
    prompt: string
    conversationStrategy?: ConversationStrategyValue
  }) => Promise<void>
  initialTitle?: string
  initialPrompt?: string
  initialStrategy?: ConversationStrategyValue
  webhookUrl?: string
  isPending: boolean
  /** Present only when editing an existing trigger; enables the "Login state" tab. */
  appId: string
  triggerId?: string | null
}

function WebhookFormDialog({
  open,
  onClose,
  onSubmit,
  initialTitle = '',
  initialPrompt = '',
  initialStrategy,
  webhookUrl,
  isPending,
  appId,
  triggerId,
}: WebhookFormProps) {
  const { t } = useTranslation()
  const [title, setTitle] = React.useState(initialTitle)
  const [prompt, setPrompt] = React.useState(initialPrompt)
  const [promptError, setPromptError] = React.useState(false)
  const [strategy, setStrategy] = React.useState<ConversationStrategyValue>(
    initialStrategy ?? conversationStrategyFromTrigger({}),
  )

  const handleSubmit = async () => {
    const prompt_ = prompt.trim()
    if (!prompt_) {
      setPromptError(true)
      return
    }
    setPromptError(false)
    await onSubmit({ title: title.trim() || '', prompt: prompt_, conversationStrategy: strategy })
  }

  const canSubmit = !isPending && prompt.trim().length > 0
  const [activeTab, setActiveTab] = React.useState<TriggerEditTab>('configuration')

  return (
    <Dialog open={open} onOpenChange={onClose}>
      <DialogContent className="sm:max-w-md">
        <div className="flex flex-col gap-4">
          <TriggerEditTabBar
            appId={appId}
            triggerId={triggerId}
            value={activeTab}
            onChange={setActiveTab}
          />

          <div className="system-md-semibold text-text-primary">
            {t(($) => $['overview.triggerInfo.webhookTitle'], { ns: 'appOverview' })}
          </div>

          {activeTab === 'login-binding' && triggerId && (
            <LoginBindingPanel appId={appId} triggerId={triggerId} />
          )}

          {activeTab === 'configuration' && (
            <>
              <div className="flex flex-col gap-2">
                <label className="block text-xs font-medium text-text-tertiary">
                  {t(($) => $['overview.triggerInfo.scheduleTitle'], { ns: 'appOverview' })}
                </label>
                <Input
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                  placeholder={t(($) => $['overview.triggerInfo.webhookTitlePlaceholder'], {
                    ns: 'appOverview',
                  })}
                />
              </div>

              {webhookUrl && (
                <div className="flex flex-col gap-2">
                  <label className="block text-xs font-medium text-text-tertiary">
                    {t(($) => $['overview.triggerInfo.webhookUrlLabel'], { ns: 'appOverview' })}
                  </label>
                  <div
                    className="flex h-8 min-w-0 items-center rounded-lg bg-components-input-bg-normal px-2"
                    translate="no"
                  >
                    <span className="min-w-0 flex-1 truncate system-sm-regular text-text-secondary">
                      {webhookUrl}
                    </span>
                    <SurfaceCopyButton content={webhookUrl} />
                  </div>
                </div>
              )}

              <div className="flex flex-col gap-2 border-t border-divider-subtle pt-4">
                <label className="block text-xs font-medium text-text-tertiary">
                  {t(($) => $['overview.triggerInfo.promptLabel'], { ns: 'appOverview' })}
                </label>
                <div className="flex flex-col gap-1">
                  <span className="system-xs-regular text-text-tertiary">
                    {t(($) => $['overview.triggerInfo.webhookPromptTip'], { ns: 'appOverview' })}
                  </span>
                </div>
                <Textarea
                  value={prompt}
                  onValueChange={(value) => {
                    setPrompt(value)
                    setPromptError(false)
                  }}
                  rows={4}
                  placeholder={t(($) => $['overview.triggerInfo.promptPlaceholder'], {
                    ns: 'appOverview',
                  })}
                  className={cn(promptError && 'border-components-input-border-destructive')}
                />
                {promptError && (
                  <span className="system-xs-regular text-text-destructive">
                    {t(($) => $['overview.triggerInfo.promptRequired'], { ns: 'appOverview' })}
                  </span>
                )}
              </div>

              <ConversationStrategyEditor
                triggerType="trigger-webhook"
                value={strategy}
                onChange={setStrategy}
              />
            </>
          )}

          {activeTab === 'configuration' && (
            <div className="flex justify-end gap-2">
              <Button variant="ghost" onClick={onClose}>
                {t(($) => $['operation.cancel'], { ns: 'common' })}
              </Button>
              <Button disabled={!canSubmit} onClick={handleSubmit}>
                {t(($) => $['operation.save'], { ns: 'common' })}
              </Button>
            </div>
          )}
        </div>
      </DialogContent>
    </Dialog>
  )
}

function SurfaceCopyButton({ content }: { content: string }) {
  const { t: tCommon } = useTranslation('common')
  const { copied, copy } = useClipboard({ timeout: 2000 })

  return (
    <Button
      variant="ghost"
      size="small"
      className="size-6 shrink-0 px-0 text-text-tertiary hover:text-text-secondary"
      aria-label={
        copied ? tCommon(($) => $['operation.copied']) : tCommon(($) => $['operation.copy'])
      }
      onClick={() => copy(content)}
    >
      <span
        aria-hidden
        className={cn(copied ? 'i-ri-check-line' : 'i-ri-file-copy-line', 'size-4')}
      />
    </Button>
  )
}

// The console `/trigger-provider/<provider>` route identifier is the provider's `name`, which
// the backend (`PluginTriggerClient.fetch_trigger_providers`) already mutates into the
// `organization/plugin/provider` form before serializing to `TriggerProviderApiEntity.name`.
// `TriggerProviderID` parses exactly this `organization/plugin/provider` form, so passing
// `provider.name` directly (rather than `${plugin_id}/${name}`) yields the correct 3 segments.
const triggerProviderRouteId = (provider: TriggerWithProvider) => provider.name

// Human-readable provider label: prefer the localized label, fall back to the provider
// `name` (which the backend has rewritten into the ``organization/plugin/provider`` route id).
const triggerProviderLabel = (provider: TriggerWithProvider, language: string) =>
  provider.label?.[language] || provider.label?.en_US || provider.name

// Resolve the human-readable subscription name for a plugin bound trigger: the trigger's
// ``source_id`` holds the subscription id, whose name is looked up from the provider's
// subscription list. Falls back to the provider label when the subscription is not found.
function PluginTriggerInlineInfo({
  trigger,
  triggerPlugins,
  language,
}: {
  trigger: AppTrigger
  triggerPlugins: TriggerWithProvider[]
  language: string
}) {
  const { t } = useTranslation()
  const provider = triggerPlugins.find((p) => triggerProviderRouteId(p) === trigger.provider_name)
  const { data: subscriptions } = useTriggerSubscriptions(
    trigger.provider_name ?? '',
    !!trigger.provider_name,
  )

  const providerLabel =
    provider?.label?.[language] || provider?.label?.en_US || trigger.provider_name || ''
  const subscriptionName = subscriptions?.find((s) => s.id === trigger.source_id)?.name ?? ''
  const eventLabel = trigger.event_name
    ? provider?.events?.find((e) => e.name === trigger.event_name)?.label?.[language] ||
      provider?.events?.find((e) => e.name === trigger.event_name)?.label?.en_US ||
      trigger.event_name
    : t(($) => $['overview.triggerInfo.pluginEventAll'], { ns: 'appOverview' })

  return (
    <>
      {providerLabel && <span>{providerLabel}</span>}
      {providerLabel && subscriptionName && <span className="text-text-tertiary"> · </span>}
      {subscriptionName && <span>{subscriptionName}</span>}
      {eventLabel && <span className="text-text-tertiary"> · {eventLabel}</span>}
    </>
  )
}

type PluginTriggerSubmitValue = {
  subscriptionId: string
  prompt: string
  eventName: string
  conversationStrategy?: ConversationStrategyValue
}

type PluginTriggerFormProps = {
  open: boolean
  onClose: () => void
  onSubmit: (value: PluginTriggerSubmitValue) => Promise<void>
  providers: TriggerWithProvider[]
  initialSubscriptionId?: string
  initialProviderName?: string
  initialPrompt?: string
  initialEventName?: string
  initialStrategy?: ConversationStrategyValue
  isPending: boolean
  /** Present only when editing an existing trigger; enables the "Login state" tab. */
  appId: string
  triggerId?: string | null
}

// The event option identity: a subscription event is scoped by its raw ``name`` (the
// backend filters ``AppTrigger.event_name == <incoming event name>`` at dispatch time).
const triggerEventOptionValue = (eventName: string) => eventName

function PluginTriggerDialog({
  open,
  onClose,
  onSubmit,
  providers,
  initialSubscriptionId = '',
  initialProviderName = '',
  initialPrompt = '',
  initialEventName = '',
  initialStrategy,
  isPending,
  appId,
  triggerId,
}: PluginTriggerFormProps) {
  const { t } = useTranslation()
  const language = useGetLanguage()
  const [subscriptionId, setSubscriptionId] = React.useState(initialSubscriptionId)
  const [prompt, setPrompt] = React.useState(initialPrompt)
  const [promptError, setPromptError] = React.useState(false)
  const [eventName, setEventName] = React.useState(initialEventName)
  const [strategy, setStrategy] = React.useState<ConversationStrategyValue>(
    initialStrategy ?? conversationStrategyFromTrigger({}),
  )

  // Selected provider route id. In edit mode the bound trigger's `provider_name` already holds
  // this exact string; in create mode it starts empty until the user picks a provider.
  const [providerRouteId, setProviderRouteId] = React.useState(initialProviderName)

  const { data: subscriptions } = useTriggerSubscriptions(
    providerRouteId,
    open && !!providerRouteId,
  )

  // The subscription events at play belong to the selected provider (not the subscription).
  const selectedProvider = providers.find((p) => triggerProviderRouteId(p) === providerRouteId)
  const providerEvents = selectedProvider?.events ?? []

  const handleProviderChange = (nextRouteId: string) => {
    setProviderRouteId(nextRouteId)
    setSubscriptionId('')
    setEventName('')
  }

  const handleSubscriptionChange = (nextSubscriptionId: string) => {
    setSubscriptionId(nextSubscriptionId)
    setEventName('')
  }

  // Displayed label for the selected provider, resolved by route id (Base UI's implicit
  // item lookup can miss in edit mode where the value arrives before items register).
  const selectedProviderLabel = providerRouteId
    ? (providers.find((p) => triggerProviderRouteId(p) === providerRouteId)?.label?.[language] ??
      providers.find((p) => triggerProviderRouteId(p) === providerRouteId)?.label?.en_US ??
      providerRouteId)
    : ''
  const selectedSubscriptionLabel = subscriptionId
    ? ((subscriptions ?? []).find((s) => s.id === subscriptionId)?.name ?? '')
    : ''
  const allEventsLabel = t(($) => $['overview.triggerInfo.pluginEventAll'], { ns: 'appOverview' })
  const selectedEventLabel = eventName
    ? (providerEvents.find((e) => e.name === eventName)?.label?.[language] ??
      providerEvents.find((e) => e.name === eventName)?.label?.en_US ??
      eventName)
    : allEventsLabel

  const handleSubmit = async () => {
    const prompt_ = prompt.trim()
    if (!subscriptionId) {
      setPromptError(true)
      return
    }
    if (!prompt_) {
      setPromptError(true)
      return
    }
    setPromptError(false)
    await onSubmit({ subscriptionId, prompt: prompt_, eventName, conversationStrategy: strategy })
  }

  const canSubmit = !isPending && !!subscriptionId && prompt.trim().length > 0
  const [activeTab, setActiveTab] = React.useState<TriggerEditTab>('configuration')

  return (
    <Dialog open={open} onOpenChange={onClose}>
      <DialogContent className="sm:max-w-md">
        <div className="flex flex-col gap-4">
          <TriggerEditTabBar
            appId={appId}
            triggerId={triggerId}
            value={activeTab}
            onChange={setActiveTab}
          />

          <div className="system-md-semibold text-text-primary">
            {t(($) => $['overview.triggerInfo.pluginTriggerTitle'], { ns: 'appOverview' })}
          </div>

          {activeTab === 'login-binding' && triggerId && (
            <LoginBindingPanel appId={appId} triggerId={triggerId} />
          )}

          {activeTab === 'configuration' && (
            <>
              <div className="flex flex-col gap-2">
                <label className="block text-xs font-medium text-text-tertiary">
                  {t(($) => $['overview.triggerInfo.pluginProviderLabel'], { ns: 'appOverview' })}
                </label>
                <Select
                  value={providerRouteId}
                  onValueChange={(v) => handleProviderChange(v ?? '')}
                >
                  <SelectTrigger className="w-full">
                    <SelectValue
                      placeholder={t(($) => $['overview.triggerInfo.pluginProviderPlaceholder'], {
                        ns: 'appOverview',
                      })}
                    >
                      {selectedProviderLabel}
                    </SelectValue>
                  </SelectTrigger>
                  <SelectContent popupClassName="w-[354px]">
                    {providers.map((provider) => (
                      <SelectItem key={provider.id} value={triggerProviderRouteId(provider)}>
                        <SelectItemText>{triggerProviderLabel(provider, language)}</SelectItemText>
                        <SelectItemIndicator />
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>

              <div className="flex flex-col gap-2">
                <label className="block text-xs font-medium text-text-tertiary">
                  {t(($) => $['overview.triggerInfo.pluginSubscriptionLabel'], {
                    ns: 'appOverview',
                  })}
                </label>
                <Select
                  value={subscriptionId}
                  onValueChange={(v) => handleSubscriptionChange(v ?? '')}
                >
                  <SelectTrigger className="w-full">
                    <SelectValue
                      placeholder={t(
                        ($) => $['overview.triggerInfo.pluginSubscriptionPlaceholder'],
                        {
                          ns: 'appOverview',
                        },
                      )}
                    >
                      {selectedSubscriptionLabel}
                    </SelectValue>
                  </SelectTrigger>
                  <SelectContent popupClassName="w-[354px]">
                    {(subscriptions ?? []).map((sub) => (
                      <SelectItem key={sub.id} value={sub.id}>
                        <SelectItemText>{sub.name}</SelectItemText>
                        <SelectItemIndicator />
                      </SelectItem>
                    ))}
                    {!subscriptions?.length && (
                      <div className="px-3 py-2 system-xs-regular text-text-tertiary">
                        {t(($) => $['overview.triggerInfo.pluginSubscriptionEmpty'], {
                          ns: 'appOverview',
                        })}
                      </div>
                    )}
                  </SelectContent>
                </Select>
              </div>

              {providerEvents.length > 0 && (
                <div className="flex flex-col gap-2">
                  <label className="block text-xs font-medium text-text-tertiary">
                    {t(($) => $['overview.triggerInfo.pluginEventLabel'], { ns: 'appOverview' })}
                  </label>
                  <Select value={eventName} onValueChange={(v) => setEventName(v ?? '')}>
                    <SelectTrigger className="w-full">
                      <SelectValue
                        placeholder={t(($) => $['overview.triggerInfo.pluginEventAll'], {
                          ns: 'appOverview',
                        })}
                      >
                        {selectedEventLabel}
                      </SelectValue>
                    </SelectTrigger>
                    <SelectContent popupClassName="w-[354px]">
                      {/* Empty value = listen to every event of the subscription. */}
                      <SelectItem value="">
                        <SelectItemText>
                          {t(($) => $['overview.triggerInfo.pluginEventAll'], {
                            ns: 'appOverview',
                          })}
                        </SelectItemText>
                        <SelectItemIndicator />
                      </SelectItem>
                      {providerEvents.map((event) => (
                        <SelectItem key={event.name} value={triggerEventOptionValue(event.name)}>
                          <SelectItemText>
                            {event.label?.[language] || event.label?.en_US || event.name}
                          </SelectItemText>
                          <SelectItemIndicator />
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>
              )}

              <div className="flex flex-col gap-2 border-t border-divider-subtle pt-4">
                <label className="block text-xs font-medium text-text-tertiary">
                  {t(($) => $['overview.triggerInfo.promptLabel'], { ns: 'appOverview' })}
                </label>
                <div className="flex flex-col gap-1">
                  <span className="system-xs-regular text-text-tertiary">
                    {t(($) => $['overview.triggerInfo.pluginPromptTip'], { ns: 'appOverview' })}
                  </span>
                </div>
                <Textarea
                  value={prompt}
                  onValueChange={(value) => {
                    setPrompt(value)
                    setPromptError(false)
                  }}
                  rows={4}
                  placeholder={t(($) => $['overview.triggerInfo.promptPlaceholder'], {
                    ns: 'appOverview',
                  })}
                  className={cn(promptError && 'border-components-input-border-destructive')}
                />
                {promptError && (
                  <span className="system-xs-regular text-text-destructive">
                    {t(($) => $['overview.triggerInfo.promptRequired'], { ns: 'appOverview' })}
                  </span>
                )}
              </div>

              <ConversationStrategyEditor
                triggerType="trigger-plugin"
                value={strategy}
                onChange={setStrategy}
              />
            </>
          )}

          {activeTab === 'configuration' && (
            <div className="flex justify-end gap-2">
              <Button variant="ghost" onClick={onClose}>
                {t(($) => $['operation.cancel'], { ns: 'common' })}
              </Button>
              <Button disabled={!canSubmit} onClick={handleSubmit}>
                {t(($) => $['operation.save'], { ns: 'common' })}
              </Button>
            </div>
          )}
        </div>
      </DialogContent>
    </Dialog>
  )
}

function TriggerCard({
  appInfo,
  appId: injectedAppId,
  variant,
  footerActions,
  onToggleResult,
}: ITriggerCardProps) {
  const { t } = useTranslation()
  const { t: tAgentV2 } = useTranslation('agentV2')
  const docLink = useDocLink()
  const language = useGetLanguage()
  const appId = injectedAppId ?? appInfo.id
  const surfaceStyle = variant === 'surface'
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
  const { mutateAsync: updateWebhook, isPending: updatingWebhook } = useUpdateWebhook()
  const { mutateAsync: deleteSchedule } = useDeleteSchedule()
  const { mutateAsync: deleteWebhook } = useDeleteWebhook()
  const { mutateAsync: createPluginTrigger, isPending: creatingPluginTrigger } =
    useCreatePluginTrigger()
  const { mutateAsync: updatePluginTrigger, isPending: updatingPluginTrigger } =
    useUpdatePluginTrigger()
  const { mutateAsync: deletePluginTrigger } = useDeletePluginTrigger()
  const invalidateAppTriggers = useInvalidateAppTriggers()
  // The plugin-provider list feeds two things: the `trigger-plugin` icon lookup, and the
  // "create plugin trigger" subscription-picker. The trigger-provider endpoint is now live (see
  // plugin-trigger-agent recovery), so query it as soon as the app can edit triggers.
  const { data: triggerPlugins } = useAllTriggerPlugins(canEditApp)

  // Zustand store for trigger status sync
  const { setTriggerStatus, setTriggerStatuses } = useTriggerStatusStore()

  const triggers = React.useMemo(() => triggersResponse?.data || [], [triggersResponse?.data])
  const triggerCount = triggers.length

  const [scheduleDialogOpen, setScheduleDialogOpen] = React.useState(false)
  const [editingSchedule, setEditingSchedule] = React.useState<AppTrigger | null>(null)
  const [editingCron, setEditingCron] = React.useState('')
  const [editingTimezone, setEditingTimezone] = React.useState(() => getBrowserTimezone() ?? 'UTC')
  const [editingPrompt, setEditingPrompt] = React.useState('')
  const [webhookDeleteTarget, setWebhookDeleteTarget] = React.useState<AppTrigger | null>(null)
  const [webhookFormOpen, setWebhookFormOpen] = React.useState(false)
  const [editingWebhook, setEditingWebhook] = React.useState<AppTrigger | null>(null)
  const [pluginDialogOpen, setPluginDialogOpen] = React.useState(false)
  const [editingPlugin, setEditingPlugin] = React.useState<AppTrigger | null>(null)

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

  const onOpenCreateSchedule = () => {
    setEditingSchedule(null)
    setEditingCron('')
    setEditingTimezone(getBrowserTimezone() ?? 'UTC')
    setEditingPrompt('')
    setScheduleDialogOpen(true)
  }

  const onOpenEditSchedule = (trigger: AppTrigger) => {
    setEditingSchedule(trigger)
    setEditingCron(trigger.cron_expression || '')
    setEditingTimezone(trigger.timezone || 'UTC')
    setEditingPrompt(trigger.prompt || '')
    setScheduleDialogOpen(true)
  }

  const onSubmitSchedule = async (value: ScheduleSubmitValue) => {
    if (!canEditApp) return
    const {
      title,
      mode,
      cronExpression,
      timezone,
      frequency,
      visualConfig,
      prompt,
      conversationStrategy,
    } = value
    const schedulePayload = {
      appId,
      title,
      mode,
      cronExpression,
      timezone,
      frequency,
      visualConfig,
      prompt,
    }
    try {
      if (editingSchedule) {
        await updateSchedule({
          ...schedulePayload,
          scheduleId: editingSchedule.source_id ?? editingSchedule.id,
          conversationStrategy: conversationStrategyToPatch(
            'trigger-schedule',
            conversationStrategy,
          ),
        })
      } else {
        await createSchedule(schedulePayload)
      }
      invalidateAppTriggers(appId)
      setScheduleDialogOpen(false)
      onToggleResult?.(null)
    } catch (error) {
      onToggleResult?.(error as Error)
    }
  }

  const onOpenCreateWebhook = () => {
    setEditingWebhook(null)
    setWebhookFormOpen(true)
  }

  const onOpenEditWebhook = (trigger: AppTrigger) => {
    setEditingWebhook(trigger)
    setWebhookFormOpen(true)
  }

  const onSubmitWebhook = async (value: {
    title: string
    prompt: string
    conversationStrategy?: ConversationStrategyValue
  }) => {
    if (!canEditApp) return
    const { title, prompt, conversationStrategy } = value
    try {
      if (editingWebhook) {
        await updateWebhook({
          appId,
          webhookId: editingWebhook.source_id ?? editingWebhook.id,
          title,
          prompt,
          conversationStrategy: conversationStrategy
            ? conversationStrategyToPatch('trigger-webhook', conversationStrategy)
            : undefined,
        })
      } else {
        await createWebhook({ appId, title, prompt })
      }
      invalidateAppTriggers(appId)
      setWebhookFormOpen(false)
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

  const onOpenCreatePluginTrigger = () => {
    setEditingPlugin(null)
    setPluginDialogOpen(true)
  }

  const onOpenEditPluginTrigger = (trigger: AppTrigger) => {
    setEditingPlugin(trigger)
    setPluginDialogOpen(true)
  }

  const onSubmitPluginTrigger = async (value: {
    subscriptionId: string
    prompt: string
    eventName: string
    conversationStrategy?: ConversationStrategyValue
  }) => {
    if (!canEditApp) return
    const { subscriptionId, prompt, eventName, conversationStrategy } = value
    try {
      if (editingPlugin) {
        await updatePluginTrigger({
          appId,
          triggerId: editingPlugin.id,
          prompt,
          eventName: eventName || null,
          conversationStrategy: conversationStrategy
            ? conversationStrategyToPatch('trigger-plugin', conversationStrategy)
            : undefined,
        })
      } else {
        await createPluginTrigger({ appId, subscriptionId, prompt, eventName: eventName || null })
      }
      invalidateAppTriggers(appId)
      setPluginDialogOpen(false)
      onToggleResult?.(null)
    } catch (error) {
      onToggleResult?.(error as Error)
    }
  }

  const onDeletePluginTrigger = async (trigger: AppTrigger) => {
    if (!canEditApp) return
    try {
      await deletePluginTrigger({ appId, triggerId: trigger.id })
      invalidateAppTriggers(appId)
      onToggleResult?.(null)
    } catch (error) {
      onToggleResult?.(error as Error)
    }
  }

  if (isLoading) {
    if (surfaceStyle) {
      return (
        <article className="w-full rounded-xl border border-components-panel-border bg-components-panel-bg shadow-xs">
          <div className="px-4 pt-4 pb-4">
            <div className="h-6 w-full animate-pulse rounded-sm bg-components-input-bg-normal"></div>
          </div>
        </article>
      )
    }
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

  // surface variant: align with AccessSurfaceCard shell used by ServiceApi/WebApp cards on agent-v2 access page.
  if (surfaceStyle) {
    return (
      <article className="w-full rounded-xl border border-components-panel-border bg-components-panel-bg shadow-xs">
        <div className="px-4 pt-4 pb-4">
          <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-2">
            <div className="flex min-w-48 flex-1 items-center gap-2">
              <span className="flex size-6 shrink-0 items-center justify-center rounded-lg bg-state-accent-solid text-text-primary-on-surface">
                <span aria-hidden className="i-custom-vender-workflow-trigger-all size-4" />
              </span>
              <h3 className="truncate system-md-semibold text-text-secondary">
                {t(($) => $['overview.triggerInfo.title'], { ns: 'appOverview' })}
              </h3>
              {triggerCount > 0 && (
                <span className="inline-flex items-center rounded-md bg-components-badge-bg-gray-soft px-1.5 code-xs-regular text-text-tertiary">
                  {triggerCount}
                </span>
              )}
            </div>
          </div>

          {triggerCount > 0 && (
            <div className="mt-3 flex flex-col gap-3">
              {triggers.map((trigger) => {
                const isWebhook = trigger.trigger_type === 'trigger-webhook'
                const isSchedule = trigger.trigger_type === 'trigger-schedule'
                const isPlugin = trigger.trigger_type === 'trigger-plugin'
                const infoText = isWebhook
                  ? trigger.webhook_url
                  : isSchedule
                    ? trigger.cron_expression
                    : isPlugin
                      ? (trigger.provider_name ?? '')
                      : ''
                return (
                  <div key={trigger.id} className="flex w-full items-center gap-3">
                    <div className="flex min-w-0 flex-1 items-center gap-3">
                      <div className="shrink-0">
                        {getTriggerIcon(trigger, triggerPlugins || [])}
                      </div>
                      <div className="min-w-0 flex-1">
                        <div className="truncate system-sm-medium text-text-secondary">
                          {trigger.title}
                        </div>
                        {(infoText || isPlugin) && (
                          <div className="mt-1 flex h-8 min-w-0 items-center rounded-lg bg-components-input-bg-normal px-2">
                            <span className="min-w-0 flex-1 truncate system-sm-regular text-text-secondary">
                              {isPlugin ? (
                                <PluginTriggerInlineInfo
                                  trigger={trigger}
                                  triggerPlugins={triggerPlugins ?? []}
                                  language={language}
                                />
                              ) : (
                                <span translate="no">{infoText}</span>
                              )}
                            </span>
                            {isSchedule && trigger.timezone && (
                              <>
                                <span className="mx-1.5 h-3.5 w-px shrink-0 bg-divider-regular" />
                                <span className="shrink-0 system-xs-regular text-text-tertiary">
                                  {trigger.timezone}
                                </span>
                              </>
                            )}
                            {isWebhook && <SurfaceCopyButton content={trigger.webhook_url ?? ''} />}
                            {canEditApp && (isSchedule || isWebhook || isPlugin) && (
                              <>
                                <span className="mx-1.5 h-3.5 w-px shrink-0 bg-divider-regular" />
                                <Button
                                  variant="ghost"
                                  size="small"
                                  className="size-6 shrink-0 px-0 text-text-tertiary hover:text-text-secondary"
                                  aria-label={t(
                                    ($) =>
                                      $[
                                        isSchedule
                                          ? 'overview.triggerInfo.editSchedule'
                                          : isWebhook
                                            ? 'overview.triggerInfo.editWebhook'
                                            : 'overview.triggerInfo.editPluginTrigger'
                                      ],
                                    { ns: 'appOverview' },
                                  )}
                                  onClick={() =>
                                    isSchedule
                                      ? onOpenEditSchedule(trigger)
                                      : isWebhook
                                        ? onOpenEditWebhook(trigger)
                                        : onOpenEditPluginTrigger(trigger)
                                  }
                                >
                                  <span aria-hidden className="i-ri-edit-line size-4" />
                                </Button>
                                <Button
                                  variant="ghost"
                                  size="small"
                                  className="size-6 shrink-0 px-0 text-text-tertiary hover:text-text-secondary"
                                  aria-label={t(
                                    ($) =>
                                      $[
                                        isSchedule
                                          ? 'overview.triggerInfo.deleteSchedule'
                                          : isWebhook
                                            ? 'overview.triggerInfo.deleteWebhook'
                                            : 'overview.triggerInfo.deletePluginTrigger'
                                      ],
                                    { ns: 'appOverview' },
                                  )}
                                  onClick={() =>
                                    isSchedule
                                      ? onDeleteSchedule(trigger)
                                      : isWebhook
                                        ? onDeleteWebhook(trigger)
                                        : onDeletePluginTrigger(trigger)
                                  }
                                >
                                  <span aria-hidden className="i-ri-delete-bin-line size-4" />
                                </Button>
                              </>
                            )}
                          </div>
                        )}
                      </div>
                    </div>
                    <div className="flex h-8 shrink-0 items-center gap-3 self-end">
                      <span
                        className={`inline-flex items-center gap-1 system-xs-semibold-uppercase whitespace-nowrap ${
                          trigger.status === 'enabled'
                            ? 'text-util-colors-green-green-700'
                            : 'text-text-tertiary'
                        }`}
                      >
                        <StatusDot
                          size="small"
                          status={trigger.status === 'enabled' ? 'success' : 'disabled'}
                        />
                        {trigger.status === 'enabled'
                          ? tAgentV2(($) => $['agentDetail.access.status.inService'])
                          : tAgentV2(($) => $['agentDetail.access.status.outOfService'])}
                      </span>
                      <Switch
                        checked={trigger.status === 'enabled'}
                        onCheckedChange={(enabled) => onToggleTrigger(trigger, enabled)}
                        disabled={!canEditApp}
                      />
                    </div>
                  </div>
                )
              })}
            </div>
          )}

          {triggerCount === 0 && (
            <div className="mt-3">
              <div className="system-xs-regular leading-4 text-text-tertiary">
                {t(($) => $['overview.triggerInfo.triggerStatusDescription'], {
                  ns: 'appOverview',
                })}{' '}
                <Link
                  href={docLink('/use-dify/nodes/trigger/overview')}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="text-text-accent hover:underline"
                >
                  {t(($) => $['overview.triggerInfo.learnAboutTriggers'], { ns: 'appOverview' })}
                </Link>
              </div>
            </div>
          )}
        </div>

        {(canEditApp || footerActions) && (
          <div className="flex min-h-16 flex-wrap items-center gap-2 border-t border-divider-subtle px-4 py-4">
            {canEditApp && (
              <>
                <Button
                  variant="secondary"
                  size="medium"
                  className="gap-1.5 px-3"
                  onClick={onOpenCreateSchedule}
                >
                  <span aria-hidden className="i-ri-time-line size-4" />
                  {t(($) => $['overview.triggerInfo.createSchedule'], { ns: 'appOverview' })}
                </Button>
                <Button
                  variant="secondary"
                  size="medium"
                  className="gap-1.5 px-3"
                  onClick={onOpenCreateWebhook}
                  disabled={creatingWebhook}
                >
                  <span aria-hidden className="i-ri-webhook-line size-4" />
                  {t(($) => $['overview.triggerInfo.generateWebhook'], { ns: 'appOverview' })}
                </Button>
                <Button
                  variant="secondary"
                  size="medium"
                  className="gap-1.5 px-3"
                  onClick={onOpenCreatePluginTrigger}
                  disabled={creatingPluginTrigger}
                >
                  <span aria-hidden className="i-ri-plug-2-line size-4" />
                  {t(($) => $['overview.triggerInfo.createPluginTrigger'], { ns: 'appOverview' })}
                </Button>
              </>
            )}
            {footerActions}
          </div>
        )}

        <ScheduleFormDialog
          key={`${scheduleDialogOpen}-${editingSchedule?.id ?? 'new'}`}
          open={scheduleDialogOpen}
          onClose={() => setScheduleDialogOpen(false)}
          onSubmit={onSubmitSchedule}
          initialTitle={editingSchedule?.title ?? ''}
          initialMode={editingSchedule?.mode ?? 'visual'}
          initialFrequency={editingSchedule?.frequency ?? 'daily'}
          initialVisualConfig={editingSchedule?.visual_config ?? undefined}
          initialCron={editingCron}
          initialTimezone={editingTimezone}
          initialPrompt={editingPrompt}
          initialStrategy={
            editingSchedule ? conversationStrategyFromTrigger(editingSchedule) : undefined
          }
          isPending={creatingSchedule}
          appId={appId}
          triggerId={editingSchedule?.id ?? null}
        />

        <WebhookFormDialog
          key={`webhook-${webhookFormOpen}-${editingWebhook?.id ?? 'new'}`}
          open={webhookFormOpen}
          onClose={() => setWebhookFormOpen(false)}
          onSubmit={onSubmitWebhook}
          initialTitle={editingWebhook?.title ?? ''}
          initialPrompt={editingWebhook?.prompt ?? ''}
          initialStrategy={
            editingWebhook ? conversationStrategyFromTrigger(editingWebhook) : undefined
          }
          webhookUrl={editingWebhook?.webhook_url ?? undefined}
          isPending={creatingWebhook || updatingWebhook}
          appId={appId}
          triggerId={editingWebhook?.id ?? null}
        />

        <PluginTriggerDialog
          key={`plugin-${pluginDialogOpen}-${editingPlugin?.id ?? 'new'}`}
          open={pluginDialogOpen}
          onClose={() => setPluginDialogOpen(false)}
          onSubmit={onSubmitPluginTrigger}
          providers={triggerPlugins ?? []}
          initialSubscriptionId={editingPlugin?.source_id ?? ''}
          initialProviderName={editingPlugin?.provider_name ?? ''}
          initialPrompt={editingPlugin?.prompt ?? ''}
          initialEventName={editingPlugin?.event_name ?? ''}
          initialStrategy={
            editingPlugin ? conversationStrategyFromTrigger(editingPlugin) : undefined
          }
          isPending={creatingPluginTrigger || updatingPluginTrigger}
          appId={appId}
          triggerId={editingPlugin?.id ?? null}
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
      </article>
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
                      <>
                        <Button
                          variant="ghost"
                          size="small"
                          className="gap-1 text-text-tertiary"
                          onClick={() => onOpenEditWebhook(trigger)}
                        >
                          {t(($) => $['overview.triggerInfo.editWebhook'], { ns: 'appOverview' })}
                        </Button>
                        <Button
                          variant="ghost"
                          size="small"
                          className="gap-1 text-text-tertiary"
                          onClick={() => onDeleteWebhook(trigger)}
                        >
                          <RiDeleteBinLine className="size-3.5" />
                          {t(($) => $['overview.triggerInfo.deleteWebhook'], { ns: 'appOverview' })}
                        </Button>
                      </>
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
                {trigger.trigger_type === 'trigger-plugin' && (
                  <div className="flex shrink-0 items-center gap-1">
                    {trigger.provider_name && (
                      <span className="max-w-[160px] truncate system-xs-regular text-text-tertiary">
                        <PluginTriggerInlineInfo
                          trigger={trigger}
                          triggerPlugins={triggerPlugins ?? []}
                          language={language}
                        />
                      </span>
                    )}
                    {canEditApp && (
                      <>
                        <Button
                          variant="ghost"
                          size="small"
                          onClick={() => onOpenEditPluginTrigger(trigger)}
                        >
                          {t(($) => $['overview.triggerInfo.editPluginTrigger'], {
                            ns: 'appOverview',
                          })}
                        </Button>
                        <Button
                          variant="ghost"
                          size="small"
                          onClick={() => onDeletePluginTrigger(trigger)}
                        >
                          <RiDeleteBinLine className="size-3.5" />
                          {t(($) => $['overview.triggerInfo.deletePluginTrigger'], {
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
              onClick={onOpenCreateWebhook}
              disabled={creatingWebhook}
            >
              {t(($) => $['overview.triggerInfo.generateWebhook'], { ns: 'appOverview' })}
            </Button>
            <Button
              variant="ghost"
              size="small"
              onClick={onOpenCreatePluginTrigger}
              disabled={creatingPluginTrigger}
            >
              {t(($) => $['overview.triggerInfo.createPluginTrigger'], { ns: 'appOverview' })}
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
                  onClick={onOpenCreateWebhook}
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
          initialTitle={editingSchedule?.title ?? ''}
          initialMode={editingSchedule?.mode ?? 'visual'}
          initialFrequency={editingSchedule?.frequency ?? 'daily'}
          initialVisualConfig={editingSchedule?.visual_config ?? undefined}
          initialCron={editingCron}
          initialTimezone={editingTimezone}
          initialPrompt={editingPrompt}
          initialStrategy={
            editingSchedule ? conversationStrategyFromTrigger(editingSchedule) : undefined
          }
          isPending={creatingSchedule}
          appId={appId}
          triggerId={editingSchedule?.id ?? null}
        />

        <WebhookFormDialog
          key={`webhook-${webhookFormOpen}-${editingWebhook?.id ?? 'new'}`}
          open={webhookFormOpen}
          onClose={() => setWebhookFormOpen(false)}
          onSubmit={onSubmitWebhook}
          initialTitle={editingWebhook?.title ?? ''}
          initialPrompt={editingWebhook?.prompt ?? ''}
          initialStrategy={
            editingWebhook ? conversationStrategyFromTrigger(editingWebhook) : undefined
          }
          webhookUrl={editingWebhook?.webhook_url ?? undefined}
          isPending={creatingWebhook || updatingWebhook}
          appId={appId}
          triggerId={editingWebhook?.id ?? null}
        />

        <PluginTriggerDialog
          key={`plugin-${pluginDialogOpen}-${editingPlugin?.id ?? 'new'}`}
          open={pluginDialogOpen}
          onClose={() => setPluginDialogOpen(false)}
          onSubmit={onSubmitPluginTrigger}
          providers={triggerPlugins ?? []}
          initialSubscriptionId={editingPlugin?.source_id ?? ''}
          initialProviderName={editingPlugin?.provider_name ?? ''}
          initialPrompt={editingPlugin?.prompt ?? ''}
          initialEventName={editingPlugin?.event_name ?? ''}
          initialStrategy={
            editingPlugin ? conversationStrategyFromTrigger(editingPlugin) : undefined
          }
          isPending={creatingPluginTrigger || updatingPluginTrigger}
          appId={appId}
          triggerId={editingPlugin?.id ?? null}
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
