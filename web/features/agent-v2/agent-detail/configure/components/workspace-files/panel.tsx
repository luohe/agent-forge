'use client'

import type { WorkspaceEntryResponse } from '@dify/contracts/api/console/agent/types.gen'
import type { OnMount } from '@monaco-editor/react'
import type { WorkspaceTransport } from './transport'
import type { WorkspaceExplorerTreeController } from './workspace-explorer-tree'
import { toast } from '@langgenius/dify-ui/toast'
import Editor from '@monaco-editor/react'
import { debounce } from 'es-toolkit/compat'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { downloadBlob } from '@/utils/download'
import {
  joinWorkspacePath,
  useWorkspaceCapabilities,
  useWorkspaceFile,
  useWorkspaceFileRaw,
  useWorkspaceMutations,
} from './hooks/use-workspace-files'
import { WorkspaceExplorerTree } from './workspace-explorer-tree'
import '@/utils/monaco-loader'

type WorkspaceFilesPanelProps = {
  transport: WorkspaceTransport
  readOnly?: boolean
  sidebarCollapsed?: boolean
}

type PendingSelection = WorkspaceEntryResponse
type WorkspaceSaveState = 'clean' | 'dirty' | 'saving' | 'error'

export const WORKSPACE_AUTOSAVE_WAIT = 5000

function formatFileSize(bytes: number) {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) {
    const kibibytes = bytes / 1024
    return `${Number.isInteger(kibibytes) ? kibibytes : kibibytes.toFixed(1)} KiB`
  }
  const mebibytes = bytes / (1024 * 1024)
  return `${Number.isInteger(mebibytes) ? mebibytes : mebibytes.toFixed(1)} MiB`
}

function WorkspaceImagePreview({ blob, name }: { blob: Blob; name: string }) {
  const url = useMemo(() => URL.createObjectURL(blob), [blob])
  useEffect(() => () => URL.revokeObjectURL(url), [url])
  return <img src={url} alt={name} className="max-h-full max-w-full" />
}

function languageFromPath(path: string) {
  const extension = path.split('.').pop()?.toLowerCase()
  return (
    {
      css: 'css',
      html: 'html',
      js: 'javascript',
      json: 'json',
      jsx: 'javascript',
      md: 'markdown',
      py: 'python',
      sh: 'shell',
      ts: 'typescript',
      tsx: 'typescript',
      yaml: 'yaml',
      yml: 'yaml',
    }[extension ?? ''] ?? 'plaintext'
  )
}

async function errorCode(error: unknown) {
  if (!(error instanceof Response)) return undefined
  const body = (await error
    .clone()
    .json()
    .catch(() => ({}))) as { code?: unknown }
  return typeof body.code === 'string'
    ? body.code
    : (error.headers.get('x-error-code') ?? undefined)
}

// 工作区实例首次打开时可能仍在 provision（INITIALIZING）或尚未绑到健康节点
// （UNAVAILABLE）；后端以 HTTP 409 + 这些 code 提示"稍后重试"。首次加载若直接
// 把这些当成终态错误，会命中"打开即报错、点重新加载才成功"的体验。这里在目录
// 读取层做有界退避重试，让树在重试期间保持 loading，重试耗尽后才落到错误条。
const WORKSPACE_INIT_RETRIABLE_CODES = new Set([
  'app_instance_initializing',
  'app_instance_unavailable',
])
const WORKSPACE_INIT_RETRY_DELAYS_MS = [400, 800, 1600, 2400]

function isTransientWorkspaceInitError(error: unknown, code: string | undefined) {
  return (
    error instanceof Response &&
    error.status === 409 &&
    code !== undefined &&
    WORKSPACE_INIT_RETRIABLE_CODES.has(code)
  )
}

