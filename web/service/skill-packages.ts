/**
 * Agent Skill bindings / workspace packages (stage 2 REST surface).
 *
 * No generated contract yet — hand-written types + `@/service/base`, same pattern as
 * `agent-node-mgmt.ts` / `plugin-catalog.ts`.
 */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import Cookies from 'js-cookie'
// oxlint-disable-next-line no-restricted-imports -- REST surface without generated contract.
import { CSRF_COOKIE_NAME, CSRF_HEADER_NAME, API_PREFIX } from '@/config'
// oxlint-disable-next-line no-restricted-imports -- REST surface without generated contract.
import { del, get } from '@/service/base'

const NAME_SPACE = 'skill-packages'

export type SkillSyncedVersion = {
  source_version: string
  package_version_id: string
  sha256: string
  name: string
  skill_md?: string
}

export type SkillBinding = {
  source_type: string
  source_ref: string
  title: string
  author: string
  description: string
  remote_versions: string[]
  latest_version: string | null
  synced_versions: SkillSyncedVersion[]
  bound_at: string | null
  agent_id: string
}

export type SkillPackageVersion = {
  id: string
  source_type: string
  source_ref: string
  source_version: string
  name: string
  description: string
  sha256: string
  size: number
  warnings: string[]
  created_at: string | null
  skill_md?: string
}

export type UploadAndBindResult = {
  binding: SkillBinding | null
  package_version: SkillPackageVersion
}

export const skillBindingsKey = (agentId: string) => [`${NAME_SPACE}-bindings`, agentId] as const
export const unboundUploadPackagesKey = (agentId: string) =>
  [`${NAME_SPACE}-unbound-upload`, agentId] as const

export function bindingNeedsUpdate(binding: SkillBinding): boolean {
  const latest = binding.latest_version
  if (!latest) return false
  return !binding.synced_versions.some((item) => item.source_version === latest)
}

/** Synced row that matches the binding catalog head, else the newest synced row. */
export function preferredSyncedVersion(binding: SkillBinding): SkillSyncedVersion | undefined {
  if (!binding.synced_versions.length) return undefined
  const matched = binding.latest_version
    ? binding.synced_versions.find((item) => item.source_version === binding.latest_version)
    : undefined
  return matched ?? binding.synced_versions[0]
}

/** Configure badge: installed package id is behind the newest already-synced version. */
export function installedBehindSyncedLatest(
  skill: { packageVersionId?: string; fileKind?: string },
  binding: SkillBinding,
): boolean {
  if (skill.fileKind && skill.fileKind !== 'package') return false
  const preferred = preferredSyncedVersion(binding)
  if (!preferred || !skill.packageVersionId) return false
  return skill.packageVersionId !== preferred.package_version_id
}

async function multipartRequest<T>(url: string, formData: FormData): Promise<T> {
  const fullUrl = url.startsWith('http') ? url : `${API_PREFIX}${url.startsWith('/') ? url : `/${url}`}`
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open('POST', fullUrl)
    xhr.withCredentials = true
    xhr.responseType = 'json'
    xhr.setRequestHeader(CSRF_HEADER_NAME, Cookies.get(CSRF_COOKIE_NAME()) || '')
    xhr.onreadystatechange = () => {
      if (xhr.readyState !== 4) return
      if (xhr.status === 200 || xhr.status === 201) {
        resolve(xhr.response as T)
        return
      }
      const payload = xhr.response
      const message =
        payload && typeof payload === 'object' && typeof payload.message === 'string'
          ? payload.message
          : `Request failed with status ${xhr.status}`
      reject(new Error(message))
    }
    xhr.onerror = () => reject(xhr)
    xhr.send(formData)
  })
}

export const useSkillBindings = (agentId: string) => {
  return useQuery<{ data: SkillBinding[] }>({
    queryKey: skillBindingsKey(agentId),
    queryFn: () => get<{ data: SkillBinding[] }>(`/agent/${encodeURIComponent(agentId)}/skill-bindings`),
    staleTime: 0,
    refetchOnMount: 'always',
  })
}

export const useUnboundUploadPackages = (agentId: string, enabled = true) => {
  return useQuery<{ data: SkillPackageVersion[] }>({
    queryKey: unboundUploadPackagesKey(agentId),
    queryFn: () =>
      get<{ data: SkillPackageVersion[] }>(
        `/workspaces/current/skill-packages?source_type=upload&unbound_for_agent=${encodeURIComponent(agentId)}`,
      ),
    enabled,
    staleTime: 0,
    refetchOnMount: 'always',
  })
}

