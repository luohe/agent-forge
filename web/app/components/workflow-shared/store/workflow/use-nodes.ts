import { useStore } from '@/app/components/workflow-shared/store'

const useWorkflowNodes = () => useStore((s) => s.nodes)

export default useWorkflowNodes
