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

/** 名下应用列表（恢复面板的应用区）；与检查表解耦，独立复用范围限恢复面板。 */
function NodeAppsList({
  apps,
  loading,
  error,
}: {
  apps: NodeAppItem[]
  loading: boolean
  error?: boolean
}) {
  const { t } = useTranslation('agentNodes')

  if (loading) {
    return (
      <p className="rounded-lg border border-dashed border-divider-deep p-4 text-center system-sm-regular text-text-tertiary">
        {t(($) => $['migrate.appsLoading'])}
      </p>
    )
  }
  if (error) {
    return (
      <p
        role="alert"
        className="rounded-lg border border-dashed border-divider-deep p-4 text-center system-sm-regular text-text-destructive"
      >
        {t(($) => $['migrate.appsError'])}
      </p>
    )
  }
  if (apps.length === 0) {
    return (
      <p className="rounded-lg border border-dashed border-divider-deep p-4 text-center system-sm-regular text-text-tertiary">
        {t(($) => $['migrate.appsEmpty'])}
      </p>
    )
  }
  return (
    <ul className="flex flex-col gap-1">
      {apps.map((app) => (
        <li
          key={app.app_id}
          className="flex min-w-0 items-baseline gap-2 rounded-lg border-[0.5px] border-components-panel-border px-3 py-2"
        >
          <span className="truncate system-sm-medium text-text-primary">
            {app.name ?? app.app_id}
          </span>
          {app.name && (
            <span className="truncate system-xs-regular text-text-tertiary">{app.app_id}</span>
          )}
        </li>
      ))}
    </ul>
  )
}

/**
 * 单个 (app, role) 的恢复快照区（FR-6 修订版：快照列表 + 单选恢复 + 二次确认 + loading）。
 * 每个 (app, role) 独立的快照查询与恢复状态；控制面未配 OSS 凭证时呈现「未启用备份」，
 * 不展示错误堆栈。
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
  const [selectedKey, setSelectedKey] = useState<string | null>(null)
  const [confirmOpen, setConfirmOpen] = useState(false)
  const [restoreError, setRestoreError] = useState<string | null>(null)
  const [restoreDone, setRestoreDone] = useState<RestoreWorkspaceBackupResponse | null>(null)

  const snapshots = data?.snapshots ?? []
  const roleLabelKey = role === 'preview' ? 'backup.rolePreview' : 'backup.rolePublished'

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
    <section className="flex flex-col gap-2 rounded-lg border-[0.5px] border-components-panel-border px-3 py-2">
      <div className="flex min-w-0 items-baseline gap-2">
        <span className="truncate system-sm-medium text-text-primary">
          {app.name ?? app.app_id}
        </span>
        <span className="system-xs-regular text-text-tertiary">{t(($) => $[roleLabelKey])}</span>
      </div>

      {isPending && (
        <p className="system-xs-regular text-text-tertiary">
          {t(($) => $['backup.snapshotsLoading'])}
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

      {data?.enabled && snapshots.length > 0 && !restoreDone && (
        <>
          <RadioGroup
            value={selectedKey ?? ''}
            onValueChange={(value) => setSelectedKey(value)}
            aria-label={t(($) => $[roleLabelKey])}
            className="flex-col items-stretch gap-1"
          >
            {snapshots.map((snapshot) => (
              <RadioItem
                key={snapshot.snapshot_key}
                value={snapshot.snapshot_key}
                disabled={restoreMutation.isPending}
                className="flex w-full cursor-pointer items-start gap-2 rounded-lg border-[0.5px] border-components-panel-border px-3 py-2 text-left outline-hidden focus-visible:ring-2 focus-visible:ring-state-accent-solid data-checked:border-state-accent-solid data-checked:bg-state-accent-hover data-disabled:cursor-not-allowed data-disabled:opacity-60"
              >
                <span className="min-w-0">
                  <span className="block truncate system-sm-medium text-text-primary">
                    {snapshot.time}
                  </span>
                  <span className="block system-xs-regular text-text-tertiary">
                    {formatFileSize(snapshot.size_bytes)}
                  </span>
                </span>
              </RadioItem>
            ))}
          </RadioGroup>
          <div>
            <Button
              variant="secondary"
              size="small"
              disabled={!selectedKey || restoreMutation.isPending}
              loading={restoreMutation.isPending}
              onClick={openConfirm}
            >
              {t(($) => $['migrate.restoreAction'])}
            </Button>
          </div>
        </>
      )}

      {restoreDone && (
        <div role="status" className="flex flex-col gap-0.5">
          <p className="system-xs-regular text-text-success">
            {t(($) => $['backup.restoreSuccess'])}
          </p>
          {restoreDone.repaired_files.length > 0 && (
            <p className="system-xs-regular text-text-tertiary">
              <span>{t(($) => $['backup.repairedFiles'])}</span>
              {' · '}
              {restoreDone.repaired_files.length}
            </p>
          )}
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
          <DialogTitle className="title-2xl-semi-bold text-text-primary">
            {t(($) => $['restore.title'])}
          </DialogTitle>
          <DialogDescription className="mt-1 system-sm-regular text-text-tertiary">
            {node.display_name}
            {' · '}
            {node.node_id}
          </DialogDescription>
        </div>

        <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto px-6 pb-2">
          <h4 className="system-sm-semibold text-text-secondary">
            {t(($) => $['migrate.appsTitle'])}
          </h4>
          <NodeAppsList apps={apps} loading={appsPending} error={appsError} />
          {!appsPending && singleApp && (
            <>
              {(['preview', 'published'] as const).map((role) => (
                <AppRoleRestoreSection
                  key={`${singleApp.app_id}:${role}`}
                  nodeId={node.node_id}
                  app={singleApp}
                  role={role}
                />
              ))}
            </>
          )}
          {/* 多应用按 tab 展开,避免线性堆叠出超长滚动区(2026-11-18 页面反馈) */}
          {!appsPending && apps.length > 1 && (
            <Tabs defaultValue={apps[0]?.app_id} className="flex flex-col">
              <TabsList className="gap-3 overflow-x-auto">
                {apps.map((app) => (
                  <TabsTab key={app.app_id} value={app.app_id} className="whitespace-nowrap">
                    {app.name ?? app.app_id}
                  </TabsTab>
                ))}
              </TabsList>
              {apps.map((app) => (
                <TabsPanel key={app.app_id} value={app.app_id} className="mt-3 flex flex-col gap-3">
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
