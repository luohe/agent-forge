'use client'

import { useCallback, useEffect, useMemo, useRef, useState, type RefObject } from 'react'
import { toast } from '@langgenius/dify-ui/toast'
import { Button } from '@langgenius/dify-ui/button'
import {
  Dialog,
  DialogCloseButton,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from '@langgenius/dify-ui/dialog'
import { Popover, PopoverContent, PopoverTrigger } from '@langgenius/dify-ui/popover'
import {
  ScrollAreaContent,
  ScrollAreaRoot,
  ScrollAreaScrollbar,
  ScrollAreaThumb,
  ScrollAreaViewport,
} from '@langgenius/dify-ui/scroll-area'
import { StatusDot } from '@langgenius/dify-ui/status-dot'
import { cn } from '@langgenius/dify-ui/cn'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import Badge from '@/app/components/base/badge'
import { Infotip } from '@/app/components/base/infotip'
import { SearchInput } from '@/app/components/base/search-input'
import { useInfiniteScroll } from '@/features/deployments/shared/hooks/use-infinite-scroll'
import { agentSoulConfigToFormState } from '@/features/agent-v2/agent-composer/conversions'
import {
  bindingNeedsUpdate,
  preferredSyncedVersion,
  useBindSkill,
  useDeleteUploadSkillPackage,
  useSkillBindings,
  useSkillPackage,
  useSyncSkill,
  useUnbindSkill,
  useUnboundUploadPackages,
  useUploadAndBindSkill,
  type SkillBinding,
  type SkillPackageVersion,
} from '@/service/skill-packages'
import {
  listSkillHubSkills,
  listSkillHubVersions,
  orderRemoteVersions,
  prepareSkillHubBind,
  prepareSkillHubSync,
  readSkillMdFromZip,
  skillHubDetailUrl,
  type SkillHubCard,
  type SkillMdPreview,
} from '@/service/skillhub'
import { consoleQuery } from '@/service/client'
import { formatFileSize } from '@/utils/format'
import { AgentDetailSectionSurface } from '../section-surface'

type AgentSkillsPageProps = {
  agentId: string
}

type SourceTab = 'skillhub' | 'mine'

function packageIdsFromSoul(soul: unknown): string[] {
  if (!soul || typeof soul !== 'object') return []
  return agentSoulConfigToFormState(soul as Parameters<typeof agentSoulConfigToFormState>[0]).skills
    .filter((skill) => skill.fileKind === 'package' && !skill.isMissing && skill.packageVersionId)
    .map((skill) => skill.packageVersionId as string)
}

export function AgentSkillsPage({ agentId }: AgentSkillsPageProps) {
  const { t } = useTranslation('agentV2')
  const [sourceTab, setSourceTab] = useState<SourceTab>('skillhub')
  const [query, setQuery] = useState('')
  const [selectedKey, setSelectedKey] = useState<string | null>(null)
  const [hubPage, setHubPage] = useState(1)
  const [hubCards, setHubCards] = useState<SkillHubCard[]>([])
  const [hubHasMore, setHubHasMore] = useState(false)
  const [bindingId, setBindingId] = useState<string | null>(null)
  const [bindFailedId, setBindFailedId] = useState<string | null>(null)
  const [deletingId, setDeletingId] = useState<string | null>(null)
  const [syncingVersion, setSyncingVersion] = useState<string | null>(null)
  const [uploadOpen, setUploadOpen] = useState(false)
  const [uploadFile, setUploadFile] = useState<File | null>(null)
  const [localPreview, setLocalPreview] = useState<SkillPackageVersion | null>(null)
  // Gate SkillHub fetches until after mount so SSR/client first paint stay in sync
  // (proxy needs browser cookies; `typeof window` in `enabled` caused hydration mismatch).
  const [hubClientReady, setHubClientReady] = useState(false)
  const uploadInputRef = useRef<HTMLInputElement>(null)
  const hubCursorRef = useRef<string | null>(null)

  const bindingsQuery = useSkillBindings(agentId)
  const composerQuery = useQuery(
    consoleQuery.agent.byAgentId.composer.get.queryOptions({
      input: { params: { agent_id: agentId } },
    }),
  )
  const installedPackageIds = useMemo(() => {
    const data = composerQuery.data
    return new Set([
      ...packageIdsFromSoul(data?.agent_soul),
      ...packageIdsFromSoul(data?.active_config_snapshot),
    ])
  }, [composerQuery.data])
  const unboundQuery = useUnboundUploadPackages(agentId, sourceTab === 'mine')
  const uploadMutation = useUploadAndBindSkill(agentId)
  const bindMutation = useBindSkill(agentId)
  const syncMutation = useSyncSkill(agentId)
  const unbindMutation = useUnbindSkill(agentId)
  const deletePackageMutation = useDeleteUploadSkillPackage(agentId)
  useEffect(() => {
    setHubClientReady(true)
  }, [])
  const hubQuery = useQuery({
    queryKey: ['skillhub-shop', hubPage, query.trim()],
    queryFn: () =>
      listSkillHubSkills({
        pageNum: hubPage,
        pageSize: 20,
        keyword: query.trim() || undefined,
        cursor: hubPage > 1 ? hubCursorRef.current : null,
      }),
    // Client-only: local SkillHub proxy needs browser SSO cookies; SSR has none.
    enabled: sourceTab === 'skillhub' && hubClientReady,
  })

  useEffect(() => {
    if (!hubQuery.data) return
    hubCursorRef.current = hubQuery.data.nextCursor
    setHubHasMore(hubQuery.data.hasMore)
    setHubCards((current) => {
      if (hubPage === 1) return hubQuery.data.records
      const seen = new Set(current.map((card) => card.skillId))
      return [...current, ...hubQuery.data.records.filter((card) => !seen.has(card.skillId))]
    })
  }, [hubQuery.data, hubPage])

  const bindings = bindingsQuery.data?.data ?? []
  const boundRefs = useMemo(
    () => new Set(bindings.filter((item) => item.source_type === 'skillhub').map((item) => item.source_ref)),
    [bindings],
  )
  const visibleBindings = bindings.filter((binding) => {
    const needle = query.trim().toLowerCase()
    if (!needle) return true
    return `${binding.title} ${binding.author ?? ''}`.toLowerCase().includes(needle)
  })
  const selected = bindings.find((item) => bindingKey(item) === selectedKey) ?? null

  const onSearch = (value: string) => {
    setQuery(value)
    setHubPage(1)
    hubCursorRef.current = null
    setHubHasMore(false)
    setHubCards([])
  }

  const fetchNextHubPage = useCallback(() => {
    if (!hubHasMore || hubQuery.isFetching) return
    setHubPage((page) => page + 1)
  }, [hubHasMore, hubQuery.isFetching])

  const hubFetchingMore = hubPage > 1 && hubQuery.isFetching
  const { rootRef: hubScrollRootRef, sentinelRef: hubLoadMoreRef } = useInfiniteScroll(
    {
      error: hubQuery.error,
      fetchNextPage: fetchNextHubPage,
      hasNextPage: hubHasMore,
      isFetching: hubQuery.isFetching,
      isFetchingNextPage: hubFetchingMore,
      isLoading: (!hubClientReady || hubQuery.isLoading) && hubPage === 1 && hubCards.length === 0,
    },
    {
      enabled: sourceTab === 'skillhub' && hubClientReady && hubCards.length > 0,
      rootMargin: '0px 0px 200px 0px',
    },
  )

  const onUploadZip = async (file: File | undefined) => {
    if (!file) return false
    try {
      await uploadMutation.mutateAsync(file)
      setSourceTab('mine')
      toast.success(t(($) => $['agentDetail.skills.toast.uploaded']))
      return true
    }
    catch (error) {
      toast.error(errorMessage(error, t(($) => $['agentDetail.skills.toast.uploadFailed'])))
      return false
    }
  }

  const onBindHub = async (card: SkillHubCard) => {
    setBindingId(card.skillId)
    setBindFailedId(null)
    try {
      const prepared = await prepareSkillHubBind(card)
      await bindMutation.mutateAsync({
        sourceType: prepared.sourceType,
        sourceRef: prepared.sourceRef,
        remoteVersions: prepared.remoteVersions,
        sourceVersion: prepared.sourceVersion,
        skillName: prepared.skillName,
        title: prepared.title,
        author: prepared.author,
        description: prepared.description,
        file: prepared.file,
      })
      toast.success(t(($) => $['agentDetail.skills.toast.bound']))
    }
    catch (error) {
      setBindFailedId(card.skillId)
      toast.error(errorMessage(error, t(($) => $['agentDetail.skills.toast.bindFailed'])))
    }
    finally {
      setBindingId(null)
    }
  }

  const onSyncVersion = async (version: string) => {
    if (!selected || selected.source_type !== 'skillhub') return
    setSyncingVersion(version)
    try {
      const prepared = await prepareSkillHubSync({ skillId: selected.source_ref, version })
      await syncMutation.mutateAsync({
        sourceType: selected.source_type,
        sourceRef: selected.source_ref,
        sourceVersion: prepared.sourceVersion,
        skillName: prepared.skillName,
        file: prepared.file,
      })
      toast.success(t(($) => $['agentDetail.skills.toast.synced']))
    }
    catch (error) {
      toast.error(errorMessage(error, t(($) => $['agentDetail.skills.toast.syncFailed'])))
    }
    finally {
      setSyncingVersion(null)
    }
  }

  const onUnbind = async (binding: SkillBinding) => {
    try {
      await unbindMutation.mutateAsync({
        sourceType: binding.source_type,
        sourceRef: binding.source_ref,
      })
      if (selectedKey === bindingKey(binding)) setSelectedKey(null)
      toast.success(t(($) => $['agentDetail.skills.toast.unbound']))
    }
    catch (error) {
      toast.error(errorMessage(error, t(($) => $['agentDetail.skills.toast.unbindFailed'])))
    }
  }

  const onBindUnboundPackage = async (pkg: SkillPackageVersion) => {
    setBindingId(pkg.id)
    setBindFailedId(null)
    try {
      await bindMutation.mutateAsync({
        sourceType: pkg.source_type,
        sourceRef: pkg.source_ref,
        remoteVersions: pkg.source_version ? [pkg.source_version] : [],
        title: pkg.name,
        description: pkg.description,
      })
      setLocalPreview(null)
      toast.success(t(($) => $['agentDetail.skills.toast.bound']))
    }
    catch (error) {
      setBindFailedId(pkg.id)
      toast.error(errorMessage(error, t(($) => $['agentDetail.skills.toast.bindFailed'])))
    }
    finally {
      setBindingId(null)
    }
  }

  const onDeletePackage = async (pkg: SkillPackageVersion) => {
    setDeletingId(pkg.id)
    try {
      await deletePackageMutation.mutateAsync(pkg.id)
      if (localPreview?.id === pkg.id) setLocalPreview(null)
      toast.success(t(($) => $['agentDetail.skills.toast.deleted']))
    }
    catch (error) {
      toast.error(errorMessage(error, t(($) => $['agentDetail.skills.toast.deleteFailed'])))
    }
    finally {
      setDeletingId(null)
    }
  }

  const catalogKey = selected
    ? `${selected.source_type}:${selected.source_ref}:${selected.remote_versions.join('|')}`
    : ''
  const refreshedCatalog = useRef<string | null>(null)
  useEffect(() => {
    if (!selected || selected.source_type !== 'skillhub' || !catalogKey) return
    if (refreshedCatalog.current === catalogKey) return
    const binding = selected
    let cancelled = false
    refreshedCatalog.current = catalogKey
    void (async () => {
      try {
        const versions = await listSkillHubVersions(binding.source_ref)
        if (cancelled || versions.length === 0) return
        const ordered = orderRemoteVersions(versions, binding.latest_version || versions[0]?.version || '')
        if (!ordered.length || ordered.join('|') === binding.remote_versions.join('|')) return
        await bindMutation.mutateAsync({
          sourceType: binding.source_type,
          sourceRef: binding.source_ref,
          remoteVersions: ordered,
          title: binding.title,
          author: binding.author || undefined,
          description: binding.description,
        })
      }
      catch {
        if (!cancelled) refreshedCatalog.current = null
      }
    })()
    return () => {
      cancelled = true
    }
  }, [bindMutation, catalogKey, selected])

  const hubVisible = hubCards.filter((card) => {
    if (boundRefs.has(card.skillId)) return false
    const needle = query.trim().toLowerCase()
    if (!needle) return true
    return `${card.title} ${card.author}`.toLowerCase().includes(needle)
  })

  return (
    <AgentDetailSectionSurface label={t(($) => $['agentDetail.sections.skills'])}>
      <header className="flex h-15.5 shrink-0 flex-col justify-center px-6 pt-3 pb-2">
        <h2 className="system-xl-semibold text-text-primary">
          {t(($) => $['agentDetail.skills.title'])}
        </h2>
        <p className="mt-1 system-xs-regular text-text-tertiary">
          {t(($) => $['agentDetail.skills.description'])}
        </p>
      </header>

      <ScrollAreaRoot className="relative min-h-0 flex-1 overflow-hidden border-t border-divider-subtle">
        <ScrollAreaViewport ref={hubScrollRootRef} className="overscroll-contain">
          <ScrollAreaContent>
        <div className="flex flex-col gap-6 p-6">
          <section className="flex flex-col gap-3">
            <div>
              <h3 className="system-sm-semibold text-text-secondary">
                {t(($) => $['agentDetail.skills.tabs.bound'])}
              </h3>
              <p className="mt-1 system-xs-regular text-text-tertiary">
                {t(($) => $['agentDetail.skills.bound.hint'])}
              </p>
            </div>
            <BoundSkillsGrid
              bindings={visibleBindings}
              loading={bindingsQuery.isLoading}
              installedPackageIds={installedPackageIds}
              unbinding={unbindMutation.isPending}
              onOpen={setSelectedKey}
              onUnbind={(binding) => void onUnbind(binding)}
              emptyLabel={t(($) => $['agentDetail.skills.empty.bound'])}
            />
          </section>

          <section className="flex flex-col gap-3">
            <div>
              <h3 className="system-sm-semibold text-text-secondary">
                {t(($) => $['agentDetail.skills.sidebar.source'])}
              </h3>
              <p className="mt-1 system-xs-regular text-text-tertiary">
                {t(($) => $['agentDetail.skills.source.hint'])}
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-3">
              <div className="inline-flex rounded-lg border-[0.5px] border-components-panel-border bg-components-panel-bg p-0.5">
                {(['skillhub', 'mine'] as const).map((key) => (
                  <button
                    key={key}
                    type="button"
                    onClick={() => setSourceTab(key)}
                    className={cn(
                      'rounded-md px-3 py-1.5 system-sm-medium transition-colors',
                      sourceTab === key
                        ? 'bg-components-panel-on-panel-item-bg text-text-primary shadow-xs'
                        : 'text-text-tertiary hover:text-text-secondary',
                    )}
                  >
                    {t(($) => key === 'skillhub'
                      ? $['agentDetail.skills.tabs.skillhub']
                      : $['agentDetail.skills.tabs.mine'])}
                  </button>
                ))}
              </div>
              <SearchInput
                className="ml-auto h-8 w-56 min-w-0 shrink"
                placeholder={t(($) => $['agentDetail.skills.searchPlaceholder'])}
                value={query}
                onValueChange={onSearch}
              />
              {sourceTab === 'mine' ? (
                <Button variant="primary" size="medium" className="shrink-0 gap-0.5" onClick={() => setUploadOpen(true)}>
                  <span aria-hidden className="i-ri-add-line size-4" />
                  {t(($) => $['agentDetail.skills.upload.title'])}
                </Button>
              ) : null}
            </div>

            {sourceTab === 'skillhub' ? (
              <SkillHubGrid
                cards={hubVisible}
                loading={(!hubClientReady || hubQuery.isLoading) && hubPage === 1 && hubCards.length === 0}
                error={hubQuery.error}
                bindingId={bindingId}
                bindFailedId={bindFailedId}
                hasMore={hubHasMore}
                loadingMore={hubFetchingMore}
                loadMoreRef={hubLoadMoreRef}
                onBind={(card) => void onBindHub(card)}
                emptyLabel={t(($) => $['agentDetail.skills.empty.skillhub'])}
              />
            ) : (
              <MineSkillsGrid
                packages={(unboundQuery.data?.data ?? []).filter((pkg) => {
                  const needle = query.trim().toLowerCase()
                  if (!needle) return true
                  return `${pkg.name} ${pkg.description}`.toLowerCase().includes(needle)
                })}
                loading={unboundQuery.isLoading}
                bindingId={bindingId}
                bindFailedId={bindFailedId}
                deletingId={deletingId}
                onOpen={setLocalPreview}
                onBind={(pkg) => void onBindUnboundPackage(pkg)}
                onDelete={(pkg) => void onDeletePackage(pkg)}
                emptyLabel={t(($) => $['agentDetail.skills.empty.mine'])}
              />
            )}
          </section>
        </div>
          </ScrollAreaContent>
        </ScrollAreaViewport>
        <ScrollAreaScrollbar>
          <ScrollAreaThumb />
        </ScrollAreaScrollbar>
      </ScrollAreaRoot>

      {selected ? (
        <BoundDrawer
          binding={selected}
          installed={selected.synced_versions.some((item) => installedPackageIds.has(item.package_version_id))}
          syncingVersion={syncingVersion}
          unbinding={unbindMutation.isPending}
          onSync={(version) => void onSyncVersion(version)}
          onUnbind={() => void onUnbind(selected)}
          onClose={() => setSelectedKey(null)}
        />
      ) : null}

      <UploadSkillDialog
        open={uploadOpen}
        file={uploadFile}
        uploading={uploadMutation.isPending}
        inputRef={uploadInputRef}
        onOpenChange={(open) => {
          setUploadOpen(open)
          if (!open) setUploadFile(null)
        }}
        onFile={setUploadFile}
        onConfirm={() => {
          if (!uploadFile) return
          void onUploadZip(uploadFile).then((uploaded) => {
            if (!uploaded) return
            setUploadOpen(false)
            setUploadFile(null)
          })
        }}
      />

      {localPreview ? (
        <LocalPackageDrawer
          pkg={localPreview}
          bindingBusy={bindingId === localPreview.id}
          bindFailed={bindFailedId === localPreview.id}
          deleting={deletingId === localPreview.id}
          onBind={() => void onBindUnboundPackage(localPreview)}
          onDelete={() => void onDeletePackage(localPreview)}
          onClose={() => setLocalPreview(null)}
        />
      ) : null}
    </AgentDetailSectionSurface>
  )
}

function bindingKey(binding: Pick<SkillBinding, 'source_type' | 'source_ref'>) {
  return `${binding.source_type}:${binding.source_ref}`
}

function errorMessage(error: unknown, fallback: string) {
  return error instanceof Error && error.message ? error.message : fallback
}

function markOf(title: string) {
  const palette = ['#155eef', '#079455', '#6938ef', '#dc6803', '#d92d20', '#3538cd', '#026aa2']
  let hash = 0
  for (const char of title) hash = (hash + char.charCodeAt(0)) % palette.length
  const text = title.trim().slice(0, 2) || 'S'
  return { text, color: palette[hash] ?? palette[0] }
}

function SkillMark({ title }: { title: string }) {
  const mark = markOf(title)
  return (
    <span
      className="flex size-10 shrink-0 items-center justify-center rounded-lg text-[12px] font-medium text-white"
      style={{ background: mark.color }}
    >
      {mark.text}
    </span>
  )
}

function VersionPill({ version, behind }: { version: string; behind: boolean }) {
  return (
    <Badge
      className="shrink-0"
      uppercase={false}
      hasRedCornerMark={behind}
      text={version}
    />
  )
}

function BoundSkillsGrid({
  bindings,
  loading,
  installedPackageIds,
  unbinding,
  onOpen,
  onUnbind,
  emptyLabel,
}: {
  bindings: SkillBinding[]
  loading: boolean
  installedPackageIds: Set<string>
  unbinding: boolean
  onOpen: (key: string) => void
  onUnbind: (binding: SkillBinding) => void
  emptyLabel: string
}) {
  const { t } = useTranslation('agentV2')
  if (loading) return <p className="system-xs-regular text-text-tertiary">{t(($) => $['agentDetail.configure.skills.loading'])}</p>
  if (bindings.length === 0) return <EmptyState label={emptyLabel} />

  return (
    <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3">
      {bindings.map((binding) => {
        const key = bindingKey(binding)
        const installed = binding.synced_versions.some((item) => installedPackageIds.has(item.package_version_id))
        const source = binding.source_type === 'skillhub'
          ? 'SkillHub'
          : t(($) => $['agentDetail.skills.source.local'])
        return (
          <div
            key={key}
            role="button"
            tabIndex={0}
            onClick={() => onOpen(key)}
            onKeyDown={(event) => {
              if (event.key === 'Enter' || event.key === ' ') {
                event.preventDefault()
                onOpen(key)
              }
            }}
            className="flex cursor-pointer flex-col rounded-xl border-[0.5px] border-components-panel-border bg-components-panel-bg-alt p-4 text-left"
          >
            <div className="flex gap-3">
              <SkillMark title={binding.title} />
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="truncate system-md-semibold text-text-primary">{binding.title}</span>
                  <VersionPill
                    version={binding.latest_version || '—'}
                    behind={bindingNeedsUpdate(binding)}
                  />
                  {installed ? (
                    <span className="inline-flex h-6 items-center gap-1.5 rounded-md border-[0.5px] border-transparent bg-state-success-hover px-2 system-xs-medium whitespace-nowrap text-text-success">
                      <StatusDot status="success" size="small" aria-hidden="true" />
                      {t(($) => $['agentDetail.skills.actions.installed'])}
                    </span>
                  ) : null}
                </div>
                <p className="mt-1 line-clamp-2 system-xs-regular text-text-tertiary">
                  {binding.description || '—'}
                </p>
              </div>
            </div>
            <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-dashed border-divider-deep pt-3 system-xs-regular text-text-tertiary">
              <span className="min-w-0 flex-1 truncate">{binding.author || source}</span>
              <span className="shrink-0">{source}</span>
              {!installed ? (
                <Button
                  variant="secondary"
                  tone="destructive"
                  size="small"
                  disabled={unbinding}
                  onClick={(event) => {
                    event.stopPropagation()
                    onUnbind(binding)
                  }}
                >
                  {t(($) => $['agentDetail.skills.actions.unbind'])}
                </Button>
              ) : null}
            </div>
          </div>
        )
      })}
    </div>
  )
}

function SourceCard({
  title,
  author,
  description,
  corner,
  latest,
  busy,
  failed,
  deleting,
  onOpen,
  onBind,
  onDelete,
}: {
  title: string
  author: string
  description: string
  corner: string
  latest: string
  busy: boolean
  failed: boolean
  deleting?: boolean
  onOpen: () => void
  onBind: () => void
  onDelete?: () => void
}) {
  const { t } = useTranslation('agentV2')
  return (
    <div
      role="button"
      tabIndex={0}
      onClick={onOpen}
      onKeyDown={(event) => {
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault()
          onOpen()
        }
      }}
      className="relative flex cursor-pointer flex-col rounded-xl border-[0.5px] border-components-panel-border bg-components-panel-bg-alt p-4 text-left"
    >
      <span className="absolute top-0 right-0 rounded-tr-xl rounded-bl-lg border-b border-l border-components-panel-border bg-components-panel-bg px-2 py-0.5 system-2xs-medium text-text-tertiary">
        {corner}
      </span>
      <div className="flex gap-3 pr-16">
        <SkillMark title={title} />
        <div className="min-w-0">
          <div className="truncate system-md-semibold text-text-primary">{title}</div>
          <div className="truncate system-xs-regular text-text-tertiary">{author}</div>
        </div>
      </div>
      <p className="mt-3 line-clamp-2 min-h-8 flex-1 system-xs-regular text-text-tertiary">{description || '—'}</p>
      <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-dashed border-divider-deep pt-3">
        <span className="min-w-0 flex-1 system-xs-regular text-text-tertiary">
          {t(($) => $['agentDetail.skills.source.latest'], { version: latest || '—' })}
        </span>
        {onDelete ? (
          <Button
            size="small"
            variant="secondary"
            tone="destructive"
            disabled={busy || deleting}
            loading={deleting}
            onClick={(event) => {
              event.stopPropagation()
              onDelete()
            }}
          >
            {t(($) => $['agentDetail.skills.actions.delete'])}
          </Button>
        ) : null}
        {busy ? (
          <span className="inline-flex items-center gap-1.5 system-xs-regular text-text-tertiary">
            <span aria-hidden className="i-ri-loader-4-line size-3.5 animate-spin text-text-accent" />
            {t(($) => $['agentDetail.skills.actions.binding'])}
          </span>
        ) : (
          <Button
            size="small"
            variant="primary"
            disabled={deleting}
            onClick={(event) => {
              event.stopPropagation()
              onBind()
            }}
          >
            {failed
              ? t(($) => $['agentDetail.skills.actions.retry'])
              : t(($) => $['agentDetail.skills.actions.bind'])}
          </Button>
        )}
      </div>
    </div>
  )
}

