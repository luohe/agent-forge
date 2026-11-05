import type { SpeechToTextTarget } from './types'
import { audioToText } from '@/service/share'

export async function transcribeAudio(
  target: SpeechToTextTarget,
  file: File,
  signal?: AbortSignal,
): Promise<{ text: string }> {
  if (target.type === 'consoleApp') {
    const { consoleClient } = await import('@/service/client')
    return consoleClient.apps.byAppId.audioToText.post(
      {
        body: { file },
        params: { app_id: target.appId },
      },
      { signal },
    )
  }

  const formData = new FormData()
  formData.append('file', file)
  return audioToText(target.appSourceType, target.appId, formData, signal)
}
