import type { AppIconType } from '@/types/app'

type AppBasicInfo = {
  id: string
  mode: string
  icon_type: AppIconType | null
  icon: string
  icon_background: string
  icon_url: string
  name: string
  description: string
  use_icon_as_answer_icon: boolean
  // Public web-share code (Site.code), present only when the site is enabled.
  // Agent apps link to /agent/{web_share_code} from the sidebar. Optional to
  // match the generated contract (web_share_code?: string | null).
  web_share_code?: string | null
}

export type AppCategory = string

export type App = {
  app: AppBasicInfo
  app_id: string
  description: string
  copyright: string
  privacy_policy: string | null
  custom_disclaimer: string | null
  categories: AppCategory[]
  position: number
  is_listed: boolean
  install_count: number
  installed: boolean
  editable: boolean
  is_agent: boolean
  can_trial: boolean
}

export type InstalledApp = {
  app: AppBasicInfo
  id: string
  uninstallable: boolean
  is_pinned: boolean
}