function SkillHubGrid({
  cards,
  loading,
  error,
  bindingId,
  bindFailedId,
  hasMore,
  loadingMore,
  loadMoreRef,
  onBind,
  emptyLabel,
}: {
  cards: SkillHubCard[]
  loading: boolean
  error: unknown
  bindingId: string | null
  bindFailedId: string | null
  hasMore: boolean
  loadingMore: boolean
  loadMoreRef: (node: HTMLDivElement | null) => void
  onBind: (card: SkillHubCard) => void
  emptyLabel: string
}) {
  const { t } = useTranslation('agentV2')
  if (loading) return <p className="system-xs-regular text-text-tertiary">{t(($) => $['agentDetail.configure.skills.loading'])}</p>
  if (error) return <EmptyState label={errorMessage(error, t(($) => $['agentDetail.skills.toast.bindFailed']))} />
  if (cards.length === 0 && !hasMore) return <EmptyState label={emptyLabel} />

  return (
    <div className="flex flex-col gap-3">
      {cards.length > 0 ? (
        <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3">
          {cards.map((card) => (
            <SourceCard
              key={card.skillId}
              title={card.title}
              author={card.author}
              description={card.description}
              corner="SkillHub"
              latest={card.latestVersion}
              busy={bindingId === card.skillId}
              failed={bindFailedId === card.skillId}
              onOpen={() => window.open(card.detailUrl || skillHubDetailUrl(card.skillId), '_blank', 'noopener,noreferrer')}
              onBind={() => onBind(card)}
            />
          ))}
        </div>
      ) : null}
      {hasMore ? (
        <div
          ref={loadMoreRef}
          className="flex min-h-10 items-center justify-center gap-1.5 py-2 system-xs-regular text-text-tertiary"
          aria-busy={loadingMore}
        >
          <span aria-hidden className="i-ri-loader-4-line size-3.5 animate-spin text-text-accent" />
          {t(($) => $['agentDetail.skills.skillhub.loadMore'])}
        </div>
      ) : null}
    </div>
  )
}

