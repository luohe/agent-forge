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
import { Button } from '@langgenius/dify-ui/button'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@langgenius/dify-ui/dialog'
import { Input } from '@langgenius/dify-ui/input'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectItemText,
  SelectTrigger,
  SelectValue,
} from '@langgenius/dify-ui/select'
import { useTranslation } from 'react-i18next'

type InputDialogProps = {
  open: boolean
  title: string
  value: string
  error?: string
  pending?: boolean
  onValueChange: (value: string) => void
  onCancel: () => void
  onConfirm: () => void
}

export function WorkspaceInputDialog({
  open,
  title,
  value,
  error,
  pending = false,
  onValueChange,
  onCancel,
  onConfirm,
}: InputDialogProps) {
  const { t } = useTranslation('common')
  return (
    <Dialog open={open} onOpenChange={(next) => !next && onCancel()}>
      <DialogContent className="w-120 rounded-2xl p-6">
        <DialogTitle>{title}</DialogTitle>
        <DialogDescription className="sr-only">{title}</DialogDescription>
        <form
          onSubmit={(event) => {
            event.preventDefault()
            if (!pending) onConfirm()
          }}
        >
          <label className="sr-only" htmlFor="workspace-action-input">
            {title}
          </label>
          <Input
            id="workspace-action-input"
            disabled={pending}
            aria-invalid={!!error}
            aria-describedby={error ? 'workspace-action-error' : undefined}
            value={value}
            onChange={(event) => onValueChange(event.target.value)}
          />
          {error && (
            <p id="workspace-action-error" role="alert" className="mt-2 text-text-destructive">
              {error}
            </p>
          )}
          <div className="mt-4 flex justify-end gap-2">
            <Button disabled={pending} variant="secondary" onClick={onCancel}>
              {t(($) => $['operation.cancel'])}
            </Button>
            <Button disabled={pending} type="submit" variant="primary">
              {t(($) => $['operation.confirm'])}
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  )
}

export function WorkspaceDirectorySelect({
  open,
  title,
  value,
  directories,
  error,
  pending = false,
  onValueChange,
  onCancel,
  onConfirm,
}: InputDialogProps & { directories: string[] }) {
  const { t } = useTranslation('common')
  return (
    <Dialog open={open} onOpenChange={(next) => !next && !pending && onCancel()}>
      <DialogContent className="w-120 rounded-2xl p-6">
        <DialogTitle>{title}</DialogTitle>
        <DialogDescription className="sr-only">{title}</DialogDescription>
        <Select value={value} onValueChange={(next) => onValueChange(next ?? '')}>
          <SelectTrigger aria-label={title} disabled={pending} className="mt-4 w-full">
            <SelectValue />
          </SelectTrigger>
          <SelectContent listProps={{ 'aria-label': title }}>
            {directories.map((path) => (
              <SelectItem key={path || 'root'} value={path}>
                <SelectItemText>{path || '/'}</SelectItemText>
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        {error && (
          <p role="alert" className="mt-2 text-text-destructive">
            {error}
          </p>
        )}
        <div className="mt-4 flex justify-end gap-2">
          <Button disabled={pending} variant="secondary" onClick={onCancel}>
            {t(($) => $['operation.cancel'])}
          </Button>
          <Button disabled={pending} variant="primary" onClick={onConfirm}>
            {t(($) => $['operation.confirm'])}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  )
}

type ConfirmDialogProps = {
  open: boolean
  title: string
  description: string
  destructive?: boolean
  pending?: boolean
  onCancel: () => void
  onConfirm: () => void
}

export function WorkspaceConfirmDialog({
  open,
  title,
  description,
  destructive,
  pending = false,
  onCancel,
  onConfirm,
}: ConfirmDialogProps) {
  const { t } = useTranslation('common')
  return (
    <AlertDialog open={open} onOpenChange={(next) => !next && !pending && onCancel()}>
      <AlertDialogContent className="w-120 rounded-2xl p-6">
        <AlertDialogTitle>{title}</AlertDialogTitle>
        <AlertDialogDescription>{description}</AlertDialogDescription>
        <AlertDialogActions>
          <AlertDialogCancelButton disabled={pending} onClick={onCancel}>
            {t(($) => $['operation.cancel'])}
          </AlertDialogCancelButton>
          <AlertDialogConfirmButton
            disabled={pending}
            variant={destructive ? 'secondary-accent' : 'primary'}
            onClick={onConfirm}
          >
            {t(($) => $['operation.confirm'])}
          </AlertDialogConfirmButton>
        </AlertDialogActions>
      </AlertDialogContent>
    </AlertDialog>
  )
}
