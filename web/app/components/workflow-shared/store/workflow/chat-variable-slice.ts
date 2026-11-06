import type { StateCreator } from 'zustand'
import type { ConversationVariable } from '@/app/components/workflow-shared/types'

export type ChatVariableSliceShape = {
  conversationVariables: ConversationVariable[]
}

export const createChatVariableSlice: StateCreator<ChatVariableSliceShape> = () => ({
  conversationVariables: [],
})
