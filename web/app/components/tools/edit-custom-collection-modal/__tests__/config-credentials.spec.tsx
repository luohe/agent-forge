import type { Credential } from '@/app/components/tools/types'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { AuthHeaderPrefix, AuthType } from '@/app/components/tools/types'
import ConfigCredential from '../config-credentials'

describe('ConfigCredential', () => {
  const baseCredential: Credential = {
    auth_type: AuthType.none,
  }
  const mockOnChange = vi.fn()
  const mockOnHide = vi.fn()

  beforeEach(() => {
    vi.clearAllMocks()
  })

  // Tests for basic rendering
  describe('Rendering', () => {
    it('should render all three auth type options', async () => {
      await act(async () => {
        render(
          <ConfigCredential
            credential={baseCredential}
            onChange={mockOnChange}
            onHide={mockOnHide}
          />,
        )
      })

      expect(screen.getByText('tools.createTool.authMethod.types.none')).toBeInTheDocument()
      expect(
        screen.getByText('tools.createTool.authMethod.types.api_key_header'),
      ).toBeInTheDocument()
      expect(
        screen.getByText('tools.createTool.authMethod.types.api_key_query'),
      ).toBeInTheDocument()
    })

    it('should render with positionCenter prop', async () => {
      await act(async () => {
        render(
          <ConfigCredential
            positionCenter
            credential={baseCredential}
            onChange={mockOnChange}
            onHide={mockOnHide}
          />,
        )
      })

      expect(screen.getByText('tools.createTool.authMethod.title')).toBeInTheDocument()
    })
  })

  // Tests for cancel and save buttons
  describe('Cancel and Save Actions', () => {
    it('should call onHide when cancel is pressed', async () => {
      await act(async () => {
        render(
          <ConfigCredential
            credential={baseCredential}
            onChange={mockOnChange}
            onHide={mockOnHide}
          />,
        )
      })

      fireEvent.click(screen.getByText('common.operation.cancel'))

      expect(mockOnHide).toHaveBeenCalledTimes(1)
      expect(mockOnChange).not.toHaveBeenCalled()
    })

    it('should call onHide when Escape is pressed', async () => {
      await act(async () => {
        render(
          <ConfigCredential
            credential={baseCredential}
            onChange={mockOnChange}
            onHide={mockOnHide}
          />,
        )
      })

      fireEvent.keyDown(document, { key: 'Escape' })

      await waitFor(() => {
        expect(mockOnHide).toHaveBeenCalledTimes(1)
      })
      expect(mockOnChange).not.toHaveBeenCalled()
    })

    it('should call both onChange and onHide when save is pressed', async () => {
      await act(async () => {
        render(
          <ConfigCredential
            credential={baseCredential}
            onChange={mockOnChange}
            onHide={mockOnHide}
          />,
        )
      })

      fireEvent.click(screen.getByText('common.operation.save'))

      expect(mockOnChange).toHaveBeenCalledTimes(1)
      expect(mockOnHide).toHaveBeenCalledTimes(1)
    })
  })

  // Tests for "none" auth type selection
  describe('None Auth Type', () => {
    it('should select none auth type and save', async () => {
      const credentialWithApiKey: Credential = {
        auth_type: AuthType.apiKeyHeader,
        api_key_header: 'X-Api-Key',
        api_key_value: 'test-value',
        api_key_header_prefix: AuthHeaderPrefix.bearer,
      }

      await act(async () => {
        render(
          <ConfigCredential
            credential={credentialWithApiKey}
            onChange={mockOnChange}
            onHide={mockOnHide}
          />,
        )
      })

      // Switch to none auth type
      fireEvent.click(screen.getByText('tools.createTool.authMethod.types.none'))
      fireEvent.click(screen.getByText('common.operation.save'))

      expect(mockOnChange).toHaveBeenCalledWith({
        auth_type: AuthType.none,
      })
    })
  })

  // Tests for API Key Header auth type
  describe('API Key Header Auth Type', () => {
    it('should select apiKeyHeader and show header inputs', async () => {
      await act(async () => {
        render(
          <ConfigCredential
            credential={baseCredential}
            onChange={mockOnChange}
            onHide={mockOnHide}
          />,
        )
      })

      fireEvent.click(screen.getByText('tools.createTool.authMethod.types.api_key_header'))

      expect(screen.getByText('tools.mcp.modal.headerKey')).toBeInTheDocument()
      expect(screen.getByText('tools.mcp.modal.headerValue')).toBeInTheDocument()
      expect(screen.getByText('tools.mcp.modal.addHeader')).toBeInTheDocument()
    })

    it('should submit apiKeyHeader credential with one header', async () => {
      await act(async () => {
        render(
          <ConfigCredential
            credential={baseCredential}
            onChange={mockOnChange}
            onHide={mockOnHide}
          />,
        )
      })

      fireEvent.click(screen.getByText('tools.createTool.authMethod.types.api_key_header'))
      const headerInput = screen.getByPlaceholderText('tools.mcp.modal.headerKeyPlaceholder')
      const valueInput = screen.getByPlaceholderText('tools.mcp.modal.headerValuePlaceholder')
      fireEvent.change(headerInput, { target: { value: 'X-Auth' } })
      fireEvent.change(valueInput, { target: { value: 'sEcReT' } })
      fireEvent.click(screen.getByText('common.operation.save'))

      expect(mockOnChange).toHaveBeenCalledWith({
        auth_type: AuthType.apiKeyHeader,
        headers: { 'X-Auth': 'sEcReT' },
      })
      expect(mockOnHide).toHaveBeenCalled()
    })

    it('should submit multiple headers', async () => {
      await act(async () => {
        render(
          <ConfigCredential
            credential={baseCredential}
            onChange={mockOnChange}
            onHide={mockOnHide}
          />,
        )
      })

      fireEvent.click(screen.getByText('tools.createTool.authMethod.types.api_key_header'))
      fireEvent.change(screen.getByPlaceholderText('tools.mcp.modal.headerKeyPlaceholder'), {
        target: { value: 'X-Caller-Id' },
      })
      fireEvent.change(screen.getByPlaceholderText('tools.mcp.modal.headerValuePlaceholder'), {
        target: { value: 'ms-knight' },
      })
      fireEvent.click(screen.getByText('tools.mcp.modal.addHeader'))
      const headerInputs = screen.getAllByPlaceholderText('tools.mcp.modal.headerKeyPlaceholder')
      const valueInputs = screen.getAllByPlaceholderText('tools.mcp.modal.headerValuePlaceholder')
      fireEvent.change(headerInputs[1]!, { target: { value: 'X-Token' } })
      fireEvent.change(valueInputs[1]!, { target: { value: 'token-value' } })
      fireEvent.click(screen.getByText('common.operation.save'))

      expect(mockOnChange).toHaveBeenCalledWith({
        auth_type: AuthType.apiKeyHeader,
        headers: {
          'X-Caller-Id': 'ms-knight',
          'X-Token': 'token-value',
        },
      })
    })

    it('should keep the drawer open when header auth has no complete header', async () => {
      await act(async () => {
        render(
          <ConfigCredential
            credential={baseCredential}
            onChange={mockOnChange}
            onHide={mockOnHide}
          />,
        )
      })

      fireEvent.click(screen.getByText('tools.createTool.authMethod.types.api_key_header'))
      fireEvent.click(screen.getByText('common.operation.save'))

      expect(mockOnChange).not.toHaveBeenCalled()
      expect(mockOnHide).not.toHaveBeenCalled()
      expect(screen.getByRole('alert')).toHaveTextContent(
        'tools.createTool.authMethod.headerRequired',
      )
    })

    it('should reject a header that is missing its value', async () => {
      await act(async () => {
        render(
          <ConfigCredential
            credential={baseCredential}
            onChange={mockOnChange}
            onHide={mockOnHide}
          />,
        )
      })

      fireEvent.click(screen.getByText('tools.createTool.authMethod.types.api_key_header'))
      fireEvent.change(screen.getByPlaceholderText('tools.mcp.modal.headerKeyPlaceholder'), {
        target: { value: 'X-Token' },
      })
      fireEvent.click(screen.getByText('common.operation.save'))

      expect(mockOnChange).not.toHaveBeenCalled()
      expect(screen.getByRole('alert')).toHaveTextContent('X-Token')
      expect(screen.getByRole('alert')).toHaveTextContent(
        'tools.createTool.authMethod.headerIncomplete',
      )
    })

    it('should reject duplicate header names', async () => {
      await act(async () => {
        render(
          <ConfigCredential
            credential={baseCredential}
            onChange={mockOnChange}
            onHide={mockOnHide}
          />,
        )
      })

      fireEvent.click(screen.getByText('tools.createTool.authMethod.types.api_key_header'))
      fireEvent.change(screen.getByPlaceholderText('tools.mcp.modal.headerKeyPlaceholder'), {
        target: { value: 'X-Token' },
      })
      fireEvent.change(screen.getByPlaceholderText('tools.mcp.modal.headerValuePlaceholder'), {
        target: { value: 'one' },
      })
      fireEvent.click(screen.getByText('tools.mcp.modal.addHeader'))
      const headerInputs = screen.getAllByPlaceholderText('tools.mcp.modal.headerKeyPlaceholder')
      const valueInputs = screen.getAllByPlaceholderText('tools.mcp.modal.headerValuePlaceholder')
      fireEvent.change(headerInputs[1]!, { target: { value: 'X-Token' } })
      fireEvent.change(valueInputs[1]!, { target: { value: 'two' } })
      fireEvent.click(screen.getByText('common.operation.save'))

      expect(mockOnChange).not.toHaveBeenCalled()
      expect(screen.getByRole('alert')).toHaveTextContent(
        'tools.createTool.authMethod.headerDuplicate',
      )
      expect(screen.getAllByPlaceholderText('tools.mcp.modal.headerKeyPlaceholder')).toHaveLength(2)
    })

    it('should reject header names that differ only by case', async () => {
      await act(async () => {
        render(
          <ConfigCredential
            credential={baseCredential}
            onChange={mockOnChange}
            onHide={mockOnHide}
          />,
        )
      })

      fireEvent.click(screen.getByText('tools.createTool.authMethod.types.api_key_header'))
      fireEvent.change(screen.getByPlaceholderText('tools.mcp.modal.headerKeyPlaceholder'), {
        target: { value: 'Authorization' },
      })
      fireEvent.change(screen.getByPlaceholderText('tools.mcp.modal.headerValuePlaceholder'), {
        target: { value: 'one' },
      })
      fireEvent.click(screen.getByText('tools.mcp.modal.addHeader'))
      const headerInputs = screen.getAllByPlaceholderText('tools.mcp.modal.headerKeyPlaceholder')
      const valueInputs = screen.getAllByPlaceholderText('tools.mcp.modal.headerValuePlaceholder')
      fireEvent.change(headerInputs[1]!, { target: { value: 'authorization' } })
      fireEvent.change(valueInputs[1]!, { target: { value: 'two' } })
      fireEvent.click(screen.getByText('common.operation.save'))

      expect(mockOnChange).not.toHaveBeenCalled()
      expect(screen.getByRole('alert')).toHaveTextContent(
        'tools.createTool.authMethod.headerDuplicate',
      )
      expect(screen.getAllByPlaceholderText('tools.mcp.modal.headerKeyPlaceholder')).toHaveLength(2)
    })

    it('should save legacy api_key credentials as header auth', async () => {
      const legacyCredential: Credential = {
        auth_type: AuthType.apiKey,
        api_key_header: 'X-Token',
        api_key_value: 'legacy-secret',
      }

      await act(async () => {
        render(
          <ConfigCredential
            credential={legacyCredential}
            onChange={mockOnChange}
            onHide={mockOnHide}
          />,
        )
      })

      expect(screen.getByPlaceholderText('tools.mcp.modal.headerKeyPlaceholder')).toHaveValue(
        'X-Token',
      )
      fireEvent.click(screen.getByText('common.operation.save'))

      expect(mockOnChange).toHaveBeenCalledWith({
        auth_type: AuthType.apiKeyHeader,
        headers: { 'X-Token': 'legacy-secret' },
      })
    })

    it('should not copy a legacy api_key secret into query auth', async () => {
      const legacyCredential: Credential = {
        auth_type: AuthType.apiKey,
        api_key_header: 'X-Token',
        api_key_value: 'legacy-secret',
      }

      await act(async () => {
        render(
          <ConfigCredential
            credential={legacyCredential}
            onChange={mockOnChange}
            onHide={mockOnHide}
          />,
        )
      })

      fireEvent.click(screen.getByText('tools.createTool.authMethod.types.api_key_query'))
      fireEvent.click(screen.getByText('common.operation.save'))

      expect(mockOnChange).toHaveBeenCalledWith({
        auth_type: AuthType.apiKeyQuery,
        api_key_query_param: 'key',
        api_key_value: '',
      })
      expect(JSON.stringify(mockOnChange.mock.calls[0]?.[0])).not.toContain('legacy-secret')
    })

    it('should preserve existing values when switching to apiKeyHeader', async () => {
      const existingCredential: Credential = {
        auth_type: AuthType.none,
        api_key_header: 'Existing-Header',
        api_key_value: 'existing-value',
        api_key_header_prefix: AuthHeaderPrefix.bearer,
      }

      await act(async () => {
        render(
          <ConfigCredential
            credential={existingCredential}
            onChange={mockOnChange}
            onHide={mockOnHide}
          />,
        )
      })

      fireEvent.click(screen.getByText('tools.createTool.authMethod.types.api_key_header'))
      fireEvent.click(screen.getByText('common.operation.save'))

      expect(mockOnChange).toHaveBeenCalledWith({
        auth_type: AuthType.apiKeyHeader,
        headers: { 'Existing-Header': 'existing-value' },
      })
    })
  })

  // Tests for API Key Query auth type
  describe('API Key Query Auth Type', () => {
    it('should select apiKeyQuery and show query param input', async () => {
      await act(async () => {
        render(
          <ConfigCredential
            credential={baseCredential}
            onChange={mockOnChange}
            onHide={mockOnHide}
          />,
        )
      })

      fireEvent.click(screen.getByText('tools.createTool.authMethod.types.api_key_query'))

      // Query param input should appear
      expect(
        screen.getByPlaceholderText('tools.createTool.authMethod.types.queryParamPlaceholder'),
      ).toBeInTheDocument()
    })

    it('should submit apiKeyQuery credential with default values', async () => {
      await act(async () => {
        render(
          <ConfigCredential
            credential={baseCredential}
            onChange={mockOnChange}
            onHide={mockOnHide}
          />,
        )
      })

      fireEvent.click(screen.getByText('tools.createTool.authMethod.types.api_key_query'))
      fireEvent.click(screen.getByText('common.operation.save'))

      expect(mockOnChange).toHaveBeenCalledWith({
        auth_type: AuthType.apiKeyQuery,
        api_key_query_param: 'key',
        api_key_value: '',
      })
    })

    it('should edit query param name and value', async () => {
      await act(async () => {
        render(
          <ConfigCredential
            credential={baseCredential}
            onChange={mockOnChange}
            onHide={mockOnHide}
          />,
        )
      })

      fireEvent.click(screen.getByText('tools.createTool.authMethod.types.api_key_query'))

      const queryParamInput = screen.getByPlaceholderText(
        'tools.createTool.authMethod.types.queryParamPlaceholder',
      )
      const valueInput = screen.getByPlaceholderText(
        'tools.createTool.authMethod.types.apiValuePlaceholder',
      )

      fireEvent.change(queryParamInput, { target: { value: 'api_key' } })
      fireEvent.change(valueInput, { target: { value: 'my-secret-key' } })
      fireEvent.click(screen.getByText('common.operation.save'))

      expect(mockOnChange).toHaveBeenCalledWith({
        auth_type: AuthType.apiKeyQuery,
        api_key_query_param: 'api_key',
        api_key_value: 'my-secret-key',
      })
    })

    it('should preserve existing values when switching to apiKeyQuery', async () => {
      const existingCredential: Credential = {
        auth_type: AuthType.none,
        api_key_query_param: 'existing_param',
        api_key_value: 'existing-value',
      }

      await act(async () => {
        render(
          <ConfigCredential
            credential={existingCredential}
            onChange={mockOnChange}
            onHide={mockOnHide}
          />,
        )
      })

      fireEvent.click(screen.getByText('tools.createTool.authMethod.types.api_key_query'))
      fireEvent.click(screen.getByText('common.operation.save'))

      expect(mockOnChange).toHaveBeenCalledWith(
        expect.objectContaining({
          auth_type: AuthType.apiKeyQuery,
          api_key_query_param: 'existing_param',
          api_key_value: 'existing-value',
        }),
      )
    })
  })

  // Tests for switching between auth types
  describe('Switching Auth Types', () => {
    it('should switch from apiKeyHeader to apiKeyQuery', async () => {
      const headerCredential: Credential = {
        auth_type: AuthType.apiKeyHeader,
        api_key_header: 'Authorization',
        api_key_value: 'Bearer token',
        api_key_header_prefix: AuthHeaderPrefix.bearer,
      }

      await act(async () => {
        render(
          <ConfigCredential
            credential={headerCredential}
            onChange={mockOnChange}
            onHide={mockOnHide}
          />,
        )
      })

      // Switch to query
      fireEvent.click(screen.getByText('tools.createTool.authMethod.types.api_key_query'))

      expect(screen.queryByText('tools.mcp.modal.headerKey')).not.toBeInTheDocument()

      fireEvent.click(screen.getByText('common.operation.save'))

      expect(mockOnChange).toHaveBeenCalledWith({
        auth_type: AuthType.apiKeyQuery,
        api_key_query_param: 'key',
        api_key_value: '',
      })
      expect(JSON.stringify(mockOnChange.mock.calls[0]?.[0])).not.toContain('Bearer token')

      // Query param input should appear
      expect(
        screen.getByPlaceholderText('tools.createTool.authMethod.types.queryParamPlaceholder'),
      ).toBeInTheDocument()
    })

    it('should not copy a query secret into a header row', async () => {
      const queryCredential: Credential = {
        auth_type: AuthType.apiKeyQuery,
        api_key_query_param: 'key',
        api_key_value: 'query-secret',
      }

      await act(async () => {
        render(
          <ConfigCredential
            credential={queryCredential}
            onChange={mockOnChange}
            onHide={mockOnHide}
          />,
        )
      })

      fireEvent.click(screen.getByText('tools.createTool.authMethod.types.api_key_header'))
      expect(screen.getByPlaceholderText('tools.mcp.modal.headerKeyPlaceholder')).toHaveValue('')
      expect(screen.getByPlaceholderText('tools.mcp.modal.headerValuePlaceholder')).toHaveValue(
        '',
      )
      fireEvent.change(screen.getByPlaceholderText('tools.mcp.modal.headerKeyPlaceholder'), {
        target: { value: 'X-Token' },
      })
      fireEvent.change(screen.getByPlaceholderText('tools.mcp.modal.headerValuePlaceholder'), {
        target: { value: 'fresh-token' },
      })
      fireEvent.click(screen.getByText('common.operation.save'))

      expect(mockOnChange).toHaveBeenCalledWith({
        auth_type: AuthType.apiKeyHeader,
        headers: { 'X-Token': 'fresh-token' },
      })
      expect(JSON.stringify(mockOnChange.mock.calls[0]?.[0])).not.toContain('query-secret')
    })

    it('should not restore a cleared header secret after switching auth type', async () => {
      const headerCredential: Credential = {
        auth_type: AuthType.apiKeyHeader,
        api_key_header: 'X-Token',
        api_key_value: 'header-secret',
        headers: { 'X-Token': 'header-secret' },
      }

      await act(async () => {
        render(
          <ConfigCredential
            credential={headerCredential}
            onChange={mockOnChange}
            onHide={mockOnHide}
          />,
        )
      })

      fireEvent.change(screen.getByPlaceholderText('tools.mcp.modal.headerValuePlaceholder'), {
        target: { value: '' },
      })
      fireEvent.click(screen.getByText('tools.createTool.authMethod.types.api_key_query'))
      fireEvent.click(screen.getByText('tools.createTool.authMethod.types.api_key_header'))

      expect(screen.getByPlaceholderText('tools.mcp.modal.headerValuePlaceholder')).toHaveValue('')
      fireEvent.click(screen.getByText('common.operation.save'))

      expect(mockOnChange).not.toHaveBeenCalled()
      expect(screen.getByRole('alert')).toHaveTextContent(
        'tools.createTool.authMethod.headerIncomplete',
      )
    })

    it('should switch from apiKeyQuery to none', async () => {
      const queryCredential: Credential = {
        auth_type: AuthType.apiKeyQuery,
        api_key_query_param: 'key',
        api_key_value: 'value',
      }

      await act(async () => {
        render(
          <ConfigCredential
            credential={queryCredential}
            onChange={mockOnChange}
            onHide={mockOnHide}
          />,
        )
      })

      // Switch to none
      fireEvent.click(screen.getByText('tools.createTool.authMethod.types.none'))
      fireEvent.click(screen.getByText('common.operation.save'))

      expect(mockOnChange).toHaveBeenCalledWith({
        auth_type: AuthType.none,
      })
    })
  })

  // Tests for initial credential state
  describe('Initial Credential State', () => {
    it('should show apiKeyHeader fields when initial auth type is apiKeyHeader', async () => {
      const headerCredential: Credential = {
        auth_type: AuthType.apiKeyHeader,
        api_key_header: 'X-Custom-Header',
        api_key_value: 'secret123',
        api_key_header_prefix: AuthHeaderPrefix.bearer,
      }

      await act(async () => {
        render(
          <ConfigCredential
            credential={headerCredential}
            onChange={mockOnChange}
            onHide={mockOnHide}
          />,
        )
      })

      const headerInput = screen.getByPlaceholderText('tools.mcp.modal.headerKeyPlaceholder')
      expect(headerInput).toHaveValue('X-Custom-Header')
      expect(screen.getByPlaceholderText('tools.mcp.modal.headerValuePlaceholder')).toHaveValue(
        'secret123',
      )
    })

    it('should show apiKeyQuery fields when initial auth type is apiKeyQuery', async () => {
      const queryCredential: Credential = {
        auth_type: AuthType.apiKeyQuery,
        api_key_query_param: 'apikey',
        api_key_value: 'queryvalue',
      }

      await act(async () => {
        render(
          <ConfigCredential
            credential={queryCredential}
            onChange={mockOnChange}
            onHide={mockOnHide}
          />,
        )
      })

      // Query param input should be visible with initial value
      const queryParamInput = screen.getByPlaceholderText(
        'tools.createTool.authMethod.types.queryParamPlaceholder',
      )
      expect(queryParamInput).toHaveValue('apikey')
    })
  })
})
