import type { CommonNodeType, InputVar } from '@/app/components/workflow-shared/types'

export type StartNodeType = CommonNodeType & {
  variables: InputVar[]
}
