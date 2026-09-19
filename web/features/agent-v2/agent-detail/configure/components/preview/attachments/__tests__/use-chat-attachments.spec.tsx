import type { SessionTransport } from '../../session-transport'
import { act, renderHook, waitFor } from '@testing-library/react'
import { useChatAttachments } from '../use-chat-attachments'

function transport(uploadAttachment: SessionTransport['uploadAttachment']): SessionTransport {
  return { uploadAttachment } as SessionTransport
}

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((done) => {
    resolve = done
  })
  return { promise, resolve }
}

const uploaded = (name: string) => ({
  uploadId: `upload-${name}`,
  name,
  mediaType: 'text/plain',
  size: 1,
  width: null,
  height: null,
  expiresAt: 1,
})

describe('useChatAttachments', () => {
  it('rejects the sixth file before upload and runs at most three uploads concurrently', async () => {
    const pending = Array.from({ length: 5 }, () => deferred<ReturnType<typeof uploaded>>())
    const upload = vi.fn((file: File) => pending[Number(file.name[0]) - 1]!.promise)
    const { result } = renderHook(() => useChatAttachments(transport(upload), 'session-1'))

    act(() =>
      result.current.addFiles(
        Array.from({ length: 6 }, (_, index) => new File(['x'], `${index + 1}.txt`)),
      ),
    )
    await waitFor(() => expect(upload).toHaveBeenCalledTimes(3))
    expect(result.current.items).toHaveLength(5)

    await act(async () => pending[0]!.resolve(uploaded('1.txt')))
    await waitFor(() => expect(upload).toHaveBeenCalledTimes(4))
  })

  it('keeps selection order when uploads complete out of order', async () => {
    const pending = [
      deferred<ReturnType<typeof uploaded>>(),
      deferred<ReturnType<typeof uploaded>>(),
    ]
    const upload = vi.fn((file: File) => pending[file.name === 'a.txt' ? 0 : 1]!.promise)
    const { result } = renderHook(() => useChatAttachments(transport(upload), 'session-1'))
    act(() => result.current.addFiles([new File(['a'], 'a.txt'), new File(['b'], 'b.txt')]))

    await act(async () => pending[1]!.resolve(uploaded('b.txt')))
    await act(async () => pending[0]!.resolve(uploaded('a.txt')))
    expect(result.current.items.map((item) => item.name)).toEqual(['a.txt', 'b.txt'])
    expect(result.current.allUploaded).toBe(true)
  })

  it('does not revoke a local URL after ownership transfers to a sent message', async () => {
    const createObjectURL = vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:photo')
    const revokeObjectURL = vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {})
    const upload = vi.fn(async () => ({
      ...uploaded('photo.png'),
      mediaType: 'image/png',
      width: 1,
      height: 1,
    }))
    const { result, unmount } = renderHook(() => useChatAttachments(transport(upload), 'session-1'))
    act(() => result.current.addFiles([new File(['x'], 'photo.png', { type: 'image/png' })]))
    await waitFor(() => expect(result.current.allUploaded).toBe(true))

    act(() => {
      result.current.transferLocalUrls(result.current.items)
      result.current.clear()
    })
    unmount()

    expect(revokeObjectURL).not.toHaveBeenCalled()
    createObjectURL.mockRestore()
    revokeObjectURL.mockRestore()
  })

  it('retries a failed item without replacing its position', async () => {
    const upload = vi
      .fn()
      .mockRejectedValueOnce(new Error('nope'))
      .mockResolvedValueOnce(uploaded('a.txt'))
    const { result } = renderHook(() => useChatAttachments(transport(upload), 'session-1'))
    act(() => result.current.addFiles([new File(['a'], 'a.txt')]))
    await waitFor(() => expect(result.current.items[0]?.status).toBe('failed'))

    act(() => result.current.retry(result.current.items[0]!.clientAttachmentId))
    await waitFor(() => expect(result.current.items[0]?.status).toBe('uploaded'))
    expect(upload).toHaveBeenCalledTimes(2)
  })
})
