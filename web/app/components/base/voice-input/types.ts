import type { AppSourceType } from '@/service/share'

export type SpeechToTextTarget =
  | {
      type: 'app'
      appId?: string
      appSourceType: AppSourceType.webApp
    }
  | {
      type: 'app'
      appId: string
      appSourceType: Exclude<AppSourceType, AppSourceType.webApp>
    }
  | {
      type: 'consoleApp'
      appId: string
    }
