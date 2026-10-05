export type ScheduleMode = 'visual' | 'cron'

export type ScheduleFrequency = 'hourly' | 'daily' | 'weekly' | 'monthly'

type VisualConfig = {
  time?: string
  weekdays?: string[]
  on_minute?: number
  monthly_days?: (number | 'last')[]
}

export type ScheduleTriggerPayload = {
  mode: ScheduleMode
  frequency?: ScheduleFrequency
  cron_expression?: string
  visual_config?: VisualConfig
  timezone?: string
  prompt?: string
}
