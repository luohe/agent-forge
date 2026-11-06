import type { FetchWorkflowDraftResponse } from '@/types/workflow'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { get } from './base'

const NAME_SPACE = 'workflow'

export const useAppWorkflow = (appID: string) => {
  return useQuery<FetchWorkflowDraftResponse | null>({
    enabled: !!appID,
    queryKey: [NAME_SPACE, 'publish', appID],
    queryFn: () => get<FetchWorkflowDraftResponse | null>(`/apps/${appID}/workflows/publish`),
  })
}

export const useInvalidateAppWorkflow = () => {
  const queryClient = useQueryClient()
  return (appID: string) => {
    queryClient.invalidateQueries({
      queryKey: [NAME_SPACE, 'publish', appID],
    })
  }
}
