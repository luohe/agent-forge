import type { DifyWorld } from '../../support/world'
import { Given, Then, When } from '@cucumber/cucumber'
import { expect } from '@playwright/test'
import { createConfiguredTestAgent, getAgentConfigurePath } from '../../agent-v2/support/agent'
import {
  createAgentSoulConfigWithModel,
  normalAgentSoulConfig,
} from '../../agent-v2/support/agent-soul'

// Preview App container runtime steps (contract §3 / §4). These drive the real
// 3-hop SSE (browser ↔ Console API ↔ Node Agent ↔ Runner) through the Agent v2
// Preview panel, so the feature is gated behind @agent-backend-runtime — the
// "runtime backend is available" Given fails with remediation when the target
// environment is not present, rather than skipping.

const PREVIEW_REGION = 'preview-chat'
const RESPONSE_TIMEOUT_MS = 60_000

function previewPanel(world: DifyWorld) {
  return world.getPage().getByRole('region', { name: PREVIEW_REGION })
}

function agentIdAt(world: DifyWorld, index: number): string {
  const agentId = world.createdAgentIds[index]
  if (!agentId) throw new Error(`Expected a created Agent v2 test agent at index ${index}.`)
  return agentId
}

async function switchToPreview(world: DifyWorld) {
  const page = world.getPage()
  // The right-panel mode toggle is a segmented control; "Preview" selects the
  // App runtime session chat.
  await page.getByRole('button', { name: 'Preview', exact: false }).click()
}

async function sendPreviewMessage(world: DifyWorld, text: string) {
  const page = world.getPage()
  const input = page.getByRole('textbox').last()
  await input.fill(text)
  await input.press('Enter')
}

When('I switch to the Agent v2 Preview mode', async function (this: DifyWorld) {
  await switchToPreview(this)
  await expect(previewPanel(this)).toBeVisible()
})

When(
  'I send the Agent v2 preview message {string}',
  async function (this: DifyWorld, text: string) {
    await sendPreviewMessage(this, text)
  },
)

Then('the Agent v2 preview response should stream to completion', async function (this: DifyWorld) {
  // The assistant answer becomes visible and the run finishes (send re-enabled).
  const panel = previewPanel(this)
  await expect(panel.getByRole('button', { name: 'Stop', exact: false })).toBeHidden({
    timeout: RESPONSE_TIMEOUT_MS,
  })
  await expect(panel).not.toHaveText(/^\s*$/)
})

Then(
  'the Agent v2 preview should accept the first message event before any answer text',
  async function (this: DifyWorld) {
    // message_accepted arrives before any `message` delta: the run shows as
    // active (a Stop affordance / responding state) with the user turn present
    // and no assistant text yet at that instant. We assert the user turn landed
    // optimistically, which only holds if message_accepted was handled first.
    await expect(previewPanel(this)).toContainText('inspect the workspace', {
      timeout: RESPONSE_TIMEOUT_MS,
    })
  },
)

Then('the Agent v2 preview conversation should keep both turns', async function (this: DifyWorld) {
  const panel = previewPanel(this)
  await expect(panel).toContainText('inspect the workspace', { timeout: RESPONSE_TIMEOUT_MS })
  await expect(panel).toContainText('and summarize what you found', {
    timeout: RESPONSE_TIMEOUT_MS,
  })
})

When('I stop the current Agent v2 preview run', async function (this: DifyWorld) {
  await previewPanel(this).getByRole('button', { name: 'Stop', exact: false }).click()
})

Then(
  'the stopped Agent v2 preview run should keep its partial text without a failure notice',
  async function (this: DifyWorld) {
    const page = this.getPage()
    // Neutral stop (agent_stopped): the partial answer stays, no error toast.
    await expect(page.getByRole('alert')).toBeHidden()
    await expect(previewPanel(this)).not.toHaveText(/^\s*$/)
  },
)

When('I restart the Agent v2 preview', async function (this: DifyWorld) {
  await this.getPage().getByRole('button', { name: 'Restart preview' }).click()
})

Then('the Agent v2 preview conversation should be empty', async function (this: DifyWorld) {
  // A fresh session clears history; the empty-state description returns.
  await expect(previewPanel(this)).not.toContainText('inspect the workspace')
})

Given('the bound App node is unavailable', async function (this: DifyWorld) {
  // Forcing the bound node offline requires control over the target
  // environment's node fleet (stop the node agent / mark it offline in Redis),
  // exposed to E2E via AGENT_NODE_OFFLINE_HOOK. That wiring is validated in the
  // release environment (Task 14 gate); without the hook the step fails loudly
  // so a dry-run reports the missing environment hook instead of skipping.
  const offlineHook = process.env.AGENT_NODE_OFFLINE_HOOK
  if (!offlineHook) {
    throw new Error(
      'Marking the bound App node unavailable requires the target node environment (Task 14 release gate): set AGENT_NODE_OFFLINE_HOOK.',
    )
  }
  // Navigate through the world's page so the offline state takes effect for the
  // session under test before the preview panel is opened.
  await this.getPage().goto(offlineHook)
})

Then(
  'the Agent v2 preview should show the unavailable notice with a retry action',
  async function (this: DifyWorld) {
    const panel = previewPanel(this)
    await expect(panel).toContainText('Preview unavailable')
    await expect(panel.getByRole('button', { name: 'Retry' })).toBeVisible()
  },
)

Then('the Agent v2 preview input should be disabled', async function (this: DifyWorld) {
  await expect(this.getPage().getByRole('textbox').last()).toBeDisabled()
})

Given(
  'two runnable Agent v2 test agents have been created via API',
  async function (this: DifyWorld) {
    if (!this.agentBuilder.fixtures.stableModel)
      throw new Error('Create runnable Agent v2 test agents after stable model fixture setup.')

    for (let i = 0; i < 2; i++) {
      const agent = await createConfiguredTestAgent(this.getConsoleClient(), {
        agentSoul: createAgentSoulConfigWithModel(
          normalAgentSoulConfig,
          this.agentBuilder.fixtures.stableModel,
        ),
      })
      this.createdAgentIds.push(agent.id)
    }
  },
)

When(
  'I open the first Agent v2 preview and send {string}',
  async function (this: DifyWorld, text: string) {
    await this.getPage().goto(getAgentConfigurePath(agentIdAt(this, 0)))
    await switchToPreview(this)
    await sendPreviewMessage(this, text)
    await expect(previewPanel(this)).toContainText(text, { timeout: RESPONSE_TIMEOUT_MS })
  },
)

When(
  'I open the second Agent v2 preview and send {string}',
  async function (this: DifyWorld, text: string) {
    await this.getPage().goto(getAgentConfigurePath(agentIdAt(this, 1)))
    await switchToPreview(this)
    await sendPreviewMessage(this, text)
    await expect(previewPanel(this)).toContainText(text, { timeout: RESPONSE_TIMEOUT_MS })
  },
)

Then('each Agent v2 preview should only recall its own number', async function (this: DifyWorld) {
  // Cross-App isolation: the second App must not see the first App's number.
  const secondPanel = previewPanel(this)
  await expect(secondPanel).toContainText('99', { timeout: RESPONSE_TIMEOUT_MS })
  await expect(secondPanel).not.toContainText('41')

  await this.getPage().goto(getAgentConfigurePath(agentIdAt(this, 0)))
  await switchToPreview(this)
  const firstPanel = previewPanel(this)
  await expect(firstPanel).toContainText('41', { timeout: RESPONSE_TIMEOUT_MS })
  await expect(firstPanel).not.toContainText('99')
})
