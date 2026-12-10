'use client'

import { useCallback, useMemo, useRef, useState } from 'react'
import { cn } from '@langgenius/dify-ui/cn'
import { Popover, PopoverContent, PopoverTrigger } from '@langgenius/dify-ui/popover'
import { useAtomValue, useSetAtom } from 'jotai'
import { useTranslation } from 'react-i18next'
import type { AgentOrchestrateAddActionOptions } from '../add-actions-context'
import type { AgentSkill } from '@/features/agent-v2/agent-composer/form-state'
import Badge from '@/app/components/base/badge'
import {
  agentComposerSkillsAtom,
  removeAgentSkillAtom,
  upsertAgentSkillAtom,
} from '@/features/agent-v2/agent-composer/store-modules/skills'
import {
  installedBehindSyncedLatest,
  useSkillBindings,
  type SkillBinding,
} from '@/service/skill-packages'
import { useRegisterAgentOrchestrateAddAction } from '../add-actions-context'
import { ConfigureSectionAddButton } from '../common/add-button'
import { ConfigureSectionEmpty } from '../common/empty'
import { ConfigureSection } from '../common/section'
import { AgentConfigureTipContent } from '../common/tip-content'
import { useAgentOrchestrateReadOnly } from '../read-only-context'
import { AgentSkillAddMenu, skillFromPreferred, skillFromSynced } from './install-panel'

type AgentSkillsProps = {
  agentId: string
}

function SkillIcon() {
  return (
    <span className="flex size-5 shrink-0 items-center justify-center rounded-md border-[0.5px] border-divider-subtle bg-util-colors-blue-brand-blue-500 p-[3px] text-text-primary-on-surface shadow-xs shadow-shadow-shadow-3">
      <span aria-hidden className="i-ri-puzzle-line size-3.5" />
    </span>
  )
}

function findBindingForSkill(skill: AgentSkill, bindings: SkillBinding[]) {
  if (skill.sourceType && skill.sourceRef) {
    return bindings.find(
      (binding) =>
        binding.source_type === skill.sourceType && binding.source_ref === skill.sourceRef,
    )
  }
  if (skill.packageVersionId) {
    return bindings.find((binding) =>
      binding.synced_versions.some((item) => item.package_version_id === skill.packageVersionId),
    )
  }
  return bindings.find((binding) => binding.title === skill.name || binding.source_ref === skill.name)
}

function AgentSkillRow({
  skill,
  binding,
  onRemove,
  onChangeVersion,
}: {
  skill: AgentSkill
  binding?: SkillBinding
  onRemove: () => void
  onChangeVersion: (packageVersionId: string) => void
}) {
  const { t } = useTranslation('agentV2')
  const readOnly = useAgentOrchestrateReadOnly()
  const needsUpdate = binding ? installedBehindSyncedLatest(skill, binding) : false
  const versionLabel =
    skill.sourceVersion ||
    binding?.synced_versions.find((item) => item.package_version_id === skill.packageVersionId)
      ?.source_version ||
    skill.packageVersionId ||
    skill.fileId ||
    '—'
  const versions = binding?.synced_versions ?? []
  const [versionMenuOpen, setVersionMenuOpen] = useState(false)
  const versionBadge = (
    <Badge
      className={cn(
        'mx-0 flex shrink-0',
        versions.length > 0 && !readOnly && 'hover:bg-state-base-hover',
        versionMenuOpen && 'bg-state-base-hover',
      )}
      uppercase={false}
      hasRedCornerMark={needsUpdate}
      text={
        <>
          <div>{versionLabel}</div>
          {versions.length > 0 && !readOnly ? (
            <span aria-hidden className="ml-1 i-ri-arrow-left-right-line size-3 text-text-tertiary" />
          ) : null}
        </>
      }
    />
  )

  return (
    <div className="flex min-h-8 items-center gap-2 rounded-lg border-[0.5px] border-components-panel-border-subtle bg-components-panel-on-panel-item-bg py-1.5 pr-1.5 pl-2 shadow-xs">
      <SkillIcon />
      <span className="min-w-0 flex-1 truncate system-sm-medium text-text-primary">{skill.name}</span>
      {versions.length > 0 && !readOnly ? (
        <Popover open={versionMenuOpen} onOpenChange={setVersionMenuOpen}>
          <PopoverTrigger
            render={
              <button
                type="button"
                aria-label={t(($) => $['agentDetail.configure.skills.switchVersion'])}
                className="inline-flex shrink-0"
              >
                {versionBadge}
              </button>
            }
          />
          <PopoverContent
            align="end"
            placement="bottom-end"
            sideOffset={4}
            popupClassName="relative w-[209px] bg-components-panel-bg-blur p-1 backdrop-blur-[5px]"
          >
            <div className="px-3 pt-1 pb-0.5 system-xs-medium-uppercase text-text-tertiary">
              {t(($) => $['agentDetail.configure.skills.switchVersion'])}
            </div>
            <div className="relative max-h-[224px] overflow-y-auto">
              {versions.map((item) => {
                const current = item.package_version_id === skill.packageVersionId
                return (
                  <button
                    key={item.package_version_id}
                    type="button"
                    disabled={current}
                    className={cn(
                      'flex w-full cursor-pointer items-center rounded-lg px-2 py-1 text-left hover:bg-state-base-hover',
                      current && 'cursor-default opacity-30 hover:bg-transparent',
                    )}
                    onClick={() => {
                      onChangeVersion(item.package_version_id)
                      setVersionMenuOpen(false)
                    }}
                  >
                    <span className="flex min-h-5 min-w-0 grow items-center gap-1 px-1">
                      <span className="min-w-0 grow truncate system-sm-medium text-text-secondary">
                        {item.source_version}
                      </span>
                      {current ? (
                        <Badge
                          className="shrink-0"
                          variant="dimm"
                          text={t(($) => $['agentDetail.configure.skills.current'])}
                        />
                      ) : null}
                    </span>
                  </button>
                )
              })}
            </div>
          </PopoverContent>
        </Popover>
      ) : (
        versionBadge
      )}
      {!readOnly ? (
        <button
          type="button"
          aria-label={t(($) => $['agentDetail.configure.skills.remove'], { name: skill.name })}
          onClick={onRemove}
          className="flex size-6 items-center justify-center rounded-md text-text-tertiary hover:bg-state-destructive-hover hover:text-text-destructive"
        >
          <span aria-hidden className="i-ri-delete-bin-line size-4" />
        </button>
      ) : null}
    </div>
  )
}