function MineSkillsGrid({
  packages,
  loading,
  bindingId,
  bindFailedId,
  deletingId,
  onOpen,
  onBind,
  onDelete,
  emptyLabel,
}: {
  packages: SkillPackageVersion[]
  loading: boolean
  bindingId: string | null
  bindFailedId: string | null
  deletingId: string | null
  onOpen: (pkg: SkillPackageVersion) => void
  onBind: (pkg: SkillPackageVersion) => void
  onDelete: (pkg: SkillPackageVersion) => void
  emptyLabel: string
}) {
  const { t } = useTranslation('agentV2')
  if (loading) return <p className="system-xs-regular text-text-tertiary">{t(($) => $['agentDetail.configure.skills.loading'])}</p>
  if (packages.length === 0) return <EmptyState label={emptyLabel} />
  return (
    <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3">
      {packages.map((pkg) => (
        <SourceCard
          key={pkg.id}
          title={pkg.name}
          author={t(($) => $['agentDetail.skills.source.local'])}
          description={pkg.description}
          corner={t(($) => $['agentDetail.skills.source.local'])}
          latest={pkg.source_version}
          busy={bindingId === pkg.id}
          failed={bindFailedId === pkg.id}
          deleting={deletingId === pkg.id}
          onOpen={() => onOpen(pkg)}
          onBind={() => onBind(pkg)}
          onDelete={() => onDelete(pkg)}
        />
      ))}
    </div>
  )
}

