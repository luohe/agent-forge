import type { SpeechToTextTarget } from './types'
import { audioToText } from '@/service/share'

export async function transcribeAudio(
  target: SpeechToTextTarget,
  file: File,
  signal?: AbortSignal,
): Promise<{ text: string }> {
  const formData = new FormData()
  formData.append('file', file)
  return audioToText(target.appSourceType, target.appId, formData, signal)
}