export const skillPackageKey = (packageVersionId: string) =>
  [`${NAME_SPACE}-package`, packageVersionId] as const

export const useSkillPackage = (packageVersionId: string | null, enabled = true) => {
  return useQuery<SkillPackageVersion>({
    queryKey: skillPackageKey(packageVersionId || ''),
    queryFn: () =>
      get<SkillPackageVersion>(
        `/workspaces/current/skill-packages/versions/${encodeURIComponent(packageVersionId || '')}`,
      ),
    enabled: Boolean(packageVersionId) && enabled,
    staleTime: 60_000,
  })
}

const useInvalidateSkillPackages = (agentId: string) => {
  const queryClient = useQueryClient()
  return () => {
    queryClient.invalidateQueries({ queryKey: skillBindingsKey(agentId) })
    queryClient.invalidateQueries({ queryKey: unboundUploadPackagesKey(agentId) })
  }
}

export const useUploadAndBindSkill = (agentId: string) => {
  const invalidate = useInvalidateSkillPackages(agentId)
  return useMutation({
    mutationKey: [NAME_SPACE, 'upload', agentId],
    mutationFn: async (file: File) => {
      const formData = new FormData()
      formData.append('file', file)
      return multipartRequest<UploadAndBindResult>(
        `/agent/${encodeURIComponent(agentId)}/skill-bindings/upload`,
        formData,
      )
    },
    onSettled: () => invalidate(),
  })
}

export type BindSkillArgs = {
  sourceType: string
  sourceRef: string
  remoteVersions?: string[]
  sourceVersion?: string
  skillName?: string
  title?: string
  author?: string
  description?: string
  file?: File
}

export const useBindSkill = (agentId: string) => {
  const invalidate = useInvalidateSkillPackages(agentId)
  return useMutation({
    mutationKey: [NAME_SPACE, 'bind', agentId],
    mutationFn: async (args: BindSkillArgs) => {
      const formData = new FormData()
      formData.append(
        'payload',
        JSON.stringify({
          source_type: args.sourceType,
          source_ref: args.sourceRef,
          remote_versions: args.remoteVersions ?? [],
          source_version: args.sourceVersion,
          skill_name: args.skillName,
          title: args.title,
          author: args.author,
          description: args.description,
        }),
      )
      if (args.file) formData.append('file', args.file)
      return multipartRequest<SkillBinding>(
        `/agent/${encodeURIComponent(agentId)}/skill-bindings`,
        formData,
      )
    },
    onSettled: () => invalidate(),
  })
}

export type SyncSkillArgs = {
  sourceType: string
  sourceRef: string
  sourceVersion: string
  skillName?: string
  file: File
}

export const useSyncSkill = (agentId: string) => {
  const invalidate = useInvalidateSkillPackages(agentId)
  return useMutation({
    mutationKey: [NAME_SPACE, 'sync', agentId],
    mutationFn: async (args: SyncSkillArgs) => {
      const formData = new FormData()
      formData.append(
        'payload',
        JSON.stringify({ source_version: args.sourceVersion, skill_name: args.skillName }),
      )
      formData.append('file', args.file)
      return multipartRequest<SkillPackageVersion>(
        `/agent/${encodeURIComponent(agentId)}/skill-bindings/${encodeURIComponent(args.sourceType)}/${encodeURIComponent(args.sourceRef)}/sync`,
        formData,
      )
    },
    onSettled: () => invalidate(),
  })
}

export type UnbindSkillArgs = {
  sourceType: string
  sourceRef: string
}

export const useUnbindSkill = (agentId: string) => {
  const invalidate = useInvalidateSkillPackages(agentId)
  return useMutation({
    mutationKey: [NAME_SPACE, 'unbind', agentId],
    mutationFn: ({ sourceType, sourceRef }: UnbindSkillArgs) =>
      del<void>(
        `/agent/${encodeURIComponent(agentId)}/skill-bindings/${encodeURIComponent(sourceType)}/${encodeURIComponent(sourceRef)}`,
      ),
    onSettled: () => invalidate(),
  })
}

export const useDeleteUploadSkillPackage = (agentId: string) => {
  const invalidate = useInvalidateSkillPackages(agentId)
  return useMutation({
    mutationKey: [NAME_SPACE, 'delete-upload', agentId],
    mutationFn: (packageVersionId: string) =>
      del<void>(`/workspaces/current/skill-packages/versions/${encodeURIComponent(packageVersionId)}`),
    onSettled: () => invalidate(),
  })
}