function LocalPackageDrawer({
  pkg,
  bindingBusy,
  bindFailed,
  deleting,
  onBind,
  onDelete,
  onClose,
}: {
  pkg: SkillPackageVersion
  bindingBusy: boolean
  bindFailed: boolean
  deleting: boolean
  onBind: () => void
  onDelete: () => void
  onClose: () => void
}) {
  const { t } = useTranslation('agentV2')
  const { t: tCommon } = useTranslation('common')
  const detailQuery = useSkillPackage(pkg.id)
  const detail = detailQuery.data ?? pkg
  const skillMd = detail.skill_md || ''
  return (
    <div className="fixed inset-0 z-50 bg-background-overlay" onClick={onClose}>
      <aside
        role="dialog"
        aria-label={detail.name}
        className="absolute inset-y-0 right-0 flex w-[400px] max-w-full flex-col border-l-[0.5px] border-components-panel-border bg-components-panel-bg shadow-xl shadow-shadow-shadow-5"
        onClick={(event) => event.stopPropagation()}
      >
        <div className="relative flex items-start gap-3 border-b border-divider-subtle px-6 pt-6 pr-14 pb-3">
          <SkillMark title={detail.name} />
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-2">
              <h3 className="truncate system-md-semibold text-text-primary">{detail.name}</h3>
              {detail.source_version ? (
                <VersionPill version={detail.source_version} behind={false} />
              ) : null}
            </div>
            <p className="mt-1 system-xs-regular text-text-tertiary">
              {t(($) => $['agentDetail.skills.source.local'])}
            </p>
          </div>
          <button
            type="button"
            aria-label={tCommon(($) => $['operation.cancel'])}
            onClick={onClose}
            className="absolute top-5 right-5 flex size-8 items-center justify-center rounded-lg text-text-tertiary hover:bg-state-base-hover hover:text-text-secondary"
          >
            <span aria-hidden className="i-ri-close-line size-4" />
          </button>
        </div>
        <div className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto px-6 py-4">
          <div>
            <div className="mb-1 system-sm-medium text-text-secondary">{t(($) => $['agentDetail.skills.sidebar.intro'])}</div>
            <p className="system-sm-regular leading-5 text-text-secondary">
              {detail.description || '—'}
            </p>
          </div>
          <div className="flex min-h-0 flex-1 flex-col">
            <div className="mb-1 system-sm-medium text-text-secondary">SKILL.md</div>
            <pre className="min-h-24 flex-1 overflow-auto whitespace-pre-wrap rounded-xl border-[0.5px] border-components-panel-border bg-components-panel-bg-alt p-3 system-xs-regular text-text-secondary">
              {detailQuery.isLoading && !skillMd
                ? t(($) => $['agentDetail.configure.skills.loading'])
                : skillMd || t(($) => $['agentDetail.skills.source.noExternal'])}
            </pre>
          </div>
        </div>
        <div className="flex shrink-0 justify-end gap-2 border-t border-divider-subtle px-6 py-4">
          <Button
            size="medium"
            variant="secondary"
            tone="destructive"
            className="mr-auto"
            loading={deleting}
            disabled={bindingBusy || deleting}
            onClick={onDelete}
          >
            {t(($) => $['agentDetail.skills.actions.delete'])}
          </Button>
          <Button size="medium" disabled={bindingBusy || deleting} onClick={onClose}>
            {tCommon(($) => $['operation.cancel'])}
          </Button>
          <Button size="medium" variant="primary" loading={bindingBusy} disabled={deleting} onClick={onBind}>
            {bindFailed
              ? t(($) => $['agentDetail.skills.actions.retry'])
              : t(($) => $['agentDetail.skills.actions.bind'])}
          </Button>
        </div>
      </aside>
    </div>
  )
}

