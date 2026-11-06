import type { MutationOptions } from '@tanstack/react-query'
import type { DataSourceItem } from '@/app/components/workflow-shared/block-selector/types'
import type {
  ExportTemplateDSLResponse,
  PipelineCheckDependenciesResponse,
} from '@/models/pipeline'
import { useMutation, useQuery } from '@tanstack/react-query'
import { get } from './base'
import { useInvalid } from './use-base'

const NAME_SPACE = 'pipeline'

export const useCheckPipelineDependencies = (
  mutationOptions: MutationOptions<PipelineCheckDependenciesResponse, Error, string> = {},
) => {
  return useMutation({
    mutationKey: [NAME_SPACE, 'check-dependencies'],
    mutationFn: (pipelineId: string) => {
      return get<PipelineCheckDependenciesResponse>(
        `/rag/pipelines/imports/${pipelineId}/check-dependencies`,
      )
    },
    ...mutationOptions,
  })
}

export const useDataSourceList = (enabled: boolean, onSuccess?: (v: DataSourceItem[]) => void) => {
  return useQuery<DataSourceItem[]>({
    enabled,
    queryKey: [NAME_SPACE, 'datasource'],
    staleTime: 0,
    queryFn: async () => {
      const data = await get<DataSourceItem[]>('/rag/pipelines/datasource-plugins')
      onSuccess?.(data)
      return data
    },
    retry: false,
  })
}

export const useInvalidDataSourceList = () => {
  return useInvalid([NAME_SPACE, 'datasource'])
}

export const useExportPipelineDSL = () => {
  return useMutation({
    mutationKey: [NAME_SPACE, 'export-pipeline-dsl'],
    mutationFn: ({ pipelineId, include = false }: { pipelineId: string; include?: boolean }) => {
      return get<ExportTemplateDSLResponse>(
        `/rag/pipelines/${pipelineId}/exports?include_secret=${include}`,
      )
    },
  })
}
