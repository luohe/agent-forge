'use client'

import type { RestoreWorkspaceBackupResponse, WorkspaceBackupRuntimeRole } from '@/service/agent-workspace-backup'
import type { LogicalNodeView, NodeAppItem } from '../models'
import { Button } from '@langgenius/dify-ui/button'
import {
  Dialog,
  DialogCloseButton,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from '@langgenius/dify-ui/dialog'
import { RadioGroup, RadioItem } from '@langgenius/dify-ui/radio'
import { Tabs, TabsList, TabsPanel, TabsTab } from '@langgenius/dify-ui/tabs'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import {
  parseWorkspaceBackupError,
  useBackupProgress,
  useBackupSnapshots,
  useRestoreWorkspaceBackup,
} from '@/service/agent-workspace-backup'
import { formatFileSize } from '@/utils/format'
import { useNodeApps } from '../hooks/use-node-apps'
import { ConfirmDialog } from './confirm-dialog'

/** 恢复错误的结构化错误码映射（契约 §3.2 错误表）；读不到回通用文案。 */
const restoreErrorKey = (
  code?: string,
):
  | 'backup.errorNotEnabled'
  | 'backup.errorRestoreInProgress'
  | 'backup.errorContainerRunning'
  | 'backup.errorInvalidSnapshot'
  | 'backup.errorSnapshotNotFound'
  | 'backup.errorRestoreGeneric' => {
  switch (code) {
    case 'backup_not_enabled':
      return 'backup.errorNotEnabled'
    case 'restore_in_progress':
      return 'backup.errorRestoreInProgress'
    case 'container_running':
      return 'backup.errorContainerRunning'
    case 'invalid_snapshot_key':
      return 'backup.errorInvalidSnapshot'
    case 'snapshot_not_found':
      return 'backup.errorSnapshotNotFound'
    default:
      return 'backup.errorRestoreGeneric'
  }
}

/**
 * 单个 (app, role) 的恢复快照区（FR-6 修订版：快照列表 + 单选恢复 + 二次确认 + loading）。
 * 每个 (app, role) 独立的快照查询与恢复状态；控制面未配 OSS 凭证时呈现「未启用备份」，
 * 不展示错误堆栈。角色名作为区头，恢复动作内联在区头右侧，快照行时间/大小左右排。
 */
function AppRoleRestoreSection({
  nodeId,
  app,
  role,
}: {
  nodeId: string
  app: NodeAppItem
  role: WorkspaceBackupRuntimeRole
}) {
  const { t } = useTranslation('agentNodes')
  const { data, isPending, isError } = useBackupSnapshots(nodeId, app.app_id, role)
  const restoreMutation = useRestoreWorkspaceBackup()
  const { data: progressData } = useBackupProgress(nodeId)
  const [selectedKey, setSelectedKey] = useState<string | null>(null)
  const [confirmOpen, setConfirmOpen] = useState(false)
  const [restoreError, setRestoreError] = useState<string | null>(null)
  const [restoreDone, setRestoreDone] = useState<RestoreWorkspaceBackupResponse | null>(null)

  const snapshots = data?.snapshots ?? []
  const roleLabelKey = role === 'preview' ? 'backup.rolePreview' : 'backup.rolePublished'
  const canRestore = data?.enabled && snapshots.length > 0 && !restoreDone
  const itemProgress = progressData?.items?.find(
    (item) => item.app_id === app.app_id && item.role === role,
  )

  const openConfirm = () => {
    if (!selectedKey) return
    setRestoreError(null)
    setConfirmOpen(true)
  }

  const handleRestore = () => {
    if (!selectedKey) return
    setRestoreError(null)
    restoreMutation.mutate(
      { nodeId, appId: app.app_id, role, snapshotKey: selectedKey },
      {
        onSuccess: (result) => {
          setConfirmOpen(false)
          setRestoreDone(result)
          setSelectedKey(null)
        },
        onError: (error) => {
          void (async () => {
            const parsed = await parseWorkspaceBackupError(error)
            setRestoreError(t(($) => $[restoreErrorKey(parsed?.code)]))
          })()
        },
      },
    )
  }

  return (
    <section className="flex flex-col gap-2">
      <div className="flex items-center justify-between gap-3">
        <span className="system-xs-semibold uppercase tracking-wider text-text-tertiary">
          {t(($) => $[roleLabelKey])}
        </span>
        {canRestore && (
          <Button
            variant="secondary"
            size="small"
            disabled={!selectedKey || restoreMutation.isPending}
            loading={restoreMutation.isPending}
            onClick={openConfirm}
          >
            {t(($) => $['migrate.restoreAction'])}
          </Button>
        )}
      </div>

      {isPending && (
        <p className="system-xs-regular text-text-tertiary">
          {t(($) => $['backup.snapshotsLoading'])}
        </p>
      )}
      {restoreMutation.isPending && itemProgress && (
        <p className="system-xs-regular tabular-nums text-text-tertiary">
          <span aria-hidden className="i-ri-loader-4-line mr-1 inline-block size-3.5 animate-spin align-middle text-text-accent" />
          {itemProgress.phase === 'extract'
            ? t(($) => $['backup.phaseExtract'])
            : (
                <>
                  {t(($) => $[itemProgress.phase === 'download' ? 'backup.phaseDownload' : 'backup.phaseUpload'])}
                  {itemProgress.total_bytes > 0
                    ? ` ${Math.round((itemProgress.done_bytes / itemProgress.total_bytes) * 100)}%`
                    : ''}
                </>
              )}
        </p>
      )}
      {!isPending && isError && (
        <p role="alert" className="system-xs-regular text-text-destructive">
          {t(($) => $['backup.snapshotsError'])}
        </p>
      )}
      {!isPending && data && !data.enabled && (
        <p className="system-xs-regular text-text-tertiary">{t(($) => $['backup.notEnabled'])}</p>
      )}
      {!isPending && data?.enabled && snapshots.length === 0 && (
        <p className="system-xs-regular text-text-tertiary">
          {t(($) => $['backup.snapshotsEmpty'])}
        </p>
      )}

      {canRestore && (
        <RadioGroup
          value={selectedKey ?? ''}
          onValueChange={(value) => setSelectedKey(value)}
          aria-label={t(($) => $[roleLabelKey])}
          className="flex-col items-stretch gap-1.5"
        >
          {snapshots.map((snapshot) => (
            <RadioItem
              key={snapshot.snapshot_key}
              value={snapshot.snapshot_key}
              disabled={restoreMutation.isPending}
              className="flex w-full cursor-pointer items-center justify-between gap-3 rounded-lg border-[0.5px] border-components-panel-border px-3 py-2 text-left outline-hidden focus-visible:ring-2 focus-visible:ring-state-accent-solid data-checked:border-state-accent-solid data-checked:bg-state-accent-hover data-disabled:cursor-not-allowed data-disabled:opacity-60"
            >
              <span className="min-w-0 truncate tabular-nums system-sm-medium text-text-primary">
                {snapshot.time}
              </span>
              <span className="shrink-0 tabular-nums system-xs-regular text-text-tertiary">
                {formatFileSize(snapshot.size_bytes)}
              </span>
            </RadioItem>
          ))}
        </RadioGroup>
      )}

      {restoreDone && (
        <div role="status" className="flex flex-col gap-0.5">
          <p className="system-xs-regular text-text-success">
            {t(($) => $['backup.restoreSuccess'])}
          </p>
        </div>
      )}

      <ConfirmDialog
        open={confirmOpen}
        title={t(($) => $['backup.restoreConfirm.title'])}
        description={t(($) => $['backup.restoreConfirm.description'])}
        confirmText={t(($) => $['backup.restoreConfirm.confirm'])}
        loading={restoreMutation.isPending}
        errorText={restoreError}
        onConfirm={handleRestore}
        onClose={() => setConfirmOpen(false)}
      />
    </section>
  )
}

export type RestoreWorkspacePanelProps = {
  node: LogicalNodeView
  open: boolean
  onClose: () => void
}

/**
 * 恢复工作区面板（决策 D5：恢复从换机向导独立化）。
 * 列出绑定节点名下 app×role 的快照并逐区恢复；快照列表走账本为权威的服务端契约，
 * 解绑/重绑后同一逻辑 node_id 的历史快照仍可列可见。
 */
export function RestoreWorkspacePanel({ node, open, onClose }: RestoreWorkspacePanelProps) {
  const { t } = useTranslation('agentNodes')
  const { data: appsData, isPending: appsPending, isError: appsError } = useNodeApps(node.node_id)
  const apps = appsData?.apps ?? []
  const singleApp = apps.length === 1 ? apps[0] : null

  return (
    <Dialog
      open={open}
      onOpenChange={(nextOpen) => {
        if (!nextOpen) onClose()
      }}
    >
      <DialogContent className="flex max-h-[calc(100dvh-2rem)] w-130 max-w-[calc(100vw-2rem)] flex-col overflow-hidden! p-0!">
        <DialogCloseButton className="top-5 right-5" />
        <div className="shrink-0 pt-6 pr-14 pb-3 pl-6">
          <DialogTitle className="system-md-semibold text-text-primary">
            {t(($) => $['restore.title'])}
          </DialogTitle>
          <DialogDescription className="mt-1 system-sm-regular text-text-tertiary">
            {node.display_name}
            {' · '}
            {node.node_id}
          </DialogDescription>
        </div>

        <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto px-6 pb-2">
          {appsPending && (
            <p className="system-xs-regular text-text-tertiary">{t(($) => $['migrate.appsLoading'])}</p>
          )}
          {!appsPending && appsError && (
            <p role="alert" className="system-xs-regular text-text-destructive">
              {t(($) => $['migrate.appsError'])}
            </p>
          )}
          {!appsPending && !appsError && apps.length === 0 && (
            <p className="system-xs-regular text-text-tertiary">{t(($) => $['migrate.appsEmpty'])}</p>
          )}
          {!appsPending && !appsError && singleApp && (
            <div className="flex flex-col gap-4">
              {(['preview', 'published'] as const).map((role) => (
                <AppRoleRestoreSection
                  key={`${singleApp.app_id}:${role}`}
                  nodeId={node.node_id}
                  app={singleApp}
                  role={role}
                />
              ))}
            </div>
          )}
          {/* 多应用按 tab 展开,避免线性堆叠出超长滚动区(2026-11-18 页面反馈) */}
          {!appsPending && !appsError && apps.length > 1 && (
            <Tabs defaultValue={apps[0]?.app_id} className="flex flex-col">
              <TabsList className="gap-3 overflow-x-auto">
                {apps.map((app) => (
                  <TabsTab key={app.app_id} value={app.app_id} className="whitespace-nowrap system-sm-medium!">
                    {app.name ?? app.app_id}
                  </TabsTab>
                ))}
              </TabsList>
              {apps.map((app) => (
                <TabsPanel key={app.app_id} value={app.app_id} className="mt-4 flex flex-col gap-4">
                  {(['preview', 'published'] as const).map((role) => (
                    <AppRoleRestoreSection
                      key={`${app.app_id}:${role}`}
                      nodeId={node.node_id}
                      app={app}
                      role={role}
                    />
                  ))}
                </TabsPanel>
              ))}
            </Tabs>
          )}
        </div>

        <p className="shrink-0 px-6 pt-3 pb-6 system-xs-regular text-text-tertiary">
          {t(($) => $['migrate.attachmentsNote'])}
        </p>
      </DialogContent>
    </Dialog>
  )
}
