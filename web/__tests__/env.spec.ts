describe('env runtime transport', () => {
  const originalIconEnv = process.env.NEXT_PUBLIC_DISABLE_UPLOAD_IMAGE_AS_ICON

  beforeEach(() => {
    vi.clearAllMocks()
    vi.resetModules()
    vi.doUnmock('../utils/client')
    document.body.removeAttribute('data-disable-upload-image-as-icon')
    delete process.env.NEXT_PUBLIC_DISABLE_UPLOAD_IMAGE_AS_ICON
  })

  afterAll(() => {
    if (originalIconEnv === undefined) delete process.env.NEXT_PUBLIC_DISABLE_UPLOAD_IMAGE_AS_ICON
    else process.env.NEXT_PUBLIC_DISABLE_UPLOAD_IMAGE_AS_ICON = originalIconEnv
  })

  it('should read NEXT_PUBLIC_DISABLE_UPLOAD_IMAGE_AS_ICON from the browser runtime dataset key', async () => {
    document.body.setAttribute('data-disable-upload-image-as-icon', 'true')

    const { env } = await import('../env')

    expect(env.NEXT_PUBLIC_DISABLE_UPLOAD_IMAGE_AS_ICON).toBe(true)
  })

  it('should emit the runtime dataset attribute from getDatasetMap on the server', async () => {
    process.env.NEXT_PUBLIC_DISABLE_UPLOAD_IMAGE_AS_ICON = 'true'

    vi.doMock('../utils/client', () => ({
      isClient: false,
      isServer: true,
    }))

    const { getDatasetMap } = await import('../env')
    const datasetMap = getDatasetMap()

    expect(datasetMap['data-disable-upload-image-as-icon']).toBe(true)
  })
})
