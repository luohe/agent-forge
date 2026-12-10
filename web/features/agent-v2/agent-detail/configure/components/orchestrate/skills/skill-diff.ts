import type { AgentSkill } from '@/features/agent-v2/agent-composer/form-state'

export type SkillPublishChange =
  | { kind: 'added'; name: string; toVersion?: string }
  | { kind: 'removed'; name: string; fromVersion?: string }
  | { kind: 'changed'; name: string; fromVersion?: string; toVersion?: string }

function skillIdentity(skill: AgentSkill) {
  if (skill.fileKind === 'package') return `package:${skill.packageVersionId ?? ''}`
  return `tool_file:${skill.fileId ?? ''}`
}

function skillVersionLabel(skill: AgentSkill) {
  if (skill.fileKind === 'package') return skill.sourceVersion || skill.packageVersionId || undefined
  return skill.fileId || undefined
}

export function diffInstalledSkills(
  draftSkills: AgentSkill[],
  publishedSkills: AgentSkill[],
): SkillPublishChange[] {
  const draftByName = new Map(draftSkills.map((skill) => [skill.name, skill]))
  const publishedByName = new Map(publishedSkills.map((skill) => [skill.name, skill]))
  const changes: SkillPublishChange[] = []

  for (const [name, draft] of draftByName) {
    const published = publishedByName.get(name)
    if (!published) {
      changes.push({ kind: 'added', name, toVersion: skillVersionLabel(draft) })
      continue
    }
    if (skillIdentity(draft) !== skillIdentity(published)) {
      changes.push({
        kind: 'changed',
        name,
        fromVersion: skillVersionLabel(published),
        toVersion: skillVersionLabel(draft),
      })
    }
  }

  for (const [name, published] of publishedByName) {
    if (draftByName.has(name)) continue
    changes.push({ kind: 'removed', name, fromVersion: skillVersionLabel(published) })
  }

  return changes
}
