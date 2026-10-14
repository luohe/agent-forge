import type { WorkspaceEntryResponse } from '@dify/contracts/api/console/agent/types.gen'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createPreviewWorkspaceTransport, createPublishedWorkspaceTransport } from '../transport'

const clientMocks = vi.hoisted(() => ({
  previewCapabilities: vi.fn(),
  previewUpload: vi.fn(),
  publishedCapabilities: vi.fn(),
  publishedUpload: vi.fn(),
}))

vi.mock('@/service/fetch', () => ({ base: vi.fn() }))

vi.mock('@/service/client', () => ({
  consoleClient: {
    agent: {
      byAgentId: {
        preview: {
          workspace: {
            capabilities: { get: clientMocks.previewCapabilities },
            upload: { post: clientMocks.previewUpload },
          },
        },
      },
    },
  },
  webClient: {
    agent: {
      workspace: {
        capabilities: { get: clientMocks.publishedCapabilities },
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
    clientMocks.previewCapabilities.mockResolvedValue({ file_max_bytes: 15 * 1024 * 1024 })
    clientMocks.previewUpload.mockResolvedValue(uploadedEntry)
    clientMocks.publishedCapabilities.mockResolvedValue({ file_max_bytes: 15 * 1024 * 1024 })
    clientMocks.publishedUpload.mockResolvedValue(uploadedEntry)
  })

  it('loads preview capabilities through the authenticated console client', async () => {
    const signal = new AbortController().signal

    await expect(
      createPreviewWorkspaceTransport('agent-1').getCapabilities(signal),
    ).resolves.toEqual({ file_max_bytes: 15 * 1024 * 1024 })

    expect(clientMocks.previewCapabilities).toHaveBeenCalledWith(
      { params: { agent_id: 'agent-1' } },
      { signal, context: { silent: true } },
    )
  })

  it('loads published capabilities through the authenticated web client', async () => {
    const signal = new AbortController().signal

    await expect(
      createPublishedWorkspaceTransport('share-code').getCapabilities(signal),
    ).resolves.toEqual({ file_max_bytes: 15 * 1024 * 1024 })

    expect(clientMocks.publishedCapabilities).toHaveBeenCalledWith(
      {},
      { signal, context: { silent: true } },
    )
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
