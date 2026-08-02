import type { CommonNodeType, Variable } from '@/app/components/workflow-shared/types'

export type AnswerNodeType = CommonNodeType & {
  variables: Variable[]
  answer: string
}
