import type { Locator, Page, Route } from '@playwright/test'
import type { DifyWorld } from '../../support/world'
import { Buffer } from 'node:buffer'
import { readFile } from 'node:fs/promises'
import { Then, When } from '@cucumber/cucumber'
import { expect } from '@playwright/test'
import { getAgentBuilderTestMaterialPath } from '../../agent-v2/support/test-materials'

const ATTACHMENT_UPLOAD_PATH = /\/agent(?:\/[^/]+\/preview)?\/attachments\/uploads(?:\?|$)/
const IMAGE_NAME = 'agent-chat-image.png'
const DOCUMENT_NAME = 'agent-small-file.txt'
const PNG_1X1 = Buffer.from(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=',
  'base64',
)
const UPLOAD_GATE_DELAY_MS = 750

function previewPage(world: DifyWorld): Page {
  return world.getPage()
}

function publishedPage(world: DifyWorld): Page {
  const page = world.agentBuilder.accessPoint.webAppPage
  if (!page) throw new Error('No Agent v2 Web app page was opened.')
  return page
}

function chatComposer(page: Page): Locator {
  return page.getByRole('textbox', { name: 'Message' }).last()
}

function sendAction(page: Page): Locator {
  return page.getByRole('button', { name: 'Send message' }).last()
}

function fileInput(page: Page): Locator {
  return page.locator('input[type="file"][multiple]').last()
}

async function attachFiles(page: Page, includeImage: boolean) {
  const files = [
    ...(includeImage ? [{ name: IMAGE_NAME, mimeType: 'image/png', buffer: PNG_1X1 }] : []),
    {
      name: DOCUMENT_NAME,
      mimeType: 'text/plain',
      buffer: await readFile(getAgentBuilderTestMaterialPath('smallFile')),
    },
  ]
  await fileInput(page).setInputFiles(files)
}

async function expectAttachments(page: Page) {
  await expect(page.getByRole('button', { name: IMAGE_NAME }).last()).toBeVisible()
  await expect(page.getByRole('button', { name: DOCUMENT_NAME }).last()).toBeVisible()
}

async function delayAttachmentUploads(page: Page) {
  await page.route(ATTACHMENT_UPLOAD_PATH, async (route: Route) => {
    await new Promise((resolve) => setTimeout(resolve, UPLOAD_GATE_DELAY_MS))
    await route.continue()
  })
}

async function failAttachmentUploads(page: Page) {
  await page.route(ATTACHMENT_UPLOAD_PATH, async (route: Route) => {
    await route.fulfill({
      status: 503,
      contentType: 'application/json',
      body: JSON.stringify({ code: 'e2e_attachment_upload_failed' }),
    })
  })
}

async function sendAttachments(page: Page, message: string) {
  const input = chatComposer(page)
  await input.fill(message)
  await sendAction(page).click()
}

async function openImage(page: Page) {
  await page.getByRole('button', { name: IMAGE_NAME }).last().click()
}

async function downloadDocument(page: Page) {
  await page.getByRole('button', { name: DOCUMENT_NAME }).last().click()
}

When('I attach the Agent v2 chat image and document', async function (this: DifyWorld) {
  const page = previewPage(this)
  await delayAttachmentUploads(page)
  await attachFiles(page, true)
})

When('I attach the Agent v2 chat document', async function (this: DifyWorld) {
  await attachFiles(previewPage(this), false)
})

When(
  'I attach the Agent v2 chat image and document in the Web app',
  async function (this: DifyWorld) {
    const page = publishedPage(this)
    await delayAttachmentUploads(page)
    await attachFiles(page, true)
  },
)

When('I attach the Agent v2 chat document in the Web app', async function (this: DifyWorld) {
  await attachFiles(publishedPage(this), false)
})

Then(
  'the Agent v2 chat send action should be gated while attachments upload',
  async function (this: DifyWorld) {
    const page = previewPage(this)
    await expect(page.getByRole('status', { name: new RegExp(IMAGE_NAME) })).toBeVisible()
    await expect(sendAction(page)).toBeDisabled()
    await expect(sendAction(page)).toBeEnabled({ timeout: 30_000 })
  },
)

