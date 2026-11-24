import { beforeEach, describe, expect, it, vi } from 'vitest'

const runtime = vi.hoisted(() => ({
  isDev: false,
}))

vi.mock('@/config', () => ({
  get IS_DEV() {
    return runtime.isDev
  },
}))

describe('showPluginInstallButton', () => {
  beforeEach(() => {
    vi.resetModules()
    runtime.isDev = false
  })

  it('keeps the workspace install entry in local development', async () => {
    runtime.isDev = true
    const { showPluginInstallButton } = await import('../install-entry-visibility')

    expect(showPluginInstallButton).toBe(true)
  })

  it('hides the workspace install entry outside local development', async () => {
    runtime.isDev = false
    const { showPluginInstallButton } = await import('../install-entry-visibility')

    expect(showPluginInstallButton).toBe(false)
  })
})
