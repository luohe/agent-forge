'use client'
import * as React from 'react'
import AuthenticatedLayout from '../../components/authenticated-layout'
import { PublishedAgentSessionChat } from './published-agent-session-chat'

const PublishedAgentSession = () => {
  return (
    <AuthenticatedLayout>
      <div className="h-full">
        <PublishedAgentSessionChat />
      </div>
    </AuthenticatedLayout>
  )
}

export default React.memo(PublishedAgentSession)
