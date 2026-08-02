import type { CommonNodeType, Variable } from '@/app/components/workflow-shared/types'

export type EndNodeType = CommonNodeType & {
  outputs: Variable[]
}
