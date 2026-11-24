'use client'

import {
  AlertDialog,
  AlertDialogActions,
  AlertDialogCancelButton,
  AlertDialogConfirmButton,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogTitle,
} from '@langgenius/dify-ui/alert-dialog'

export type CatalogDeleteTarget = {
  id: string
  label: string
  version: string
  closeDetail?: boolean
}

type CatalogDeleteConfirmProps = {
  target: CatalogDeleteTarget | null
  deleting: boolean
  onClose: () => void
  onConfirm: () => void
}

export function CatalogDeleteConfirm({ target, deleting, onClose, onConfirm }: CatalogDeleteConfirmProps) {
  return (
    <AlertDialog
      open={target != null}
      onOpenChange={(open) => {
        if (!open && !deleting) onClose()
      }}
    >
      <AlertDialogContent>
        <div className="flex flex-col gap-2 px-6 pt-6 pb-4">
          <AlertDialogTitle className="title-2xl-semi-bold text-text-primary">
            删除版本
          </AlertDialogTitle>
          <AlertDialogDescription className="system-md-regular text-text-tertiary">
            删除后
            <span className="system-md-semibold text-text-secondary">{target ? ` ${target.label} v${target.version} ` : ' '}</span>
            会从内部目录移除。已经安装到工作空间的插件不会卸掉。
          </AlertDialogDescription>
        </div>
        <AlertDialogActions>
          <AlertDialogCancelButton disabled={deleting}>取消</AlertDialogCancelButton>
          <AlertDialogConfirmButton loading={deleting} disabled={deleting} onClick={onConfirm}>
            删除
          </AlertDialogConfirmButton>
        </AlertDialogActions>
      </AlertDialogContent>
    </AlertDialog>
  )
}
