import type { ToolInvocation } from '../session-command-state'
import { projectTaskList } from '../task-list-state'

let invocationSequence = 0

function invocation(
  name: ToolInvocation['name'],
  args: Record<string, unknown>,
  result?: unknown,
  structuredResult?: unknown,
): ToolInvocation {
  return {
    toolUseId: `${name}-${++invocationSequence}`,
    name,
    args,
    result,
    structuredResult,
    status: result === undefined && structuredResult === undefined ? 'running' : 'done',
  }
}

describe('projectTaskList', () => {
  it('creates stable tasks from structured TaskCreate results and applies updates', () => {
    const projection = projectTaskList([
      invocation(
        'TaskCreate',
        {
          subject: 'Implement projection',
          description: 'Build reducer',
          activeForm: 'Building reducer',
        },
        'Task #1 created',
        { task: { id: '1', subject: 'Implement projection' } },
      ),
      invocation(
        'TaskUpdate',
        { taskId: '1', status: 'in_progress', owner: 'frontend' },
        'Updated',
      ),
    ])

    expect(projection.tasks).toEqual([
      expect.objectContaining({
        id: '1',
        subject: 'Implement projection',
        description: 'Build reducer',
        activeForm: 'Building reducer',
        status: 'in_progress',
        owner: 'frontend',
      }),
    ])
    expect(projection.handledToolUseIds).toHaveLength(2)
    expect(projection.anchorToolUseId).toBe(projection.handledToolUseIds[1])
  })

  it('recovers a refreshed task list from the current text output', () => {
    const projection = projectTaskList([
      invocation(
        'TaskList',
        {},
        '#1 [in_progress] TASK_STRUCTURED_PROBE_PARALLEL_A\n#2 [completed] TASK_STRUCTURED_PROBE_PARALLEL_B',
      ),
    ])

    expect(projection.tasks).toEqual([
      expect.objectContaining({
        id: '1',
        status: 'in_progress',
        subject: 'TASK_STRUCTURED_PROBE_PARALLEL_A',
      }),
      expect.objectContaining({
        id: '2',
        status: 'completed',
        subject: 'TASK_STRUCTURED_PROBE_PARALLEL_B',
      }),
    ])
    expect(projection.handledToolUseIds).toHaveLength(1)
  })

  it('recovers a refreshed TaskGet result from its text output', () => {
    const taskGet = invocation(
      'TaskGet',
      { taskId: '1' },
      'Task #1: 验收 Task List 创建\nStatus: in_progress\nDescription: 验收 Task List 创建',
    )
    const projection = projectTaskList([taskGet])

    expect(projection.tasks).toEqual([
      expect.objectContaining({
        id: '1',
        subject: '验收 Task List 创建',
        description: '验收 Task List 创建',
        status: 'in_progress',
      }),
    ])
    expect(projection.handledToolUseIds).toContain(taskGet.toolUseId)
  })

  it('uses TaskGet and TaskList as corrective snapshots without erasing known detail', () => {
    const projection = projectTaskList([
      invocation('TaskGet', { taskId: '1' }, undefined, {
        task: {
          id: '1',
          subject: 'Initial title',
          description: 'Keep this detail',
          status: 'pending',
          blocks: ['2'],
          blockedBy: [],
        },
      }),
      invocation('TaskList', {}, undefined, {
        tasks: [
          {
            id: '1',
            subject: 'Renamed title',
            status: 'in_progress',
            owner: 'worker',
            blockedBy: ['3'],
          },
        ],
      }),
    ])

    expect(projection.tasks).toEqual([
      expect.objectContaining({
        id: '1',
        subject: 'Renamed title',
        description: 'Keep this detail',
        status: 'in_progress',
        owner: 'worker',
        blocks: ['2'],
        blockedBy: ['3'],
      }),
    ])
  })

  it('can recover an updated task that has not been preceded by its create event', () => {
    const projection = projectTaskList([
      invocation(
        'TaskUpdate',
        { taskId: '9', subject: 'Recovered task', status: 'in_progress' },
        'Updated',
      ),
    ])

    expect(projection.tasks).toEqual([
      expect.objectContaining({ id: '9', subject: 'Recovered task', status: 'in_progress' }),
    ])
  })

  it('uses a TaskList snapshot as the current visible set', () => {
    const projection = projectTaskList([
      invocation('TaskCreate', { subject: 'Removed from snapshot' }, 'Task #1 created'),
      invocation('TaskCreate', { subject: 'Still present' }, 'Task #2 created'),
      invocation('TaskList', {}, '#2 [pending] Still present'),
    ])

    expect(projection.tasks).toEqual([
      expect.objectContaining({ id: '2', subject: 'Still present', status: 'pending' }),
    ])
  })

  it('leaves failed task calls visible as diagnostic fallbacks', () => {
    const failed = {
      ...invocation(
        'TaskCreate',
        { subject: 'Must not be projected' },
        'Task #8 created before failure',
      ),
      isError: true,
      status: 'error' as const,
    }
    const projection = projectTaskList([failed])

    expect(projection.tasks).toEqual([])
    expect(projection.handledToolUseIds).not.toContain(failed.toolUseId)
    expect(projection.anchorToolUseId).toBeUndefined()
  })

  it('removes deleted tasks and leaves malformed task calls visible as fallbacks', () => {
    const created = invocation('TaskCreate', { subject: 'Temporary' }, 'Task #7 created')
    const deleted = invocation('TaskUpdate', { taskId: '7', status: 'deleted' }, 'Updated')
    const malformed = invocation('TaskList', {}, 'not a task list')
    const projection = projectTaskList([created, deleted, malformed])

    expect(projection.tasks).toEqual([])
    expect(projection.handledToolUseIds).toContain(created.toolUseId)
    expect(projection.handledToolUseIds).toContain(deleted.toolUseId)
    expect(projection.handledToolUseIds).not.toContain(malformed.toolUseId)
  })
})