export function AgentSkills({ agentId }: AgentSkillsProps) {
  const { t } = useTranslation('agentV2')
  const skills = useAtomValue(agentComposerSkillsAtom)
  const upsertAgentSkill = useSetAtom(upsertAgentSkillAtom)
  const removeAgentSkill = useSetAtom(removeAgentSkillAtom)
  const bindingsQuery = useSkillBindings(agentId)
  const bindings = bindingsQuery.data?.data ?? []
  const [menuOpen, setMenuOpen] = useState(false)
  const promptAddCallbackRef = useRef<AgentOrchestrateAddActionOptions['onAdded']>(undefined)
  const skillsTip = t(($) => $['agentDetail.configure.skills.tip'])
  const skillsListId = 'agent-configure-skills-list'
  const installedNames = useMemo(() => {
    const names = new Set<string>()
    for (const skill of skills) {
      names.add(skill.name)
      if (skill.sourceType && skill.sourceRef) names.add(`${skill.sourceType}:${skill.sourceRef}`)
      if (skill.packageVersionId) names.add(skill.packageVersionId)
    }
    return names
  }, [skills])

  const handleOpenInstall = useCallback((options?: AgentOrchestrateAddActionOptions) => {
    promptAddCallbackRef.current = options?.onAdded
    setMenuOpen(true)
  }, [])
  useRegisterAgentOrchestrateAddAction('skills', handleOpenInstall)

  const handlePickBinding = useCallback(
    (binding: SkillBinding) => {
      const skill = skillFromPreferred(binding)
      if (!skill) return
      upsertAgentSkill(skill)
      promptAddCallbackRef.current?.(skill)
      promptAddCallbackRef.current = undefined
      setMenuOpen(false)
    },
    [upsertAgentSkill],
  )

  return (
    <div className="relative">
      <ConfigureSection
        label={t(($) => $['agentDetail.configure.skills.label'])}
        labelId="agent-configure-skills-label"
        panelId={skillsListId}
        tip={<AgentConfigureTipContent type="skills" />}
        tipAriaLabel={skillsTip}
        rootClassName="border-b border-divider-subtle pt-4"
        panelContentClassName="flex flex-col gap-1 pb-4"
        actions={
          <Popover open={menuOpen} onOpenChange={setMenuOpen}>
            <PopoverTrigger
              render={
                <ConfigureSectionAddButton
                  ariaLabel={t(($) => $['agentDetail.configure.skills.add'])}
                  onClick={() => handleOpenInstall()}
                />
              }
            />
            <PopoverContent align="end" className="p-0">
              <AgentSkillAddMenu
                bindings={bindings}
                installedNames={installedNames}
                loading={bindingsQuery.isLoading}
                onPick={handlePickBinding}
              />
            </PopoverContent>
          </Popover>
        }
      >
        {skills.length === 0 ? (
          <ConfigureSectionEmpty
            title={t(($) => $['agentDetail.configure.skills.emptyTitle'])}
            description={t(($) => $['agentDetail.configure.skills.empty'])}
          />
        ) : (
          skills.map((skill) => (
            <AgentSkillRow
              key={skill.id}
              skill={skill}
              binding={findBindingForSkill(skill, bindings)}
              onRemove={() => removeAgentSkill(skill.id)}
              onChangeVersion={(packageVersionId) => {
                const binding = findBindingForSkill(skill, bindings)
                const synced = binding?.synced_versions.find(
                  (item) => item.package_version_id === packageVersionId,
                )
                if (!binding || !synced) return
                upsertAgentSkill(skillFromSynced(binding, synced))
              }}
            />
          ))
        )}
      </ConfigureSection>
    </div>
  )
}
