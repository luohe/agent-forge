'use client'

import type { HunkTokens, ViewType } from 'react-diff-view'
import type { FileDiffModel } from './file-diff'
import { cn } from '@langgenius/dify-ui/cn'
import { Dialog, DialogCloseButton, DialogContent, DialogTitle } from '@langgenius/dify-ui/dialog'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Diff, Hunk } from 'react-diff-view'
import { useTranslation } from 'react-i18next'
import { highlightFileDiff } from './file-diff-highlight'
import styles from './file-diff-view.module.css'

// The dialog is 90vw wide, so a 1000px viewport gives its content about 900px for split mode.
const SPLIT_DIFF_MEDIA_QUERY = '(min-width: 1000px)'

function useSplitDiffLayout() {
  const [split, setSplit] = useState(() =>
    typeof window === 'undefined' || !window.matchMedia
      ? false
      : window.matchMedia(SPLIT_DIFF_MEDIA_QUERY).matches,
  )

  useEffect(() => {
    if (!window.matchMedia) return
    const query = window.matchMedia(SPLIT_DIFF_MEDIA_QUERY)
    const update = () => setSplit(query.matches)
    query.addEventListener('change', update)
    return () => query.removeEventListener('change', update)
  }, [])

  return split
}

function FileDiff({
  model,
  tokens,
  viewType,
  showGutter,
}: {
  model: FileDiffModel
  tokens: HunkTokens | null
  viewType: ViewType
  showGutter: boolean
}) {
  return (
    <div
      className={`${styles.surface} min-w-0 text-[11px]`}
      data-testid="edit-diff-content"
      data-view-type={viewType}
    >
      <Diff
        diffType={model.file.type}
        hunks={model.file.hunks}
        viewType={viewType}
        tokens={tokens}
        gutterType={showGutter ? 'default' : 'none'}
        renderToken={(token, renderDefault, index) =>
          token.type === 'shiki' ? (
            <span key={index} className={cn(token.className)} style={token.style}>
              {token.children?.map((child, childIndex) => renderDefault(child, childIndex))}
            </span>
          ) : (
            renderDefault(token, index)
          )
        }
      >
        {(hunks) => hunks.map((hunk) => <Hunk key={hunk.content} hunk={hunk} />)}
      </Diff>
    </div>
  )
}

export function FileDiffCard({
  model,
  showGutter = true,
}: {
  model: FileDiffModel
  showGutter?: boolean
}) {
  const { t } = useTranslation('agentV2')
  const [open, setOpen] = useState(false)
  const [tokens, setTokens] = useState<HunkTokens | null>(null)
  const triggerRef = useRef<HTMLDivElement>(null)
  const split = useSplitDiffLayout()

  useEffect(() => {
    let active = true
    void highlightFileDiff(model).then((value) => {
      if (active) setTokens(value)
    })
    return () => {
      active = false
    }
  }, [model])

  const summary = useMemo(
    () =>
      t(($) => $['agentDetail.configure.preview.editDiff.changes'], {
        additions: model.additions,
        deletions: model.deletions,
      }),
    [model.additions, model.deletions, t],
  )
  const openLabel = t(($) => $['agentDetail.configure.preview.editDiff.open'], {
    path: model.path,
  })
  const expandHint = t(($) => $['agentDetail.configure.preview.editDiff.expandHint'])

  const openUnlessSelecting = () => {
    if (!globalThis.getSelection?.()?.isCollapsed) return
    setOpen(true)
  }
  const handleOpenChange = useCallback((nextOpen: boolean) => {
    setOpen(nextOpen)
    if (!nextOpen) requestAnimationFrame(() => triggerRef.current?.focus())
  }, [])

  return (
    <>
      <div className="min-w-0 body-xs-regular text-text-tertiary" data-testid="preview-edit-diff">
        <div className="flex min-w-0 items-baseline justify-between gap-2">
          <div className="flex min-w-0 items-baseline gap-1.5 body-sm-medium text-text-primary">
            <span className="shrink-0">Edit</span>
            <span className="truncate body-sm-regular text-text-tertiary">{model.path}</span>
          </div>
          <span className="shrink-0 font-mono text-[11px]" aria-label={summary}>
            <span className="text-text-success">+{model.additions}</span>
            {' / '}
            <span className="text-text-destructive">-{model.deletions}</span>
          </span>
        </div>
        <div
          ref={triggerRef}
          role="button"
          tabIndex={0}
          aria-label={openLabel}
          onClick={openUnlessSelecting}
          onKeyDown={(event) => {
            if (event.key !== 'Enter' && event.key !== ' ' && event.key !== 'Space') return
            event.preventDefault()
            setOpen(true)
          }}
          className={`${styles.preview} mt-1 max-h-52 cursor-zoom-in overflow-hidden rounded-lg border border-divider-regular outline-hidden focus-visible:ring-2 focus-visible:ring-state-accent-solid`}
        >
          {!open ? (
            <FileDiff
              model={model}
              tokens={tokens}
              viewType={split ? 'split' : 'unified'}
              showGutter={showGutter}
            />
          ) : null}
          <span aria-hidden className={styles.expandHint}>
            {expandHint}
          </span>
        </div>
      </div>
      <Dialog open={open} onOpenChange={handleOpenChange}>
        <DialogContent className="flex h-[min(90dvh,900px)] w-[90vw] max-w-none flex-col overflow-hidden! p-0!">
          <header className="flex shrink-0 items-center justify-between gap-4 border-b border-divider-regular px-5 py-3 pr-14">
            <DialogTitle className="body-md-semibold min-w-0 truncate text-text-primary">
              {model.path}
            </DialogTitle>
            <span className="shrink-0 font-mono body-xs-regular" aria-label={summary}>
              <span className="text-text-success">+{model.additions}</span>
              {' / '}
              <span className="text-text-destructive">-{model.deletions}</span>
            </span>
          </header>
          <DialogCloseButton
            aria-label={t(($) => $['agentDetail.configure.preview.editDiff.close'])}
          />
          <div className="min-h-0 flex-1 overflow-auto bg-background-section p-2">
            <FileDiff
              model={model}
              tokens={tokens}
              viewType={split ? 'split' : 'unified'}
              showGutter={showGutter}
            />
          </div>
        </DialogContent>
      </Dialog>
    </>
  )
}
