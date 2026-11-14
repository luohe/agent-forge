'use client'

import type { WorkspaceEntryResponse } from '@dify/contracts/api/console/agent/types.gen'
import type { DragTarget } from '@headless-tree/core'
import type { FormEvent, RefObject } from 'react'
import {
  asyncDataLoaderFeature,
  dragAndDropFeature,
  hotkeysCoreFeature,
  keyboardDragAndDropFeature,
  renamingFeature,
  selectionFeature,
} from '@headless-tree/core'
import { AssistiveTreeDescription, useTree } from '@headless-tree/react'
import {
  ContextMenu,
  ContextMenuContent,
  ContextMenuItem,
  ContextMenuSeparator,
  ContextMenuTrigger,
} from '@langgenius/dify-ui/context-menu'
import { FileTreeIcon, FileTreeLabel } from '@langgenius/dify-ui/file-tree'
import { useImperativeHandle, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { getFileIconType } from '@/features/agent-v2/agent-composer/file-icon'
import {
  getWorkspaceParentPath,
  isPathInSubtree,
  isValidWorkspaceName,
} from './hooks/use-workspace-files'

const ROOT_ID = '__workspace_root__'
const INDENT = 8

type DraftEntry = {
  parentPath: string
  type: 'file' | 'directory'
}

type WorkspaceLoadError = 'initializing' | 'unavailable' | 'generic'

async function workspaceLoadError(error: unknown): Promise<WorkspaceLoadError> {
  if (!(error instanceof Response)) return 'generic'
  const body = (await error
    .clone()
    .json()
    .catch(() => ({}))) as { code?: unknown }
  if (body.code === 'app_instance_initializing') return 'initializing'
  if (body.code === 'app_instance_unavailable') return 'unavailable'
  if (body.code === 'app_instance_config_fault') return 'unavailable'
  return 'generic'
}

export type WorkspaceExplorerTreeController = {
  reloadTree: () => Promise<void>
}

type WorkspaceExplorerTreeProps = {
  controllerRef?: RefObject<WorkspaceExplorerTreeController | null>
  readOnly: boolean
  dirtyPath?: string
  loadDirectory: (path: string) => Promise<WorkspaceEntryResponse[]>
  onSelect: (entry: WorkspaceEntryResponse) => void
  onCreateFile: (parentPath: string, name: string) => Promise<WorkspaceEntryResponse>
  onCreateDirectory: (parentPath: string, name: string) => Promise<WorkspaceEntryResponse>
  onRename: (entry: WorkspaceEntryResponse, name: string) => Promise<WorkspaceEntryResponse>
  onMove: (entry: WorkspaceEntryResponse, parentPath: string) => Promise<WorkspaceEntryResponse>
  onDelete: (entry: WorkspaceEntryResponse, recursive: boolean) => Promise<void>
  onUpload: (parentPath: string, files: File[]) => Promise<void>
  onRefresh: () => Promise<void>
}

function directoryPath(target: DragTarget<WorkspaceEntryResponse>) {
  const entry = target.item.getItemData()
  return target.item.getId() === ROOT_ID ? '' : entry.path
}

function isDirectoryDropSafe(entry: WorkspaceEntryResponse, parentPath: string) {
  return (
    entry.type !== 'directory' ||
    (parentPath !== entry.path && !parentPath.startsWith(`${entry.path}/`))
  )
}

function ExplorerActionIcon({ className }: { className: string }) {
  return <span aria-hidden className={`${className} size-4`} />
}

export function WorkspaceExplorerTree({
  controllerRef,
  readOnly,
  dirtyPath,
  loadDirectory,
  onSelect,
  onCreateFile,
  onCreateDirectory,
  onRename,
  onMove,
  onDelete,
  onUpload,
  onRefresh,
}: WorkspaceExplorerTreeProps) {
  const { t } = useTranslation('agentV2')
  const uploadInputRef = useRef<HTMLInputElement>(null)
  const [contextEntry, setContextEntry] = useState<WorkspaceEntryResponse>()
  const [focusedPath, setFocusedPath] = useState<string>()
  const focusedPathRef = useRef(focusedPath)
  focusedPathRef.current = focusedPath
  const [draftEntry, setDraftEntry] = useState<DraftEntry>()
  const [draftName, setDraftName] = useState('')
  const [draftError, setDraftError] = useState<string>()
  const [loadError, setLoadError] = useState<WorkspaceLoadError>()
  const [pendingDelete, setPendingDelete] = useState<{
    entry: WorkspaceEntryResponse
    recursive: boolean
  }>()

  // Directory listing cache. headless-tree's async data loader fetches a
  // directory once in `getChildren` and then — via `getItem`'s parent lookup —
  // once more per child it renders, so expanding a folder fired N+1 identical
  // "list directory" requests for the same path. Cache each listing keyed by
  // path: `getChildren` refreshes the entry on every (re)load, and `getItem`
  // reads it back, so `invalidateChildrenIds` after mutations re-populates the
  // cache with fresh data.
  const directoryEntriesRef = useRef<Map<string, WorkspaceEntryResponse[]>>(new Map())

  const tree = useTree<WorkspaceEntryResponse>({
    rootItemId: ROOT_ID,
    getItemName: (item) =>
      item.getId() === ROOT_ID ? 'Workspace' : (item.getItemData()?.name ?? ''),
    isItemFolder: (item) => item.getId() === ROOT_ID || item.getItemData()?.type === 'directory',
    createLoadingItemData: () => ({
      mtime: 0,
      name: t(($) => $['agentDetail.configure.workspaceFiles.loading']),
      path: '',
      revision: '',
      size: null,
      type: 'file',
    }),
    dataLoader: {
      getItem: async (itemId) => {
        if (itemId === ROOT_ID)
          return {
            mtime: 0,
            name: 'Workspace',
            path: '',
            revision: '',
            size: null,
            type: 'directory',
          }
        const parentPath = getWorkspaceParentPath(itemId)
        try {
          let entries = directoryEntriesRef.current.get(parentPath)
          if (!entries) {
            entries = await loadDirectory(parentPath)
            directoryEntriesRef.current.set(parentPath, entries)
          }
          const entry = entries.find((candidate) => candidate.path === itemId)
          if (!entry) throw new Error(`Workspace entry not found: ${itemId}`)
          setLoadError(undefined)
          return entry
        } catch (error) {
          setLoadError(await workspaceLoadError(error))
          return {
            mtime: 0,
            name: itemId.split('/').at(-1) ?? itemId,
            path: itemId,
            revision: '',
            size: null,
            type: 'file',
          }
        }
      },
      getChildren: async (itemId) => {
        const path = itemId === ROOT_ID ? '' : itemId
        try {
          const entries = await loadDirectory(path)
          directoryEntriesRef.current.set(path, entries)
          setLoadError(undefined)
          return entries.map((entry) => entry.path)
        } catch (error) {
          setLoadError(await workspaceLoadError(error))
          return []
        }
      },
    },
    initialState: { expandedItems: [ROOT_ID], selectedItems: [] },
    state: { selectedItems: focusedPath ? [focusedPath] : [], focusedItem: focusedPath ?? null },
    setSelectedItems: (next) => {
      const paths = typeof next === 'function' ? next(focusedPath ? [focusedPath] : []) : next
      setFocusedPath(paths.at(-1))
    },
    setFocusedItem: (next) => {
      const path = typeof next === 'function' ? next(focusedPath ?? null) : next
      setFocusedPath(path ?? undefined)
    },
    onPrimaryAction: (item) => {
      if (item.getId() !== ROOT_ID) onSelect(item.getItemData())
    },
    canRename: (item) => !readOnly && item.getId() !== ROOT_ID,
    onRename: (item, name) => {
      const value = name.trim()
      if (!isValidWorkspaceName(value) || value === item.getItemName()) return
      const parent = item.getParent()
      void onRename(item.getItemData(), value)
        .then(async (entry) => {
          await parent?.invalidateChildrenIds(true)
          tree.setSelectedItems([entry.path])
          tree.getItemInstance(entry.path).setFocused()
        })
        .catch(() => {})
    },
    canReorder: false,
    canDrag: (items) => !readOnly && items.length === 1 && items[0]?.getId() !== ROOT_ID,
    canDrop: (items, target) => {
      if (readOnly || !target.item.isFolder() || items.length !== 1) return false
      const entry = items[0]?.getItemData()
      return !!entry && isDirectoryDropSafe(entry, directoryPath(target))
    },
    onDrop: async (items, target) => {
      const item = items[0]
      if (!item) return
      const entry = item.getItemData()
      const oldParent = item.getParent()
      const destination = directoryPath(target)
      if (getWorkspaceParentPath(entry.path) === destination) return
      const moved = await onMove(entry, destination)
      await Promise.all([
        oldParent?.invalidateChildrenIds(true),
        target.item.invalidateChildrenIds(true),
      ])
      tree.setSelectedItems([moved.path])
      tree.getItemInstance(moved.path).setFocused()
    },
    canDragForeignDragObjectOver: (dataTransfer) =>
      !readOnly && dataTransfer.types.includes('Files'),
    canDropForeignDragObject: (dataTransfer, target) =>
      !readOnly && target.item.isFolder() && dataTransfer.files.length > 0,
    onDropForeignDragObject: async (dataTransfer, target) => {
      const files = [...dataTransfer.files]
      if (!files.length) return
      await onUpload(directoryPath(target), files).catch(() => undefined)
      await target.item.invalidateChildrenIds(true).catch(() => undefined)
    },
    indent: INDENT,
    features: [
      asyncDataLoaderFeature,
      selectionFeature,
      hotkeysCoreFeature,
      dragAndDropFeature,
      keyboardDragAndDropFeature,
      renamingFeature,
    ],
  })

  const createEntry = async (event: FormEvent) => {
    event.preventDefault()
    if (!draftEntry) return
    const name = draftName.trim()
    if (!isValidWorkspaceName(name)) {
      setDraftError(t(($) => $['agentDetail.configure.workspaceFiles.invalidName']))
      return
    }
    try {
      const entry = await (draftEntry.type === 'file'
        ? onCreateFile(draftEntry.parentPath, name)
        : onCreateDirectory(draftEntry.parentPath, name))
      const parent = tree.getItemInstance(draftEntry.parentPath || ROOT_ID)
      await parent.invalidateChildrenIds(true)
      setDraftEntry(undefined)
      setDraftName('')
      setDraftError(undefined)
      onSelect(entry)
    } catch {
      setDraftError(t(($) => $['agentDetail.configure.workspaceFiles.operationFailed']))
    }
  }

  const startCreate = (type: DraftEntry['type'], parentPath = '') => {
    const parent = tree.getItemInstance(parentPath || ROOT_ID)
    if (!parent.isExpanded()) parent.expand()
    setDraftEntry({ parentPath, type })
    setDraftName('')
    setDraftError(undefined)
  }

  const uploadFiles = async (files: File[], parentPath = '') => {
    if (!files.length) return
    await onUpload(parentPath, files)
    await tree.getItemInstance(parentPath || ROOT_ID).invalidateChildrenIds(true)
  }

  const safelyUploadFiles = (files: File[], parentPath = '') =>
    uploadFiles(files, parentPath).catch(() => undefined)

  const parentPathForEntry = (entry?: WorkspaceEntryResponse) =>
    entry?.type === 'directory' ? entry.path : entry ? getWorkspaceParentPath(entry.path) : ''
  const contextParentPath = parentPathForEntry(contextEntry)
  const focusedParentPath = parentPathForEntry(
    focusedPath ? tree.getItemInstance(focusedPath).getItemData() : undefined,
  )
  // The headless-tree keeps each directory's loaded `childrenIds` list in an
  // internal ref keyed by item id (the path). Deleting a directory only
  // re-fetches the *parent's* children list; the deleted directory's own cached
  // `childrenIds` survive. Recreating a directory under the same path then
  // resolves to that stale list — ghost files reappear, and clicking one 404s.
  // Clear only the children cache for the deleted subtree (never its `itemData`,
  // which would make the still-rendered item reload and report "entry not
  // found"), then let the parent's own `invalidateChildrenIds` refresh the tree.
  const clearTreeSubtree = (path: string) => {
    for (const visibleItem of tree.getItems()) {
      if (visibleItem.getId() === ROOT_ID || !isPathInSubtree(visibleItem.getId(), path)) continue
      visibleItem.updateCachedChildrenIds([], true)
    }
    tree.getItemInstance(path).updateCachedChildrenIds([], true)
  }

  const reloadTree = async () => {
    setLoadError(undefined)
    const loadedDirectoryIds = tree
      .getItems()
      .filter((item) => item.isFolder())
      .map((item) => item.getId())
      .sort((left, right) => left.split('/').length - right.split('/').length)

    await onRefresh()
    await tree.getRootItem().invalidateChildrenIds()

    for (const itemId of loadedDirectoryIds) {
      const itemStillExists = tree.getItems().some((item) => item.getId() === itemId)
      if (!itemStillExists) continue
      await tree.getItemInstance(itemId).invalidateChildrenIds()
    }

    const focusedPath = focusedPathRef.current
    const focusedStillExists =
      focusedPath && tree.getItems().some((item) => item.getId() === focusedPath)
    if (!focusedStillExists) {
      setFocusedPath(undefined)
      tree.setSelectedItems([])
    }
  }

  useImperativeHandle(controllerRef, () => ({ reloadTree }))

  const retryLoad = async () => {
    await reloadTree().catch(async (error: unknown) => {
      setLoadError(await workspaceLoadError(error))
    })
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="flex h-9 shrink-0 items-center gap-0.5 px-2">
        <strong className="min-w-0 flex-1 truncate system-xs-semibold-uppercase text-text-secondary">
          {t(($) => $['agentDetail.configure.workspaceFiles.title'])}
        </strong>
        {!readOnly && (
          <>
            <button
              type="button"
              className="rounded p-1 text-text-tertiary hover:bg-state-base-hover hover:text-text-secondary"
              aria-label={t(($) => $['agentDetail.configure.workspaceFiles.newFile'])}
              onClick={() => startCreate('file', focusedParentPath)}
            >
              <ExplorerActionIcon className="i-ri-file-add-line" />
            </button>
            <button
              type="button"
              className="rounded p-1 text-text-tertiary hover:bg-state-base-hover hover:text-text-secondary"
              aria-label={t(($) => $['agentDetail.configure.workspaceFiles.newDirectory'])}
              onClick={() => startCreate('directory', focusedParentPath)}
            >
              <ExplorerActionIcon className="i-ri-folder-add-line" />
            </button>
            <button
              type="button"
              className="rounded p-1 text-text-tertiary hover:bg-state-base-hover hover:text-text-secondary"
              aria-label={t(($) => $['agentDetail.configure.workspaceFiles.upload'])}
              onClick={() => {
                uploadInputRef.current?.setAttribute('data-parent-path', '')
                uploadInputRef.current?.click()
              }}
            >
              <ExplorerActionIcon className="i-ri-upload-2-line" />
            </button>
            <input
              ref={uploadInputRef}
              type="file"
              multiple
              hidden
              onChange={(event) => {
                const parentPath = event.currentTarget.dataset.parentPath ?? ''
                void safelyUploadFiles([...(event.currentTarget.files ?? [])], parentPath)
                event.currentTarget.value = ''
                delete event.currentTarget.dataset.parentPath
              }}
            />
          </>
        )}
        <button
          type="button"
          className="rounded p-1 text-text-tertiary hover:bg-state-base-hover hover:text-text-secondary"
          aria-label={t(($) => $['agentDetail.configure.workspaceFiles.refresh'])}
          onClick={() => {
            void retryLoad()
          }}
        >
          <ExplorerActionIcon className="i-ri-refresh-line" />
        </button>
      </div>

      <ContextMenu
        onOpenChange={(open) => {
          if (!open) setContextEntry(undefined)
        }}
      >
        <ContextMenuTrigger
          render={
            <div
              {...tree.getContainerProps(
                t(($) => $['agentDetail.configure.workspaceFiles.treeLabel']),
              )}
              role="tree"
              tabIndex={0}
              className="min-h-0 flex-1 overflow-auto py-1 outline-hidden"
              onClick={(event) => {
                if (event.target !== event.currentTarget) return
                setFocusedPath(undefined)
                tree.setSelectedItems([])
                event.currentTarget.focus()
              }}
              onKeyDown={(event) => {
                if (event.key === 'Escape' && event.target === event.currentTarget) {
                  setFocusedPath(undefined)
                  tree.setSelectedItems([])
                }
              }}
              onContextMenu={(event) => {
                if (event.target === event.currentTarget) setContextEntry(undefined)
              }}
            />
          }
        >
          <AssistiveTreeDescription tree={tree} />
          {loadError && (
            <div className="mx-2 my-1 rounded-md bg-background-section-burn px-2 py-2 system-xs-regular text-text-secondary">
              <p>
                {t(
                  ($) =>
                    $[
                      loadError === 'initializing'
                        ? 'agentDetail.configure.workspaceFiles.errorInitializing'
                        : loadError === 'unavailable'
                          ? 'agentDetail.configure.workspaceFiles.errorUnavailable'
                          : 'agentDetail.configure.workspaceFiles.operationFailed'
                    ],
                )}
              </p>
              <button
                type="button"
                className="mt-1 text-text-accent"
                onClick={() => void retryLoad()}
              >
                {t(($) => $['agentDetail.configure.workspaceFiles.reload'])}
              </button>
            </div>
          )}
          {draftEntry?.parentPath === '' && (
            <form className="px-2 py-0.5" onSubmit={createEntry}>
              <input
                // oxlint-disable-next-line jsx-a11y/no-autofocus
                autoFocus
                value={draftName}
                onChange={(event) => setDraftName(event.target.value)}
                onBlur={() => !draftName && setDraftEntry(undefined)}
                onKeyDown={(event) => {
                  if (event.key === 'Escape') setDraftEntry(undefined)
                }}
                aria-label={t(
                  ($) =>
                    $[
                      draftEntry.type === 'file'
                        ? 'agentDetail.configure.workspaceFiles.newFile'
                        : 'agentDetail.configure.workspaceFiles.newDirectory'
                    ],
                )}
                className="h-6 w-full rounded border border-components-input-border-active bg-components-input-bg-normal px-2 system-xs-regular text-text-primary outline-hidden"
              />
              {draftError && (
                <span className="block px-1 py-0.5 system-xs-regular text-text-destructive">
                  {draftError}
                </span>
              )}
            </form>
          )}
          {tree.getItems().map((item) => {
            const entry = item.getItemData()
            const isPendingDelete = pendingDelete?.entry.path === entry.path
            return (
              <div key={item.getId()}>
                {item.isRenaming() ? (
                  <input
                    {...item.getRenameInputProps()}
                    aria-label={t(($) => $['agentDetail.configure.workspaceFiles.rename'])}
                    style={{ marginInlineStart: item.getItemMeta().level * INDENT + 28 }}
                    className="h-6 max-w-[calc(100%-2rem)] min-w-0 rounded border border-components-input-border-active bg-components-input-bg-normal px-1 system-xs-regular text-text-primary outline-hidden"
                  />
                ) : (
                  <button
                    {...item.getProps()}
                    type="button"
                    data-selected={focusedPath === entry.path || undefined}
                    data-drop-target={item.isUnorderedDragTarget() || undefined}
                    className="group/file-tree-row flex h-6 w-full min-w-0 items-center rounded-sm pe-2 text-start outline-hidden hover:bg-state-base-hover focus-visible:inset-ring-1 focus-visible:inset-ring-state-accent-solid data-[drop-target]:bg-state-accent-hover data-[selected]:bg-state-base-active"
                    style={{ paddingInlineStart: item.getItemMeta().level * INDENT + 4 }}
                    onContextMenu={() => {
                      setContextEntry(entry)
                      item.setFocused()
                    }}
                  >
                    {item.isFolder() && (
                      <span
                        aria-hidden
                        className={`${item.isExpanded() ? 'i-ri-arrow-down-s-line' : 'i-ri-arrow-right-s-line'} size-4 shrink-0 text-text-tertiary`}
                      />
                    )}
                    {!item.isFolder() && <span className="w-4 shrink-0" />}
                    {!item.isFolder() && <FileTreeIcon type={getFileIconType(entry.name)} />}
                    <FileTreeLabel>{entry.name}</FileTreeLabel>
                  </button>
                )}
                {draftEntry?.parentPath === entry.path && (
                  <form
                    style={{ paddingInlineStart: (item.getItemMeta().level + 1) * INDENT + 4 }}
                    className="py-0.5 pe-2"
                    onSubmit={createEntry}
                  >
                    <input
                      // oxlint-disable-next-line jsx-a11y/no-autofocus
                      autoFocus
                      value={draftName}
                      onChange={(event) => setDraftName(event.target.value)}
                      onBlur={() => !draftName && setDraftEntry(undefined)}
                      onKeyDown={(event) => {
                        if (event.key === 'Escape') setDraftEntry(undefined)
                      }}
                      aria-label={t(
                        ($) =>
                          $[
                            draftEntry.type === 'file'
                              ? 'agentDetail.configure.workspaceFiles.newFile'
                              : 'agentDetail.configure.workspaceFiles.newDirectory'
                          ],
                      )}
                      className="h-6 w-full rounded border border-components-input-border-active bg-components-input-bg-normal px-2 system-xs-regular text-text-primary outline-hidden"
                    />
                    {draftError && (
                      <span className="block py-0.5 system-xs-regular text-text-destructive">
                        {draftError}
                      </span>
                    )}
                  </form>
                )}
                {isPendingDelete && (
                  <div className="mx-2 my-1 flex items-center gap-2 rounded-md bg-background-section-burn px-2 py-1.5 system-xs-regular text-text-secondary">
                    <span className="min-w-0 flex-1 truncate">
                      {t(
                        ($) =>
                          $[
                            pendingDelete?.recursive
                              ? 'agentDetail.configure.workspaceFiles.deleteRecursiveConfirm'
                              : 'agentDetail.configure.workspaceFiles.deleteConfirm'
                          ],
                        { path: entry.path },
                      )}
                    </span>
                    <button
                      type="button"
                      className="text-text-tertiary"
                      onClick={() => setPendingDelete(undefined)}
                    >
                      {t(($) => $['agentDetail.configure.workspaceFiles.cancel'])}
                    </button>
                    <button
                      type="button"
                      className="text-text-destructive"
                      onClick={() => {
                        const parent = item.getParent()
                        void onDelete(entry, pendingDelete?.recursive ?? false)
                          .then(async () => {
                            setFocusedPath(undefined)
                            tree.setSelectedItems([])
                            if (entry.type === 'directory') clearTreeSubtree(entry.path)
                            await parent?.invalidateChildrenIds(true)
                            setPendingDelete(undefined)
                          })
                          .catch(async (error: unknown) => {
                            if (
                              entry.type === 'directory' &&
                              error instanceof Response &&
                              (
                                (await error
                                  .clone()
                                  .json()
                                  .catch(() => ({}))) as { code?: string }
                              ).code === 'workspace_directory_not_empty'
                            )
                              setPendingDelete({ entry, recursive: true })
                          })
                      }}
                    >
                      {t(($) => $['agentDetail.configure.workspaceFiles.delete'])}
                    </button>
                  </div>
                )}
              </div>
            )
          })}
          <div
            className="pointer-events-none absolute h-0.5 bg-components-dropzone-bg-accent"
            style={tree.getDragLineStyle()}
          />
        </ContextMenuTrigger>
        <ContextMenuContent>
          {!readOnly && (
            <>
              <ContextMenuItem onClick={() => startCreate('file', contextParentPath)}>
                {t(($) => $['agentDetail.configure.workspaceFiles.newFile'])}
              </ContextMenuItem>
              <ContextMenuItem onClick={() => startCreate('directory', contextParentPath)}>
                {t(($) => $['agentDetail.configure.workspaceFiles.newDirectory'])}
              </ContextMenuItem>
              <ContextMenuItem
                onClick={() => {
                  uploadInputRef.current?.setAttribute('data-parent-path', contextParentPath)
                  uploadInputRef.current?.click()
                }}
              >
                {t(($) => $['agentDetail.configure.workspaceFiles.upload'])}
              </ContextMenuItem>
            </>
          )}
          {contextEntry && !readOnly && (
            <>
              <ContextMenuSeparator />
              <ContextMenuItem
                onClick={() => tree.getItemInstance(contextEntry.path).startRenaming()}
              >
                {t(($) => $['agentDetail.configure.workspaceFiles.rename'])}
              </ContextMenuItem>
              <ContextMenuItem
                variant="destructive"
                disabled={
                  !!dirtyPath &&
                  (dirtyPath === contextEntry.path || dirtyPath.startsWith(`${contextEntry.path}/`))
                }
                onClick={() =>
                  setPendingDelete({
                    entry: contextEntry,
                    recursive: contextEntry.type === 'directory',
                  })
                }
              >
                {t(($) => $['agentDetail.configure.workspaceFiles.delete'])}
              </ContextMenuItem>
            </>
          )}
        </ContextMenuContent>
      </ContextMenu>
    </div>
  )
}