function BoundDrawer({
  binding,
  installed,
  syncingVersion,
  unbinding,
  onSync,
  onUnbind,
  onClose,
}: {
  binding: SkillBinding
  installed: boolean
  syncingVersion: string | null
  unbinding: boolean
  onSync: (version: string) => void
  onUnbind: () => void
  onClose: () => void
}) {
  const { t } = useTranslation('agentV2')
  const { t: tCommon } = useTranslation('common')
  const preferred = preferredSyncedVersion(binding)
  const syncedLabels = new Set(binding.synced_versions.map((item) => item.source_version))
  const versions = binding.remote_versions.length
    ? binding.remote_versions
    : binding.synced_versions.map((item) => item.source_version)
  const sourceLine = binding.source_type === 'skillhub'
    ? `SkillHub${binding.author ? ` · ${binding.author}` : ''}`
    : t(($) => $['agentDetail.skills.tabs.mine'])

  return (
    <div className="fixed inset-0 z-50 bg-background-overlay" onClick={onClose}>
      <aside
        role="dialog"
        aria-label={binding.title}
        className="absolute inset-y-0 right-0 flex w-[400px] max-w-full flex-col border-l-[0.5px] border-components-panel-border bg-components-panel-bg shadow-xl shadow-shadow-shadow-5"
        onClick={(event) => event.stopPropagation()}
      >
        <div className="relative flex items-start gap-3 border-b border-divider-subtle px-6 pt-6 pr-14 pb-3">
          <SkillMark title={binding.title} />
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-2">
              <h3 className="truncate system-md-semibold text-text-primary">{binding.title}</h3>
              <VersionMenu
                label={binding.latest_version || '—'}
                behind={bindingNeedsUpdate(binding)}
                versions={versions}
                latest={binding.latest_version}
                syncedLabels={syncedLabels}
                syncingVersion={syncingVersion}
                canSync={binding.source_type === 'skillhub'}
                onSync={onSync}
              />
            </div>
            <p className="mt-1 system-xs-regular text-text-tertiary">{sourceLine}</p>
          </div>
          <button
            type="button"
            aria-label={tCommon(($) => $['operation.cancel'])}
            onClick={onClose}
            className="absolute top-5 right-5 flex size-8 items-center justify-center rounded-lg text-text-tertiary hover:bg-state-base-hover hover:text-text-secondary"
          >
            <span aria-hidden className="i-ri-close-line size-4" />
          </button>
        </div>
        <div className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto px-6 py-4">
          <div>
            <div className="mb-1 system-sm-medium text-text-secondary">{t(($) => $['agentDetail.skills.sidebar.intro'])}</div>
            <p className="system-sm-regular leading-5 text-text-secondary">{binding.description || '—'}</p>
          </div>
          <div className="flex min-h-0 flex-1 flex-col">
            <div className="mb-1 system-sm-medium text-text-secondary">SKILL.md</div>
            <pre className="min-h-24 flex-1 overflow-auto whitespace-pre-wrap rounded-xl border-[0.5px] border-components-panel-border bg-components-panel-bg-alt p-3 system-xs-regular text-text-secondary">
              {preferred?.skill_md || t(($) => $['agentDetail.skills.sidebar.updateHint'])}
            </pre>
          </div>
        </div>
        <div className="flex shrink-0 justify-end gap-2 border-t border-divider-subtle px-6 py-4">
          {installed ? (
            <p className="mr-auto self-center system-xs-regular text-text-tertiary">
              {t(($) => $['agentDetail.skills.sidebar.installedHint'])}
            </p>
          ) : (
            <Button variant="secondary" tone="destructive" size="medium" loading={unbinding} onClick={onUnbind}>
              {t(($) => $['agentDetail.skills.actions.unbind'])}
            </Button>
          )}
          <Button size="medium" onClick={onClose}>
            {tCommon(($) => $['operation.cancel'])}
          </Button>
        </div>
      </aside>
    </div>
  )
}