function delay(ms: number) {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

const WORKSPACE_ERROR_MESSAGE_KEYS = {
  app_instance_initializing: 'agentDetail.configure.workspaceFiles.errorInitializing',
  app_instance_maintenance: 'agentDetail.configure.workspaceFiles.errorReadonly',
  app_instance_unavailable: 'agentDetail.configure.workspaceFiles.errorUnavailable',
  app_instance_config_fault: 'agentDetail.configure.workspaceFiles.errorUnavailable',
  workspace_entry_exists: 'agentDetail.configure.workspaceFiles.errorEntryExists',
  workspace_entry_type_conflict: 'agentDetail.configure.workspaceFiles.errorTypeConflict',
  workspace_operation_too_large: 'agentDetail.configure.workspaceFiles.errorTooLarge',
  workspace_operation_unsupported: 'agentDetail.configure.workspaceFiles.errorReadonly',
  workspace_revision_conflict: 'agentDetail.configure.workspaceFiles.errorRevisionConflict',
} as const

type WorkspaceErrorMessageKey =
  | (typeof WORKSPACE_ERROR_MESSAGE_KEYS)[keyof typeof WORKSPACE_ERROR_MESSAGE_KEYS]
  | 'agentDetail.configure.workspaceFiles.errorUploadTooLarge'
  | 'agentDetail.configure.workspaceFiles.operationFailed'

async function workspaceErrorMessageKey(error: unknown): Promise<WorkspaceErrorMessageKey> {
  const code = await errorCode(error)
  if (error instanceof Response && error.status === 413)
    return 'agentDetail.configure.workspaceFiles.errorUploadTooLarge'
  return (
    (code
      ? WORKSPACE_ERROR_MESSAGE_KEYS[code as keyof typeof WORKSPACE_ERROR_MESSAGE_KEYS]
      : undefined) ?? 'agentDetail.configure.workspaceFiles.operationFailed'
  )
}

function isWorkspaceEntryNotFound(error: unknown) {
  return error instanceof Response && error.status === 404
}

export function WorkspaceFilesPanel({
  transport,
  readOnly = false,
  sidebarCollapsed = false,
}: WorkspaceFilesPanelProps) {
  const { t } = useTranslation('agentV2')
  const [selectedEntry, setSelectedEntry] = useState<WorkspaceEntryResponse>()
  const [pendingSelection, setPendingSelection] = useState<PendingSelection>()
  const [draft, setDraft] = useState<string | null>(null)
  const [baseline, setBaseline] = useState<string>()
  const [baselineRevision, setBaselineRevision] = useState<string>()
  const [savePhase, setSavePhase] = useState<Exclude<WorkspaceSaveState, 'dirty'>>('clean')
  const treeControllerRef = useRef<WorkspaceExplorerTreeController>(null)
  const saveInFlightRef = useRef(false)
  const editorSubscriptionsRef = useRef<Array<{ dispose: () => void }>>([])
  const selectedPathRef = useRef<string | undefined>(undefined)
  selectedPathRef.current = selectedEntry?.path
  const latestSaveRef = useRef<() => Promise<void>>(async () => undefined)
  const capabilitiesQuery = useWorkspaceCapabilities(transport)
  const uploadMaxBytes = capabilitiesQuery.data?.file_max_bytes
  const uploadLimit = uploadMaxBytes === undefined ? undefined : formatFileSize(uploadMaxBytes)
  const fileQuery = useWorkspaceFile(
    transport,
    selectedEntry?.type === 'file' ? selectedEntry.path : undefined,
  )
  const rawQuery = useWorkspaceFileRaw(transport, fileQuery.data?.path, fileQuery.data?.revision)
  const mutations = useWorkspaceMutations(transport)
  const rawBlob = rawQuery.data?.blob
  const readError = fileQuery.error ?? rawQuery.error
  const mediaType = fileQuery.data?.media_type ?? ''
  const imagePreviewable = mediaType.startsWith('image/') && mediaType !== 'image/svg+xml'
  const stale =
    !!baselineRevision && !!fileQuery.data?.revision && baselineRevision !== fileQuery.data.revision
  const editorValue = draft ?? baseline ?? ''
  const dirty = baseline !== undefined && editorValue !== baseline
  const saveState: WorkspaceSaveState = savePhase === 'clean' && dirty ? 'dirty' : savePhase
  const mutationPending = Object.values(mutations).some(
    (value) => typeof value === 'object' && value?.isPending,
  )
  const latestEditorValueRef = useRef(editorValue)
  latestEditorValueRef.current = editorValue

  const debouncedSave = useMemo(
    () =>
      debounce(() => {
        void latestSaveRef.current().catch(() => undefined)
      }, WORKSPACE_AUTOSAVE_WAIT),
    [],
  )

  useEffect(() => {
    if (!rawBlob || !fileQuery.data?.editable) return
    let cancelled = false
    void rawBlob
      .text()
      .then((text) => {
        if (cancelled || dirty) return
        setBaseline(text)
        setBaselineRevision(fileQuery.data?.revision)
        setDraft(null)
      })
      .catch(() => undefined)
    return () => {
      cancelled = true
    }
  }, [dirty, fileQuery.data?.editable, fileQuery.data?.revision, rawBlob])

  useEffect(() => {
    if (!dirty) return
    const preventUnload = (event: BeforeUnloadEvent) => event.preventDefault()
    window.addEventListener('beforeunload', preventUnload)
    return () => window.removeEventListener('beforeunload', preventUnload)
  }, [dirty])

  const applySelection = (entry?: WorkspaceEntryResponse) => {
    setSelectedEntry(entry)
    setDraft(null)
    setBaseline(undefined)
    setBaselineRevision(undefined)
    setSavePhase('clean')
    setPendingSelection(undefined)
  }

  const requestSelection = (entry: WorkspaceEntryResponse) => {
    if (entry.type === 'directory' || entry.path === selectedEntry?.path) return
    if (dirty) {
      setPendingSelection(entry)
      return
    }
    applySelection(entry)
  }

  const loadDirectory = useCallback(
    async (path: string) => {
      for (let attempt = 0; ; attempt++) {
        try {
          const entries: WorkspaceEntryResponse[] = []
          let cursor: string | undefined
          let pageCount = 0
          do {
            const page = await transport.listDirectory(path, {
              cursor,
              limit: 200,
              signal: new AbortController().signal,
            })
            entries.push(...page.entries)
            cursor = page.next_cursor ?? undefined
            pageCount += 1
          } while (cursor && pageCount < 10)
          return entries
        } catch (error) {
          const retryable = isTransientWorkspaceInitError(error, await errorCode(error))
          if (!retryable || attempt >= WORKSPACE_INIT_RETRY_DELAYS_MS.length) throw error
          await delay(WORKSPACE_INIT_RETRY_DELAYS_MS[attempt] ?? 0)
        }
      }
    },
    [transport],
  )

  const runMutation = async <T,>(operation: () => Promise<T>) => {
    try {
      return await operation()
    } catch (error) {
      const key = await workspaceErrorMessageKey(error)
      toast.error(t(($) => $[key]))
      throw error
    }
  }

  const reload = async () => {
    const result = await rawQuery.refetch()
    const blob = result.data?.blob
    if (!blob || !fileQuery.data?.editable) return
    setBaseline(await blob.text())
    setBaselineRevision(fileQuery.data.revision)
    setDraft(null)
  }

  const save = useCallback(async () => {
    if (
      saveInFlightRef.current ||
      !selectedEntry ||
      !fileQuery.data?.editable ||
      baseline === undefined ||
      latestEditorValueRef.current === baseline
    )
      return

    const path = selectedEntry.path
    const content = latestEditorValueRef.current
    const expectedRevision = baselineRevision
    saveInFlightRef.current = true
    setSavePhase('saving')
    try {
      const entry = await mutations.writeFile.mutateAsync({
        path,
        content,
        expected_revision: expectedRevision,
      })
      if (selectedPathRef.current !== path) return
      setBaseline(content)
      setBaselineRevision(entry.revision)
      setDraft((current) => (current === content ? null : current))
      setSavePhase('clean')
    } catch (error) {
      if (selectedPathRef.current === path) {
        setSavePhase('error')
        const key = await workspaceErrorMessageKey(error)
        toast.error(t(($) => $[key]))
      }
      throw error
    } finally {
      saveInFlightRef.current = false
      if (selectedPathRef.current === path && latestEditorValueRef.current !== content)
        debouncedSave()
    }
  }, [baseline, baselineRevision, debouncedSave, fileQuery, mutations.writeFile, selectedEntry, t])
  latestSaveRef.current = save

  useEffect(() => {
    if (readOnly || !dirty || savePhase === 'error') {
      if (!dirty) debouncedSave.cancel?.()
      return
    }
    debouncedSave()
    return () => debouncedSave.cancel?.()
  }, [debouncedSave, dirty, editorValue, readOnly, savePhase])

  const mountEditor: OnMount = useCallback(
    (editor) => {
      editorSubscriptionsRef.current.forEach((subscription) => subscription.dispose())
      const blurSubscription = editor.onDidBlurEditorText(() => {
        debouncedSave.cancel?.()
        void latestSaveRef.current().catch(() => undefined)
      })
      const disposeSubscription = editor.onDidDispose(() => {
        blurSubscription.dispose()
        editorSubscriptionsRef.current = []
      })
      editorSubscriptionsRef.current = [blurSubscription, disposeSubscription]
    },
    [debouncedSave],
  )

  useEffect(
    () => () => {
      editorSubscriptionsRef.current.forEach((subscription) => subscription.dispose())
      editorSubscriptionsRef.current = []
    },
    [],
  )

  const uploadFiles = async (parentPath: string, files: File[]) => {
    const uploadableFiles = files.filter(
      (file) => uploadMaxBytes === undefined || file.size <= uploadMaxBytes,
    )
    const localFailures = files.length - uploadableFiles.length
    const results = await Promise.allSettled(
      uploadableFiles.map((file) => mutations.uploadFile.mutateAsync({ file, parentPath })),
    )
    const rejectedResults = results.filter(
      (result): result is PromiseRejectedResult => result.status === 'rejected',
    )
    const failed = localFailures + rejectedResults.length
    const succeeded = files.length - failed

    if (failed) {
      toast.error(
        t(($) => $['agentDetail.configure.workspaceFiles.uploadFailed'], {
          failed,
          total: files.length,
        }),
      )
      const errorKeys = new Set<WorkspaceErrorMessageKey>()
      if (localFailures) errorKeys.add('agentDetail.configure.workspaceFiles.errorUploadTooLarge')
      for (const result of rejectedResults)
        errorKeys.add(await workspaceErrorMessageKey(result.reason))
      for (const key of errorKeys) {
        if (key === 'agentDetail.configure.workspaceFiles.errorUploadTooLarge') {
          toast.error(
            uploadLimit
              ? t(($) => $[key], { limit: uploadLimit })
              : t(($) => $['agentDetail.configure.workspaceFiles.errorTooLarge']),
          )
        } else {
          toast.error(t(($) => $[key]))
        }
      }
    }
    if (succeeded)
      toast.success(
        t(($) => $['agentDetail.configure.workspaceFiles.uploaded'], { count: succeeded }),
      )
  }

  return (
    <div className="flex h-full min-h-0 min-w-0 flex-1 overflow-hidden">
      <aside
        hidden={sidebarCollapsed}
        className={
          sidebarCollapsed
            ? 'hidden'
            : 'flex w-56 shrink-0 flex-col border-r border-divider-subtle bg-background-section'
        }
      >
        <WorkspaceExplorerTree
          controllerRef={treeControllerRef}
          readOnly={readOnly || mutationPending}
          dirtyPath={dirty ? selectedEntry?.path : undefined}
          loadDirectory={loadDirectory}
          onSelect={requestSelection}
          onCreateFile={(parentPath, name) =>
            runMutation(() =>
              mutations.writeFile.mutateAsync({
                path: joinWorkspacePath(parentPath, name),
                content: '',
                create_only: true,
              }),
            )
          }
          onCreateDirectory={(parentPath, name) =>
            runMutation(() =>
              mutations.createDirectory.mutateAsync({
                path: joinWorkspacePath(parentPath, name),
              }),
            )
          }
          onRename={(entry, name) =>
            runMutation(async () => {
              const renamed = await mutations.rename.mutateAsync({
                path: entry.path,
                new_name: name,
              })
              await mutations.refreshAfterPathChange(entry.path, renamed.path)
              if (selectedEntry?.path === entry.path) setSelectedEntry(renamed)
              return renamed
            })
          }
          onMove={(entry, parentPath) =>
            runMutation(async () => {
              const moved = await mutations.move.mutateAsync({
                source: entry.path,
                destination: joinWorkspacePath(parentPath, entry.name),
              })
              await mutations.refreshAfterPathChange(entry.path, moved.path)
              if (selectedEntry?.path === entry.path) setSelectedEntry(moved)
              return moved
            })
          }
          onDelete={async (entry, recursive) => {
            try {
              if (entry.type === 'directory')
                await mutations.deleteDirectory.mutateAsync({ path: entry.path, recursive })
              else await mutations.deleteFile.mutateAsync(entry.path)
              await mutations.refreshAfterPathChange(entry.path)
              if (
                selectedEntry?.path === entry.path ||
                (entry.type === 'directory' && selectedEntry?.path.startsWith(`${entry.path}/`))
              )
                applySelection()
            } catch (error) {
              const code = await errorCode(error)
              if (code === 'workspace_entry_not_found') {
                toast.error(t(($) => $['agentDetail.configure.files.missing']))
                await treeControllerRef.current?.reloadTree()
                if (
                  selectedEntry?.path === entry.path ||
                  (entry.type === 'directory' && selectedEntry?.path.startsWith(`${entry.path}/`))
                )
                  applySelection()
                return
              }
              if (
                entry.type !== 'directory' ||
                recursive ||
                code !== 'workspace_directory_not_empty'
              ) {
                const key = await workspaceErrorMessageKey(error)
                toast.error(t(($) => $[key]))
              }
              throw error
            }
          }}
          onUpload={uploadFiles}
          onRefresh={mutations.refreshWorkspace}
        />
      </aside>
      <main className="flex min-w-0 flex-1 flex-col bg-background-default">
        {selectedEntry && (
          <header className="flex h-10 shrink-0 items-center gap-2 border-b border-divider-subtle px-3 system-sm-medium text-text-secondary">
            <span className="min-w-0 flex-1 truncate">{selectedEntry.name}</span>
            {!readOnly && selectedEntry.type === 'file' && (
              <div
                className="flex items-center gap-1.5 system-xs-regular text-text-tertiary"
                role="status"
              >
                {saveState === 'saving' && (
                  <span
                    aria-hidden
                    className="i-ri-loader-4-line size-3.5 animate-spin text-text-accent"
                  />
                )}
                <span>
                  {t(
                    ($) =>
                      $[
                        saveState === 'clean'
                          ? 'agentDetail.configure.saveStatus.clean'
                          : saveState === 'saving'
                            ? 'agentDetail.configure.saveStatus.saving'
                            : saveState === 'error'
                              ? 'agentDetail.configure.saveStatus.error'
                              : 'agentDetail.configure.saveStatus.dirty'
                      ],
                  )}
                </span>
                {saveState === 'error' && (
                  <button
                    type="button"
                    className="text-text-accent"
                    onClick={() => {
                      setSavePhase('clean')
                      void save().catch(() => undefined)
                    }}
                  >
                    {t(($) => $['agentDetail.configure.saveStatus.retry'])}
                  </button>
                )}
              </div>
            )}
          </header>
        )}
        <section className="relative min-h-0 flex-1">
          {pendingSelection && (
            <div className="flex items-center gap-3 border-b border-divider-subtle bg-background-section px-4 py-2 system-sm-regular text-text-secondary">
              <span className="min-w-0 flex-1">
                {t(($) => $['agentDetail.configure.workspaceFiles.discardChanges'])}
              </span>
              <button
                type="button"
                className="text-text-tertiary"
                onClick={() => setPendingSelection(undefined)}
              >
                {t(($) => $['agentDetail.configure.workspaceFiles.cancel'])}
              </button>
              <button
                type="button"
                className="text-text-destructive"
                onClick={() => applySelection(pendingSelection)}
              >
                {t(($) => $['agentDetail.configure.workspaceFiles.discard'])}
              </button>
            </div>
          )}
          {!selectedEntry && (
            <div className="flex h-full items-center justify-center px-6 pb-10 text-center">
              <div className="flex max-w-64 flex-col items-center gap-2 text-text-quaternary">
                <span aria-hidden className="i-ri-file-text-line size-8" />
                <p className="system-xs-regular text-text-tertiary">
                  {t(($) => $['agentDetail.configure.workspaceFiles.noSelection'])}
                </p>
              </div>
            </div>
          )}
          {!readError &&
            !fileQuery.data &&
            !rawBlob &&
            (fileQuery.isPending || rawQuery.isPending) &&
            selectedEntry?.type === 'file' && (
              <p className="p-6 text-text-tertiary">
                {t(($) => $['agentDetail.configure.workspaceFiles.loading'])}
              </p>
            )}
          {!!readError && (
            <div className="flex h-full items-center justify-center px-6 pb-10 text-center">
              <div className="flex max-w-72 flex-col items-center gap-2 text-text-quaternary">
                <span aria-hidden className="i-ri-file-warning-line size-8" />
                <p className="system-xs-regular text-text-tertiary">
                  {t(
                    ($) =>
                      $[
                        isWorkspaceEntryNotFound(readError)
                          ? 'agentDetail.configure.files.missing'
                          : 'agentDetail.configure.workspaceFiles.operationFailed'
                      ],
                  )}
                </p>
                <button
                  type="button"
                  className="system-xs-medium text-text-secondary hover:text-text-primary"
                  onClick={() => {
                    applySelection()
                    void treeControllerRef.current?.reloadTree().catch(() => undefined)
                  }}
                >
                  {t(($) => $['agentDetail.configure.workspaceFiles.refresh'])}
                </button>
              </div>
            </div>
          )}
          {!readError && stale && (
            <div className="border-warning-200 bg-warning-50 flex items-center justify-between border-b px-4 py-2 text-text-warning">
              <span>{t(($) => $['agentDetail.configure.workspaceFiles.fileUpdated'])}</span>
              <button
                type="button"
                className="text-text-accent"
                onClick={() => {
                  void reload().catch(async (error: unknown) => {
                    const key = await workspaceErrorMessageKey(error)
                    toast.error(t(($) => $[key]))
                  })
                }}
              >
                {t(($) => $['agentDetail.configure.workspaceFiles.reload'])}
              </button>
            </div>
          )}
          {!readError && fileQuery.data?.truncated && (
            <p className="p-6 text-text-tertiary">
              {t(($) => $['agentDetail.configure.workspaceFiles.tooLargeToEdit'])}
            </p>
          )}
          {!readError && imagePreviewable && rawBlob && selectedEntry && (
            <div className="flex h-full items-center justify-center overflow-auto p-6">
              <WorkspaceImagePreview blob={rawBlob} name={selectedEntry.name} />
            </div>
          )}
          {!readError &&
            fileQuery.data?.binary &&
            !fileQuery.data.truncated &&
            !imagePreviewable && (
              <div className="p-6 text-text-tertiary">
                <p>{t(($) => $['agentDetail.configure.workspaceFiles.binaryNotEditable'])}</p>
                {rawBlob && selectedEntry && (
                  <button
                    type="button"
                    className="mt-3 text-text-accent"
                    onClick={() => downloadBlob({ data: rawBlob, fileName: selectedEntry.name })}
                  >
                    {t(($) => $['agentDetail.configure.workspaceFiles.download'])}
                  </button>
                )}
              </div>
            )}
          {!readError && fileQuery.data?.editable && baseline !== undefined && (
            <Editor
              height="100%"
              language={languageFromPath(fileQuery.data.path)}
              value={editorValue}
              onChange={(value) => setDraft(value ?? '')}
              onMount={mountEditor}
              options={{
                minimap: { enabled: false },
                overviewRulerLanes: 0,
                hideCursorInOverviewRuler: true,
                overviewRulerBorder: false,
                scrollbar: {
                  verticalScrollbarSize: 6,
                  horizontalScrollbarSize: 6,
                  useShadows: false,
                },
                readOnly,
                wordWrap: 'on',
              }}
            />
          )}
        </section>
      </main>
    </div>
  )
}
