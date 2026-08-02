import type { CommonNodeType, Variable } from '@/app/components/workflow-shared/types'

export type TemplateTransformNodeType = CommonNodeType & {
  variables: Variable[]
  template: string
}
