import type { CommonResponse } from '@/models/common'
import type { FetchWorkflowDraftResponse } from '@/types/workflow'
import { get, post } from './base'

export const fetchWorkflowDraft = (url: string) => {
  return get(url, {}, { silent: true }) as Promise<FetchWorkflowDraftResponse>
}

export const fetchPublishedWorkflow = (url: string) => {
  return get<FetchWorkflowDraftResponse | null>(url)
}

export const submitHumanInputForm = (
  token: string,
  data: {
    inputs: Record<string, unknown>
    action: string
  },
) => {
  return post(`/form/human_input/${token}`, { body: data })
}
