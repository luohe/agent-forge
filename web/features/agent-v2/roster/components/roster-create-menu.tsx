'use client'

import { useState } from 'react'
import { CreateAppDropdown } from '@/app/components/app/create-app-dropdown'
import { CreateAgentDialog } from './create-agent-dialog'

export function RosterCreateMenu() {
  const [createDialogOpen, setCreateDialogOpen] = useState(false)

  return (
    <>
      <CreateAppDropdown onCreateBlank={() => setCreateDialogOpen(true)} />
      <CreateAgentDialog open={createDialogOpen} onOpenChange={setCreateDialogOpen} />
    </>
  )
}
