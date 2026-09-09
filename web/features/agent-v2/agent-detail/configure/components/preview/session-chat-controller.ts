import type { OnSend } from '@/app/components/base/chat/types'

// The imperative handle a right-panel chat surface exposes to its parent
// (composer). It is the shared control contract across both chat surfaces — the
// legacy chat-messages conversation and the App-runtime session chat — because
// the composer holds one ref that it forwards to whichever surface the panel
// renders. Kept in this dependency-free type module so neither surface has to
// import the other to share the type.
export type AgentPreviewChatController = {
  send: OnSend
  stop: () => void
  // Preview (App runtime) restart: create a fresh session and clear history.
  // Build mode leaves this unset and restarts via the debug-conversation refresh.
  restart?: () => void
}
