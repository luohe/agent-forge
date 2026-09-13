'use client'

import type { WorkspaceEntryResponse } from '@dify/contracts/api/web/types.gen'
import type { WorkspaceTransport } from './transport'
import type { AgentFileNode } from '@/features/agent-v2/agent-composer/form-state'
import { FileTreeFile } from '@langgenius/dify-ui/file-tree'
import { toast } from '@langgenius/dify-ui/toast'
import Editor from '@monaco-editor/react'
import { useEffect, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { downloadBlob } from '@/utils/download'
import { getFileIconType } from '../orchestrate/files/file-icon'
import { AgentFileTree } from '../orchestrate/files/tree'
import {
  WorkspaceConfirmDialog,
  WorkspaceDirectorySelect,
  WorkspaceInputDialog,
} from './action-dialog'
import { WorkspaceBreadcrumb } from './breadcrumb'
import {
  getWorkspaceParentPath,
  isValidWorkspaceDirectoryPath,
  isValidWorkspaceName,
  joinWorkspacePath,
  useWorkspaceDirectories,
  useWorkspaceDirectory,
  useWorkspaceFile,
  useWorkspaceFileRaw,
  useWorkspaceMutations,
} from './hooks/use-workspace-files'

type WorkspaceFilesPanelProps = {
  transport: WorkspaceTransport
  readOnly?: boolean
}

type InputAction = 'create-file' | 'create-directory' | 'rename' | 'move'
type ConfirmAction = 'discard' | 'delete' | 'recursive-delete'

type PendingTransition = { type: 'directory'; path: string } | { type: 'file'; path: string }

function toFileNode(
  entry: WorkspaceEntryResponse,
  children?: WorkspaceEntryResponse[],
): AgentFileNode {
  return {
    id: entry.path,
    name: entry.name,
    icon: entry.type === 'directory' ? 'folder' : getFileIconType(entry.name),
    children:
      entry.type === 'directory' ? (children?.map((child) => toFileNode(child)) ?? []) : undefined,
    size: entry.size ?? undefined,
  }
}

function buildFileTree(
  entries: WorkspaceEntryResponse[],
  expandedEntries: Map<string, WorkspaceEntryResponse[]>,
): AgentFileNode[] {
  return entries
    .map((entry) =>
      toFileNode(entry, entry.type === 'directory' ? expandedEntries.get(entry.path) : undefined),
    )
    .map((node) => ({
      ...node,
      children:
        node.icon === 'folder'
          ? buildFileTree(expandedEntries.get(node.id) ?? [], expandedEntries)
          : undefined,
    }))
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

// Maps a workspace error code to a specific, actionable message key. Anything
// unmapped (or a non-Response error) falls back to the generic failure message
// so the user still gets feedback without leaking raw codes.
const WORKSPACE_ERROR_MESSAGE_KEYS = {
  app_instance_initializing: 'agentDetail.configure.workspaceFiles.errorInitializing',
  app_instance_maintenance: 'agentDetail.configure.workspaceFiles.errorReadonly',
  app_instance_unavailable: 'agentDetail.configure.workspaceFiles.errorUnavailable',
  workspace_entry_exists: 'agentDetail.configure.workspaceFiles.errorEntryExists',
  workspace_entry_type_conflict: 'agentDetail.configure.workspaceFiles.errorTypeConflict',
  workspace_operation_too_large: 'agentDetail.configure.workspaceFiles.errorTooLarge',
  workspace_operation_unsupported: 'agentDetail.configure.workspaceFiles.errorReadonly',
  workspace_revision_conflict: 'agentDetail.configure.workspaceFiles.errorRevisionConflict',
} as const

type WorkspaceErrorMessageKey =
  | (typeof WORKSPACE_ERROR_MESSAGE_KEYS)[keyof typeof WORKSPACE_ERROR_MESSAGE_KEYS]
  | 'agentDetail.configure.workspaceFiles.operationFailed'

async function workspaceErrorMessageKey(error: unknown): Promise<WorkspaceErrorMessageKey> {
  const code = await errorCode(error)
  return (
    (code
      ? WORKSPACE_ERROR_MESSAGE_KEYS[code as keyof typeof WORKSPACE_ERROR_MESSAGE_KEYS]
      : undefined) ?? 'agentDetail.configure.workspaceFiles.operationFailed'
  )
}

export function WorkspaceFilesPanel({ transport, readOnly = false }: WorkspaceFilesPanelProps) {
  const { t } = useTranslation('agentV2')
  const [directory, setDirectory] = useState('')
  const [selectedEntry, setSelectedEntry] = useState<WorkspaceEntryResponse>()
  const [draft, setDraft] = useState<string | null>(null)
  const [inputAction, setInputAction] = useState<InputAction>()
  const [inputValue, setInputValue] = useState('')
  const [inputError, setInputError] = useState<string>()
  const [expandedDirectories, setExpandedDirectories] = useState<string[]>([])
  const [confirmAction, setConfirmAction] = useState<ConfirmAction>()
  const [pendingTransition, setPendingTransition] = useState<PendingTransition>()
  const directoryQuery = useWorkspaceDirectory(transport, directory)
  const fileQuery = useWorkspaceFile(
    transport,
    selectedEntry?.type === 'file' ? selectedEntry.path : undefined,
  )
  const rawQuery = useWorkspaceFileRaw(transport, fileQuery.data?.path, fileQuery.data?.revision)
  const mutations = useWorkspaceMutations(transport)
  const entries = directoryQuery.data?.entries
  const expandedDirectoryQueries = useWorkspaceDirectories(transport, expandedDirectories)
  const expandedEntries = useMemo(
    () =>
      new Map(
        expandedDirectories.map((path, index) => [
          path,
          expandedDirectoryQueries[index]?.data?.entries ?? [],
        ]),
      ),
    [expandedDirectories, expandedDirectoryQueries],
  )
  const files = useMemo(
    () => buildFileTree(entries ?? [], expandedEntries),
    [entries, expandedEntries],
  )
  const allEntries = useMemo(
    () => [...(entries ?? []), ...[...expandedEntries.values()].flat()],
    [entries, expandedEntries],
  )
  const directoryOptions = useMemo(
    () => [
      '.',
      ...new Set(
        allEntries.filter((entry) => entry.type === 'directory').map((entry) => entry.path),
      ),
    ],
    [allEntries],
  )
  const [baseline, setBaseline] = useState<string>()
  const [baselineRevision, setBaselineRevision] = useState<string>()
  const rawBlob = rawQuery.data?.blob
  const mediaType = fileQuery.data?.media_type ?? ''
  const imagePreviewable = mediaType.startsWith('image/') && mediaType !== 'image/svg+xml'
  const stale =
    !!baselineRevision && !!fileQuery.data?.revision && baselineRevision !== fileQuery.data.revision
  const editorValue = draft ?? baseline ?? ''
  const dirty = baseline !== undefined && editorValue !== baseline
  const mutationPending = Object.values(mutations).some(
    (value) => typeof value === 'object' && value?.isPending,
  )

  useEffect(() => {
    if (!rawBlob || !fileQuery.data?.editable) return
    let cancelled = false
    void rawBlob.text().then((text) => {
      if (cancelled || dirty) return
      setBaseline(text)
      setBaselineRevision(fileQuery.data?.revision)
      setDraft(null)
    })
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

  const applyTransition = (transition: PendingTransition) => {
    if (transition.type === 'directory') {
      setDirectory(
        transition.path === '.' || transition.path === '~'
          ? ''
          : transition.path.replace(/^~\//, ''),
      )
      setSelectedEntry(undefined)
      setDraft(null)
      setBaseline(undefined)
      setBaselineRevision(undefined)
    }
    if (transition.type === 'file') {
      setSelectedEntry(allEntries.find((entry) => entry.path === transition.path))
      setDraft(null)
      setBaseline(undefined)
      setBaselineRevision(undefined)
    }
  }
  const requestTransition = (transition: PendingTransition) => {
    if (!dirty) return applyTransition(transition)
    setPendingTransition(transition)
    setConfirmAction('discard')
  }
  const openInput = (action: InputAction, initial = '') => {
    setInputAction(action)
    setInputValue(initial)
    setInputError(undefined)
  }
  const submitInput = async () => {
    const value = inputValue.trim()
    if (!inputAction) return
    if (
      inputAction === 'move' ? !isValidWorkspaceDirectoryPath(value) : !isValidWorkspaceName(value)
    ) {
      setInputError(
        t(
          ($) =>
            $[
              inputAction === 'move'
                ? 'agentDetail.configure.workspaceFiles.invalidDestination'
                : 'agentDetail.configure.workspaceFiles.invalidName'
            ],
        ),
      )
      return
    }
    setInputError(undefined)
    try {
      if (inputAction === 'create-file') {
        const path = joinWorkspacePath(directory, value)
        await mutations.writeFile.mutateAsync({ path, content: '', create_only: true })
        setSelectedEntry({ mtime: 0, name: value, path, revision: '', size: 0, type: 'file' })
        setDraft(null)
      }
      if (inputAction === 'create-directory') {
        await mutations.createDirectory.mutateAsync({ path: joinWorkspacePath(directory, value) })
      }
      if (inputAction === 'rename' && selectedEntry) {
        const oldPath = selectedEntry.path
        const entry = await mutations.rename.mutateAsync({ path: oldPath, new_name: value })
        await mutations.refreshAfterPathChange(oldPath, entry.path)
        setSelectedEntry(entry)
      }
      if (inputAction === 'move' && selectedEntry) {
        const destination = joinWorkspacePath(value, selectedEntry.name)
        const entry = await mutations.move.mutateAsync({ source: selectedEntry.path, destination })
        await mutations.refreshAfterPathChange(selectedEntry.path, entry.path)
        setSelectedEntry(entry)
      }
      setInputAction(undefined)
    } catch (error) {
      const key = await workspaceErrorMessageKey(error)
      setInputError(t(($) => $[key]))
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
  const save = async () => {
    if (!selectedEntry || !fileQuery.data?.editable || baseline === undefined) return
    try {
      const entry = await mutations.writeFile.mutateAsync({
        path: selectedEntry.path,
        content: editorValue,
        expected_revision: baselineRevision,
      })
      setBaseline(editorValue)
      setBaselineRevision(entry.revision)
      setDraft(null)
    } catch (error) {
      const key = await workspaceErrorMessageKey(error)
      toast.error(t(($) => $[key]))
      return
    }
    await fileQuery.refetch()
    toast.success(t(($) => $['agentDetail.configure.workspaceFiles.saved']))
  }
  const remove = () => selectedEntry && setConfirmAction('delete')
  const confirmDelete = async (recursive: boolean) => {
    if (!selectedEntry) return
    try {
      if (selectedEntry.type === 'directory') {
        await mutations.deleteDirectory.mutateAsync({ path: selectedEntry.path, recursive })
      } else {
        await mutations.deleteFile.mutateAsync(selectedEntry.path)
      }
    } catch (error) {
      if (
        selectedEntry.type === 'directory' &&
        !recursive &&
        (await errorCode(error)) === 'workspace_directory_not_empty'
      ) {
        setConfirmAction('recursive-delete')
        return
      }
      const key = await workspaceErrorMessageKey(error)
      toast.error(t(($) => $[key]))
      return
    }
    await mutations.refreshAfterPathChange(selectedEntry.path)
    setSelectedEntry(undefined)
    setDraft(null)
    setConfirmAction(undefined)
  }

  return (
    <div className="flex h-full min-h-0 min-w-0 flex-1 overflow-hidden">
      <aside className="flex w-80 shrink-0 flex-col border-r border-divider-subtle bg-background-section">
        <div className="flex items-center gap-1 px-3 py-3">
          <div className="min-w-0 flex-1">
            <strong className="block truncate system-md-semibold text-text-primary">
              {t(($) => $['agentDetail.configure.workspaceFiles.title'])}
            </strong>
            <span className="block truncate system-2xs-regular-uppercase text-text-quaternary">
              {t(
                ($) =>
                  $[
                    transport.surface === 'preview'
                      ? 'agentDetail.configure.workspaceFiles.previewTitle'
                      : 'agentDetail.configure.workspaceFiles.publishedTitle'
                  ],
              )}
            </span>
          </div>
          <button
            type="button"
            className="rounded px-2 py-1 text-text-secondary hover:bg-state-base-hover"
            onClick={() => void directoryQuery.refetch()}
            aria-label={t(($) => $['agentDetail.configure.workspaceFiles.refresh'])}
          >
            ↻
          </button>
          {!readOnly && (
            <button
              type="button"
              disabled={mutationPending}
              aria-label={t(($) => $['agentDetail.configure.workspaceFiles.newFile'])}
              className="rounded px-2 py-1 text-text-secondary hover:bg-state-base-hover"
              onClick={() => openInput('create-file')}
            >
              +F
            </button>
          )}
          {!readOnly && (
            <button
              type="button"
              disabled={mutationPending}
              aria-label={t(($) => $['agentDetail.configure.workspaceFiles.newDirectory'])}
              className="rounded px-2 py-1 text-text-secondary hover:bg-state-base-hover"
              onClick={() => openInput('create-directory')}
            >
              +D
            </button>
          )}
        </div>
        <WorkspaceBreadcrumb
          path={directory}
          onPathChange={(path) => requestTransition({ type: 'directory', path })}
        />
        {directoryQuery.isPending ? (
          <p className="p-4 text-text-tertiary">
            {t(($) => $['agentDetail.configure.workspaceFiles.loading'])}
          </p>
        ) : (
          <AgentFileTree
            files={files}
            selectedFileId={selectedEntry?.path}
            className="flex-1"
            treeLabel={t(($) => $['agentDetail.configure.workspaceFiles.treeLabel'])}
            folderOpenState={({ file }) => expandedDirectories.includes(file.id)}
            onFolderOpenChange={({ file, open }) =>
              setExpandedDirectories((paths) =>
                open
                  ? paths.includes(file.id)
                    ? paths
                    : [...paths, file.id]
                  : paths.filter((path) => path !== file.id),
              )
            }
            onFolderOpen={(file) => {
              const entry = allEntries.find((entry) => entry.path === file.id)
              setSelectedEntry(entry)
            }}
            onFolderDoubleClick={({ file }) =>
              requestTransition({ type: 'directory', path: file.id })
            }
            renderFile={({ depth, file, selected, children }) => (
              <FileTreeFile
                level={depth}
                selected={selected}
                onClick={() => requestTransition({ type: 'file', path: file.id })}
              >
                {children}
              </FileTreeFile>
            )}
          />
        )}
      </aside>
      <main className="flex min-w-0 flex-1 flex-col bg-background-default">
        <header className="flex h-12 items-center gap-2 border-b border-divider-subtle px-4">
          <strong className="min-w-0 flex-1 truncate text-text-primary">
            {selectedEntry?.name ?? t(($) => $['agentDetail.configure.workspaceFiles.noSelection'])}
          </strong>
          {!readOnly && (
            <button
              type="button"
              disabled={!dirty || mutationPending}
              onClick={() => void save()}
              className="rounded-md px-3 py-1.5 text-text-accent disabled:opacity-40"
            >
              {t(($) => $['agentDetail.configure.workspaceFiles.save'])}
            </button>
          )}
          {!readOnly && (
            <button
              type="button"
              disabled={!selectedEntry || mutationPending}
              onClick={() => selectedEntry && openInput('rename', selectedEntry.name)}
              className="rounded-md px-2 py-1.5 text-text-secondary disabled:opacity-40"
            >
              {t(($) => $['agentDetail.configure.workspaceFiles.rename'])}
            </button>
          )}
          {!readOnly && (
            <button
              type="button"
              disabled={!selectedEntry || mutationPending}
              onClick={() =>
                selectedEntry && openInput('move', getWorkspaceParentPath(selectedEntry.path))
              }
              className="rounded-md px-2 py-1.5 text-text-secondary disabled:opacity-40"
            >
              {t(($) => $['agentDetail.configure.workspaceFiles.move'])}
            </button>
          )}
          {!readOnly && (
            <button
              type="button"
              disabled={!selectedEntry || mutationPending}
              onClick={remove}
              className="rounded-md px-2 py-1.5 text-text-destructive disabled:opacity-40"
            >
              {t(($) => $['agentDetail.configure.workspaceFiles.delete'])}
            </button>
          )}
        </header>
        <section className="min-h-0 flex-1">
          {!selectedEntry && (
            <p className="p-6 text-text-tertiary">
              {t(($) => $['agentDetail.configure.workspaceFiles.noSelection'])}
            </p>
          )}
          {(fileQuery.isPending || rawQuery.isPending) && selectedEntry?.type === 'file' && (
            <p className="p-6 text-text-tertiary">
              {t(($) => $['agentDetail.configure.workspaceFiles.loading'])}
            </p>
          )}
          {stale && (
            <div className="border-warning-200 bg-warning-50 flex items-center justify-between border-b px-4 py-2 text-text-warning">
              <span>{t(($) => $['agentDetail.configure.workspaceFiles.fileUpdated'])}</span>
              <button type="button" className="text-text-accent" onClick={() => void reload()}>
                {t(($) => $['agentDetail.configure.workspaceFiles.reload'])}
              </button>
            </div>
          )}
          {fileQuery.data?.truncated && (
            <p className="p-6 text-text-tertiary">
              {t(($) => $['agentDetail.configure.workspaceFiles.tooLargeToEdit'])}
            </p>
          )}
          {imagePreviewable && rawBlob && selectedEntry && (
            <div className="flex h-full items-center justify-center overflow-auto p-6">
              <WorkspaceImagePreview blob={rawBlob} name={selectedEntry.name} />
            </div>
          )}
          {fileQuery.data?.binary && !fileQuery.data.truncated && !imagePreviewable && (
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
          {fileQuery.data?.editable && baseline !== undefined && (
            <Editor
              height="100%"
              language={languageFromPath(fileQuery.data.path)}
              value={editorValue}
              onChange={(value) => setDraft(value ?? '')}
              options={{ minimap: { enabled: false }, readOnly, wordWrap: 'on' }}
            />
          )}
        </section>
      </main>
      {inputAction !== 'move' && (
        <WorkspaceInputDialog
          open={!!inputAction}
          error={inputError}
          pending={mutationPending}
          title={
            inputAction
              ? t(
                  ($) =>
                    $[
                      `agentDetail.configure.workspaceFiles.${inputAction === 'create-file' ? 'newFile' : inputAction === 'create-directory' ? 'newDirectory' : inputAction === 'rename' ? 'rename' : 'moveDestination'}`
                    ],
                )
              : ''
          }
          value={inputValue}
          onValueChange={setInputValue}
          onCancel={() => {
            if (mutationPending) return
            setInputAction(undefined)
            setInputError(undefined)
          }}
          onConfirm={() => void submitInput()}
        />
      )}
      <WorkspaceDirectorySelect
        open={inputAction === 'move'}
        directories={directoryOptions}
        error={inputError}
        pending={mutationPending}
        title={t(($) => $['agentDetail.configure.workspaceFiles.moveDestination'])}
        value={inputValue}
        onValueChange={setInputValue}
        onCancel={() => {
          if (mutationPending) return
          setInputAction(undefined)
          setInputError(undefined)
        }}
        onConfirm={() => void submitInput()}
      />
      <WorkspaceConfirmDialog
        open={!!confirmAction}
        title={t(
          ($) =>
            $[
              confirmAction === 'discard'
                ? 'agentDetail.configure.workspaceFiles.discardTitle'
                : 'agentDetail.configure.workspaceFiles.delete'
            ],
        )}
        description={
          confirmAction === 'discard'
            ? t(($) => $['agentDetail.configure.workspaceFiles.discardChanges'])
            : confirmAction === 'recursive-delete'
              ? t(($) => $['agentDetail.configure.workspaceFiles.deleteRecursiveConfirm'], {
                  path: selectedEntry?.path,
                })
              : t(($) => $['agentDetail.configure.workspaceFiles.deleteConfirm'], {
                  path: selectedEntry?.path,
                })
        }
        destructive={confirmAction !== 'discard'}
        pending={mutationPending}
        onCancel={() => {
          if (mutationPending) return
          setConfirmAction(undefined)
          setPendingTransition(undefined)
        }}
        onConfirm={() => {
          if (confirmAction === 'discard' && pendingTransition) {
            applyTransition(pendingTransition)
            setPendingTransition(undefined)
            setConfirmAction(undefined)
          } else void confirmDelete(confirmAction === 'recursive-delete')
        }}
      />
    </div>
  )
}
