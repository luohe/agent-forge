'use client'

import type { ReactNode } from 'react'
import { cn } from '@langgenius/dify-ui/cn'
import { Tooltip, TooltipContent, TooltipTrigger } from '@langgenius/dify-ui/tooltip'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'

type WorkspaceModule = 'sessions' | 'files'

type AgentWorkspaceShellProps = {
  conversation: (sidebarCollapsed: boolean, active: boolean) => ReactNode
  files: (sidebarCollapsed: boolean) => ReactNode
}

export function AgentWorkspaceShell({ conversation, files }: AgentWorkspaceShellProps) {
  const { t } = useTranslation('agentV2')
  const { t: tCommon } = useTranslation('common')
  const [activeModule, setActiveModule] = useState<WorkspaceModule>('sessions')
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false)
  const sessionLabel = t(($) => $['agentDetail.configure.preview.sessionList.title'])
  const filesLabel = t(($) => $['agentDetail.configure.workspaceFiles.title'])
  const searchLabel = tCommon(($) => $['operation.search'])
  const searchUnavailable = t(($) => $['agentDetail.configure.workspaceFiles.searchUnavailable'])

  const toggleModule = (module: WorkspaceModule) => {
    if (module === activeModule) {
      setSidebarCollapsed((collapsed) => !collapsed)
      return
    }
    setActiveModule(module)
    setSidebarCollapsed(false)
  }

  return (
    <div className="flex h-full min-h-0 min-w-0 overflow-hidden">
      <nav
        aria-label={t(($) => $['agentDetail.configure.workspaceFiles.modulesLabel'])}
        className="flex w-12 shrink-0 flex-col items-center gap-1 border-r border-divider-subtle bg-background-section py-2"
      >
        <button
          type="button"
          aria-label={sessionLabel}
          aria-current={activeModule === 'sessions' ? 'page' : undefined}
          className={cn(
            'flex size-8 items-center justify-center rounded-md focus-visible:ring-2 focus-visible:ring-state-accent-solid focus-visible:outline-hidden',
            activeModule === 'sessions'
              ? 'bg-state-base-active text-text-primary'
              : 'text-text-tertiary hover:bg-state-base-hover hover:text-text-secondary',
          )}
          onClick={() => toggleModule('sessions')}
        >
          <span aria-hidden className="i-ri-chat-3-line size-5" />
        </button>
        <button
          type="button"
          aria-label={filesLabel}
          aria-current={activeModule === 'files' ? 'page' : undefined}
          className={cn(
            'flex size-8 items-center justify-center rounded-md focus-visible:ring-2 focus-visible:ring-state-accent-solid focus-visible:outline-hidden',
            activeModule === 'files'
              ? 'bg-state-base-active text-text-primary'
              : 'text-text-tertiary hover:bg-state-base-hover hover:text-text-secondary',
          )}
          onClick={() => toggleModule('files')}
        >
          <span aria-hidden className="i-ri-folder-3-line size-5" />
        </button>
        <Tooltip>
          <TooltipTrigger
            aria-label={searchLabel}
            aria-disabled="true"
            className="flex size-8 cursor-not-allowed items-center justify-center rounded-md text-text-disabled focus-visible:ring-2 focus-visible:ring-state-accent-solid focus-visible:outline-hidden"
            onClick={(event) => event.preventDefault()}
          >
            <span aria-hidden className="i-ri-search-line size-5" />
          </TooltipTrigger>
          <TooltipContent>{searchUnavailable}</TooltipContent>
        </Tooltip>
      </nav>
      <div className="min-w-0 flex-1" hidden={activeModule !== 'sessions'}>
        {conversation(sidebarCollapsed, activeModule === 'sessions')}
      </div>
      <div className="min-w-0 flex-1" hidden={activeModule !== 'files'}>
        {files(sidebarCollapsed)}
      </div>
    </div>
  )
}