function VersionMenu({
  label,
  behind,
  versions,
  latest,
  syncedLabels,
  syncingVersion,
  canSync,
  onSync,
}: {
  label: string
  behind: boolean
  versions: string[]
  latest: string | null
  syncedLabels: Set<string>
  syncingVersion: string | null
  canSync: boolean
  onSync: (version: string) => void
}) {
  const { t } = useTranslation('agentV2')
  const [open, setOpen] = useState(false)
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger
        render={
          <button type="button" className="inline-flex shrink-0">
            <Badge
              className={cn('flex hover:bg-state-base-hover', open && 'bg-state-base-hover')}
              uppercase={false}
              hasRedCornerMark={behind}
              text={
                <>
                  <div>{label}</div>
                  <span aria-hidden className="ml-1 i-ri-arrow-left-right-line size-3 text-text-tertiary" />
                </>
              }
            />
          </button>
        }
      />
      <PopoverContent
        align="start"
        placement="bottom-start"
        sideOffset={4}
        popupClassName="relative w-[209px] bg-components-panel-bg-blur p-1 backdrop-blur-[5px]"
      >
        <div className="px-3 pt-1 pb-0.5 system-xs-medium-uppercase text-text-tertiary">
          {t(($) => $['agentDetail.skills.sidebar.versions'])}
        </div>
        <div className="relative max-h-[224px] overflow-y-auto">
          {versions.map((version) => {
            const synced = syncedLabels.has(version)
            const spinning = syncingVersion === version
            const disabled = synced || spinning || syncingVersion !== null || !canSync
            return (
              <button
                key={version}
                type="button"
                disabled={disabled}
                className={cn(
                  'flex w-full cursor-pointer items-center rounded-lg px-2 py-1 text-left hover:bg-state-base-hover',
                  disabled && 'cursor-default opacity-30 hover:bg-transparent',
                )}
                onClick={() => {
                  onSync(version)
                  setOpen(false)
                }}
              >
                <span className="flex min-h-5 min-w-0 grow items-center gap-1 px-1">
                  <span className="min-w-0 grow truncate system-sm-medium text-text-secondary">
                    {version}
                  </span>
                  {synced ? (
                    <Badge
                      className="shrink-0"
                      variant="dimm"
                      text={t(($) => $['agentDetail.skills.sidebar.synced'])}
                    />
                  ) : null}
                  {version === latest && !synced ? (
                    <Badge
                      className="shrink-0"
                      variant="dimm"
                      text={t(($) => $['agentDetail.configure.skills.latest'])}
                    />
                  ) : null}
                  {!synced ? (
                    <span className="shrink-0 system-xs-regular text-text-accent">
                      {spinning
                        ? t(($) => $['agentDetail.skills.sidebar.syncing'])
                        : t(($) => $['agentDetail.skills.sidebar.sync'])}
                    </span>
                  ) : null}
                </span>
              </button>
            )
          })}
        </div>
      </PopoverContent>
    </Popover>
  )
}

