import type { WorkspaceEntryResponse } from '@dify/contracts/api/web/types.gen'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createPreviewWorkspaceTransport, createPublishedWorkspaceTransport } from '../transport'

const clientMocks = vi.hoisted(() => ({
  previewUpload: vi.fn(),
  publishedUpload: vi.fn(),
}))

vi.mock('@/service/fetch', () => ({ base: vi.fn() }))

vi.mock('@/service/client', () => ({
  consoleClient: {
    agent: {
      byAgentId: {
        preview: {
          workspace: {
            upload: { post: clientMocks.previewUpload },
          },
        },
      },
    },
  },
  webClient: {
    agent: {
      workspace: {
        upload: { post: clientMocks.publishedUpload },
      },
    },
  },
}))

const uploadedEntry: WorkspaceEntryResponse = {
  mtime: 1,
  name: 'report.txt',
  path: 'docs/report.txt',
  revision: 'rev-1',
  size: 6,
  type: 'file',
}

describe('workspace upload transport', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    clientMocks.previewUpload.mockResolvedValue(uploadedEntry)
    clientMocks.publishedUpload.mockResolvedValue(uploadedEntry)
  })

  it('uploads preview files through the authenticated console client', async () => {
    const file = new File(['report'], 'report.txt', { type: 'text/plain' })

    await expect(createPreviewWorkspaceTransport('agent-1').uploadFile(file, 'docs')).resolves.toBe(
      uploadedEntry,
    )

    expect(clientMocks.previewUpload).toHaveBeenCalledWith({
      params: { agent_id: 'agent-1' },
      body: { file, parent_path: 'docs' },
    })
  })

  it('uploads published files through the authenticated web client', async () => {
    const file = new File(['report'], 'report.txt', { type: 'text/plain' })

    await expect(
      createPublishedWorkspaceTransport('share-code').uploadFile(file, ''),
    ).resolves.toBe(uploadedEntry)

    expect(clientMocks.publishedUpload).toHaveBeenCalledWith({
      body: { file, parent_path: '' },
    })
  })
})
