'use client'

/**
 * `LoginBindingPanel` — entry point mounted inside the trigger edit dialog's
 * "Login state" tab. Currently a thin wrapper around `EligibilityList`; future
 * expansions (per-binding detail side pane, audit log) plug in here without
 * touching the trigger card itself.
 */
import { EligibilityList } from './eligibility-list'

export type LoginBindingPanelProps = {
  appId: string
  triggerId: string
}

export function LoginBindingPanel({ appId, triggerId }: LoginBindingPanelProps) {
  return (
    <div className="flex flex-col gap-3" data-testid="login-binding-panel">
      <EligibilityList appId={appId} triggerId={triggerId} />
    </div>
  )
}

export default LoginBindingPanel
