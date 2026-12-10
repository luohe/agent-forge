'use client'

import { useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { SearchInput } from '@/app/components/base/search-input'
import type { AgentSkill } from '@/features/agent-v2/agent-composer/form-state'
import {
  preferredSyncedVersion,
  type SkillBinding,
  type SkillSyncedVersion,
} from '@/service/skill-packages'

type AgentSkillAddMenuProps = {
  bindings: SkillBinding[]
  installedNames: Set<string>
  loading?: boolean
  onPick: (binding: SkillBinding) => void
}

export function AgentSkillAddMenu({
  bindings,
  installedNames,
  loading,
  onPick,
}: AgentSkillAddMenuProps) {
  const { t } = useTranslation('agentV2')
  const [query, setQuery] = useState('')
  const candidates = useMemo(() => {
    const normalized = query.trim().toLowerCase()
    return bindings.filter((binding) => {
      if (
        installedNames.has(binding.title)
        || installedNames.has(`${binding.source_type}:${binding.source_ref}`)
        || binding.synced_versions.some((item) =>
          installedNames.has(item.name) || installedNames.has(item.package_version_id),
        )
      ) return false
      if (!preferredSyncedVersion(binding)) return false
      if (!normalized) return true
      const haystack = `${binding.title} ${binding.description} ${binding.source_ref}`.toLowerCase()
      return haystack.includes(normalized)
    })
  }, [bindings, installedNames, query])

  return (
    <div className="flex w-72 flex-col gap-2 p-2">
      <SearchInput
        className="w-full"
        placeholder={t(($) => $['agentDetail.configure.skills.searchPlaceholder'])}
        value={query}
        onValueChange={setQuery}
      />
      <div className="max-h-64 space-y-1 overflow-y-auto">
        {loading ? (
          <div className="px-2 py-3 system-xs-regular text-text-tertiary">
            {t(($) => $['agentDetail.configure.skills.loading'])}
          </div>
        ) : null}
        {!loading && candidates.length === 0 ? (
          <div className="px-2 py-3 system-xs-regular text-text-tertiary">
            {t(($) => $['agentDetail.configure.skills.installEmpty'])}
          </div>
        ) : null}
        {candidates.map((binding) => {
          const preferred = preferredSyncedVersion(binding)
          return (
            <button
              key={`${binding.source_type}:${binding.source_ref}`}
              type="button"
              className="flex w-full flex-col rounded-lg px-2 py-1.5 text-left hover:bg-state-base-hover"
              onClick={() => onPick(binding)}
            >
              <span className="flex items-center gap-2">
                <span className="min-w-0 flex-1 truncate system-sm-semibold text-text-primary">
                  {binding.title}
                </span>
                {preferred ? (
                  <span className="shrink-0 system-2xs-medium text-text-tertiary">
                    {preferred.source_version}
                  </span>
                ) : null}
              </span>
              {binding.description ? (
                <span className="truncate system-xs-regular text-text-tertiary">{binding.description}</span>
              ) : null}
            </button>
          )
        })}
      </div>
    </div>
  )
}

export function skillFromSynced(binding: SkillBinding, synced: SkillSyncedVersion): AgentSkill {
  return {
    id: synced.name || binding.title || binding.source_ref,
    name: synced.name || binding.title || binding.source_ref,
    description: binding.description || undefined,
    fileKind: 'package',
    packageVersionId: synced.package_version_id,
    sourceType: binding.source_type,
    sourceRef: binding.source_ref,
    sourceVersion: synced.source_version,
  }
}

export function skillFromPreferred(binding: SkillBinding): AgentSkill | null {
  const preferred = preferredSyncedVersion(binding)
  if (!preferred) return null
  return skillFromSynced(binding, preferred)
}