function UploadSkillDialog({
  open,
  file,
  uploading,
  inputRef,
  onOpenChange,
  onFile,
  onConfirm,
}: {
  open: boolean
  file: File | null
  uploading: boolean
  inputRef: RefObject<HTMLInputElement | null>
  onOpenChange: (open: boolean) => void
  onFile: (file: File | null) => void
  onConfirm: () => void
}) {
  const { t } = useTranslation('agentV2')
  const { t: tCommon } = useTranslation('common')
  const [preview, setPreview] = useState<SkillMdPreview | null>(null)
  const [parseError, setParseError] = useState<string | null>(null)
  const [parsing, setParsing] = useState(false)
  const [dragging, setDragging] = useState(false)

  useEffect(() => {
    let cancelled = false
    if (!file) {
      setPreview(null)
      setParseError(null)
      setParsing(false)
      return
    }
    setParsing(true)
    setParseError(null)
    void file.arrayBuffer()
      .then(buffer => readSkillMdFromZip(new Uint8Array(buffer)))
      .then((next) => {
        if (cancelled) return
        setPreview(next)
        if (!next.version)
          setParseError(t(($) => $['agentDetail.skills.upload.versionRequired']))
        else
          setParseError(null)
      })
      .catch((error) => {
        if (cancelled) return
        setPreview(null)
        setParseError(errorMessage(error, t(($) => $['agentDetail.skills.upload.parseFailed'])))
      })
      .finally(() => {
        if (!cancelled) setParsing(false)
      })
    return () => {
      cancelled = true
    }
  }, [file, t])

  const canSubmit = Boolean(file && preview?.name && preview.version && !parseError && !parsing && !uploading)

  return (
    <Dialog
      open={open}
      onOpenChange={(nextOpen) => {
        if (!nextOpen && !uploading) onOpenChange(false)
      }}
    >
      <DialogContent className="flex max-h-[calc(100dvh-2rem)] w-130 max-w-[calc(100vw-2rem)] flex-col overflow-hidden! p-0!">
        <DialogCloseButton className="top-5 right-5" disabled={uploading} />
        <div className="shrink-0 pt-6 pr-14 pb-3 pl-6">
          <div className="flex items-center gap-0.5">
            <DialogTitle className="system-md-semibold text-text-primary">
              {t(($) => $['agentDetail.skills.upload.title'])}
            </DialogTitle>
            <Infotip
              aria-label={t(($) => $['agentDetail.skills.upload.hint'])}
              className="size-3.5"
              popupClassName="max-w-64"
            >
              {t(($) => $['agentDetail.skills.upload.hint'])}
            </Infotip>
          </div>
          <DialogDescription className="sr-only">
            {t(($) => $['agentDetail.skills.upload.hint'])}
          </DialogDescription>
        </div>
        <div className="flex min-h-0 flex-1 flex-col gap-3.5 overflow-y-auto px-6 pb-2">
          <button
            type="button"
            className={cn(
              'flex w-full flex-col items-center gap-1.5 rounded-xl border border-dashed border-divider-deep px-4 py-[18px] system-sm-regular text-text-tertiary transition-colors hover:bg-state-base-hover',
              dragging && 'border-text-accent bg-state-base-hover',
            )}
            onDragOver={(event) => {
              event.preventDefault()
              setDragging(true)
            }}
            onDragLeave={() => setDragging(false)}
            onDrop={(event) => {
              event.preventDefault()
              setDragging(false)
              onFile(event.dataTransfer.files?.[0] ?? null)
            }}
            onClick={() => inputRef.current?.click()}
          >
            <span aria-hidden className="i-ri-upload-2-line size-5 text-text-quaternary" />
            <span>{t(($) => $['agentDetail.skills.upload.drop'])}</span>
          </button>
          <input
            ref={inputRef}
            type="file"
            accept=".zip,application/zip"
            className="hidden"
            onChange={(event) => {
              onFile(event.target.files?.[0] ?? null)
              event.target.value = ''
            }}
          />
          {file ? (
            <div className="flex items-center justify-between gap-2 system-xs-regular text-text-quaternary">
              <span className="truncate font-mono text-text-secondary">{file.name}</span>
              <span className="shrink-0">{formatFileSize(file.size)}</span>
            </div>
          ) : null}
          <div>
            <div className="mb-1 system-xs-regular text-text-secondary">
              {t(($) => $['agentDetail.skills.upload.previewTitle'])}
            </div>
            <div className="flex flex-col gap-1.5 rounded-lg border-[0.5px] border-components-panel-border bg-components-panel-bg-alt px-3 py-2.5">
              {parsing ? (
                <span className="system-xs-regular text-text-quaternary">
                  {t(($) => $['agentDetail.skills.upload.parsing'])}
                </span>
              ) : preview ? (
                <>
                  <UploadPreviewRow label={t(($) => $['agentDetail.skills.upload.previewName'])} value={preview.name} mono />
                  <UploadPreviewRow
                    label={t(($) => $['agentDetail.skills.upload.previewVersion'])}
                    value={preview.version || '—'}
                  />
                  <UploadPreviewRow
                    label={t(($) => $['agentDetail.skills.upload.previewDescription'])}
                    value={preview.description || '—'}
                  />
                </>
              ) : (
                <span className="system-xs-regular text-text-quaternary">
                  {t(($) => $['agentDetail.skills.upload.previewEmpty'])}
                </span>
              )}
            </div>
          </div>
          {parseError ? (
            <p className="min-h-4 system-xs-regular text-text-destructive">{parseError}</p>
          ) : null}
        </div>
        <div className="flex shrink-0 justify-end gap-2 border-t border-divider-subtle px-6 py-4">
          <Button size="medium" disabled={uploading} onClick={() => onOpenChange(false)}>
            {tCommon(($) => $['operation.cancel'])}
          </Button>
          <Button
            size="medium"
            variant="primary"
            loading={uploading}
            disabled={!canSubmit}
            onClick={onConfirm}
          >
            {t(($) => $['agentDetail.skills.upload.confirm'])}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  )
}

function UploadPreviewRow({
  label,
  value,
  mono,
}: {
  label: string
  value: string
  mono?: boolean
}) {
  return (
    <div className="flex items-baseline justify-between gap-2 system-xs-regular">
      <span className="shrink-0 text-text-tertiary">{label}</span>
      <span className={cn('min-w-0 truncate text-right font-medium text-text-primary', mono && 'font-mono')}>
        {value}
      </span>
    </div>
  )
}

function EmptyState({ label }: { label: string }) {
  return (
    <div className="rounded-xl border border-dashed border-divider-deep p-6 text-center system-sm-regular text-text-tertiary">
      {label}
    </div>
  )
}
