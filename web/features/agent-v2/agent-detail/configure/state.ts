import { atom } from 'jotai'

export const agentConfigureShowChatFeaturesAtom = atom(false)
export const agentConfigureRightPanelSessionIdAtom = atom<string | null>(null)

export const agentConfigureScopedAtoms = [
  agentConfigureShowChatFeaturesAtom,
  agentConfigureRightPanelSessionIdAtom,
] as const
