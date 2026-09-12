import type { ResolveInteractionBody } from '../session-transport'
import { useCallback, useState } from 'react'
import { SessionCommandError } from '../session-transport'

export type InteractionResponseState =
  | 'idle'
  | 'submitting'
  | 'authority-transferred'
  | 'already-resolved'
  | 'error'

async function commandFailure(error: unknown): Promise<{ code?: string; status?: number }> {
  if (error instanceof SessionCommandError) return { code: error.code, status: error.httpStatus }

  if (error instanceof Response) {
    const data = (await error
      .clone()
      .json()
      .catch(() => ({}))) as { code?: unknown }
    return {
      code: typeof data.code === 'string' ? data.code : undefined,
      status: error.status,
    }
  }

  return {}
}

export function useInteractionResponse(
  requestId: string,
  respondInteraction: (requestId: string, body: ResolveInteractionBody) => Promise<void>,
) {
  const [state, setState] = useState<InteractionResponseState>('idle')

  const respond = useCallback(
    async (body: ResolveInteractionBody) => {
      if (state !== 'idle') return
      setState('submitting')
      try {
        await respondInteraction(requestId, body)
      } catch (error) {
        const failure = await commandFailure(error)
        if (failure.status === 409 && failure.code === 'approval_authority_transferred')
          setState('authority-transferred')
        else if (failure.status === 409 && failure.code === 'interaction_already_resolved')
          setState('already-resolved')
        else setState('error')
      }
    },
    [requestId, respondInteraction, state],
  )

  return {
    respond,
    submitting: state === 'submitting',
    readonly: state === 'authority-transferred' || state === 'already-resolved',
    readonlyReason:
      state === 'authority-transferred' || state === 'already-resolved' ? state : undefined,
    failed: state === 'error',
    retry: () => setState('idle'),
  }
}
