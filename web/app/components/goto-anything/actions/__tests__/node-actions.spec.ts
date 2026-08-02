import type { SearchResult } from '../types'
import {
  findWorkflowNodes,
  registerWorkflowNodeSearch,
} from '@/app/components/workflow-shared/goto-anything-search'

describe('workflow node search registry', () => {
  it('registers, searches, and unregisters workflow nodes', () => {
    const results: SearchResult[] = [
      { id: 'workflow-node-1', title: 'LLM', type: 'workflow-node', data: {} as never },
    ]
    const search = vi.fn().mockReturnValue(results)
    const unregister = registerWorkflowNodeSearch(search)

    expect(findWorkflowNodes('llm')).toEqual(results)
    expect(search).toHaveBeenCalledWith('llm')

    unregister()

    expect(findWorkflowNodes('llm')).toEqual([])
  })
})
