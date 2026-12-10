import { describe, expect, it } from 'vitest'
import type { AgentSkill } from '@/features/agent-v2/agent-composer/form-state'
import { diffInstalledSkills } from '../skill-diff'

const packageSkill = (name: string, packageVersionId: string, sourceVersion?: string): AgentSkill => ({
  id: name,
  name,
  fileKind: 'package',
  packageVersionId,
  sourceVersion,
})

describe('diffInstalledSkills', () => {
  it('detects added, removed, and changed package skills', () => {
    const draft = [
      packageSkill('oa-helper', 'pkg-2', '2.0.0'),
      packageSkill('new-skill', 'pkg-9', '1.0.0'),
    ]
    const published = [
      packageSkill('oa-helper', 'pkg-1', '1.0.0'),
      packageSkill('old-skill', 'pkg-3', '0.1.0'),
    ]

    expect(diffInstalledSkills(draft, published)).toEqual([
      {
        kind: 'changed',
        name: 'oa-helper',
        fromVersion: '1.0.0',
        toVersion: '2.0.0',
      },
      {
        kind: 'added',
        name: 'new-skill',
        toVersion: '1.0.0',
      },
      {
        kind: 'removed',
        name: 'old-skill',
        fromVersion: '0.1.0',
      },
    ])
  })
})