Then(
  'the Agent v2 Web app chat send action should be gated while attachments upload',
  async function (this: DifyWorld) {
    const page = publishedPage(this)
    await expect(page.getByRole('status', { name: new RegExp(IMAGE_NAME) })).toBeVisible()
    await expect(sendAction(page)).toBeDisabled()
    await expect(sendAction(page)).toBeEnabled({ timeout: 30_000 })
  },
)

When(
  'I send the Agent v2 chat attachments with message {string}',
  async function (this: DifyWorld, message: string) {
    await sendAttachments(previewPage(this), message)
  },
)

When(
  'I send the Agent v2 Web app chat attachments with message {string}',
  async function (this: DifyWorld, message: string) {
    await sendAttachments(publishedPage(this), message)
  },
)

Then(
  'the Agent v2 chat should show the image and document attachments',
  async function (this: DifyWorld) {
    await expectAttachments(previewPage(this))
  },
)

Then(
  'the Agent v2 Web app chat should show the image and document attachments',
  async function (this: DifyWorld) {
    await expectAttachments(publishedPage(this))
  },
)

When('I refresh the Agent v2 Web app', async function (this: DifyWorld) {
  await publishedPage(this).reload()
})

When('I open the Agent v2 chat image attachment', async function (this: DifyWorld) {
  await openImage(previewPage(this))
})

When('I open the Agent v2 Web app chat image attachment', async function (this: DifyWorld) {
  await openImage(publishedPage(this))
})

Then('the Agent v2 chat image preview should be visible', async function (this: DifyWorld) {
  await expect(previewPage(this).getByRole('img', { name: IMAGE_NAME })).toBeVisible()
})

Then('the Agent v2 Web app chat image preview should be visible', async function (this: DifyWorld) {
  await expect(publishedPage(this).getByRole('img', { name: IMAGE_NAME })).toBeVisible()
})

When('I download the Agent v2 chat document attachment', async function (this: DifyWorld) {
  await downloadDocument(previewPage(this))
})

When('I download the Agent v2 Web app chat document attachment', async function (this: DifyWorld) {
  await downloadDocument(publishedPage(this))
})

Then('the Agent v2 chat document should be downloaded', async function (this: DifyWorld) {
  await expect.poll(() => this.capturedDownloads.at(-1)?.suggestedFilename()).toBe(DOCUMENT_NAME)
})

Then('the Agent v2 Web app chat document should be downloaded', async function (this: DifyWorld) {
  await expect.poll(() => this.capturedDownloads.at(-1)?.suggestedFilename()).toBe(DOCUMENT_NAME)
})

When('the Agent v2 chat attachment upload endpoint will fail', async function (this: DifyWorld) {
  await failAttachmentUploads(previewPage(this))
})

When(
  'the Agent v2 Web app chat attachment upload endpoint will fail',
  async function (this: DifyWorld) {
    await failAttachmentUploads(publishedPage(this))
  },
)

Then('the Agent v2 chat should show the failed attachment', async function (this: DifyWorld) {
  await expect(
    previewPage(this).getByRole('button', { name: new RegExp(`Retry.*${DOCUMENT_NAME}`) }),
  ).toBeVisible()
})

Then(
  'the Agent v2 Web app chat should show the failed attachment',
  async function (this: DifyWorld) {
    await expect(
      publishedPage(this).getByRole('button', { name: new RegExp(`Retry.*${DOCUMENT_NAME}`) }),
    ).toBeVisible()
  },
)

Then('the Agent v2 chat send action should be disabled', async function (this: DifyWorld) {
  await expect(sendAction(previewPage(this))).toBeDisabled()
})

Then('the Agent v2 Web app chat send action should be disabled', async function (this: DifyWorld) {
  await expect(sendAction(publishedPage(this))).toBeDisabled()
})
