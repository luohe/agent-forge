import type { AppIconSelection } from '@/app/components/base/app-icon-picker'

export type AgentFormValues = {
  description?: string
  name?: string
  role?: string
}

export type AgentIconSelection =
  | AppIconSelection
  | {
      type: 'link'
      icon: string
      url: string
    }

export const defaultAgentIcon = {
  type: 'emoji',
  icon: '🧸',
  background: '#F5F3FF',
} satisfies AppIconSelection
