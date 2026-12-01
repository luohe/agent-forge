import type { AnyFieldApi, AnyFormApi } from '@tanstack/react-form'
import type { FormSchema } from '@/app/components/base/form/types'
import { useForm } from '@tanstack/react-form'
import { act, fireEvent, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { FormItemValidateStatusEnum, FormTypeEnum } from '@/app/components/base/form/types'
import { getTransformedValuesWhenSecretInputPristine } from '@/app/components/base/form/utils/secret-input'
import BaseField from '../base-field'

const mockDynamicOptions = vi.fn()
const mockCopy = vi.fn()

vi.mock('@/hooks/use-i18n', () => ({
  useRenderI18nObject: () => (content: Record<string, string>) =>
    content.en_US ?? Object.values(content)[0] ?? '',
}))

vi.mock('@/service/use-triggers', () => ({
  useTriggerPluginDynamicOptions: (...args: unknown[]) => mockDynamicOptions(...args),
}))

vi.mock('foxact/use-clipboard', () => ({
  useClipboard: () => ({ copied: false, copy: mockCopy }),
}))

const renderBaseField = ({
  formSchema,
  defaultValues,
  fieldState,
  onChange,
  showCurrentValue = false,
  withOutsideButton = false,
}: {
  formSchema: FormSchema
  defaultValues?: Record<string, unknown>
  fieldState?: {
    validateStatus?: FormItemValidateStatusEnum
    errors?: string[]
    warnings?: string[]
  }
  onChange?: (field: string, value: unknown) => void
  showCurrentValue?: boolean
  withOutsideButton?: boolean
}) => {
  let formApi: AnyFormApi | undefined
  const TestComponent = () => {
    const form = useForm({
      defaultValues: defaultValues ?? { [formSchema.name]: '' },
      onSubmit: async () => {},
    })
    formApi = form as unknown as AnyFormApi

    return (
      <>
        <form.Field name={formSchema.name}>
          {(field) => (
            <BaseField
              field={field as unknown as AnyFieldApi}
              formSchema={formSchema}
              fieldState={fieldState}
              onChange={onChange}
            />
          )}
        </form.Field>
        {showCurrentValue && (
          <form.Subscribe selector={(state) => state.values[formSchema.name]}>
            {(value) => <div data-testid="field-value">{String(value)}</div>}
          </form.Subscribe>
        )}
        {withOutsideButton && <button type="button">Outside</button>}
      </>
    )
  }

  const result = render(<TestComponent />)
  return { ...result, form: formApi as AnyFormApi }
}

describe('BaseField', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mockDynamicOptions.mockReturnValue({
      data: undefined,
      isLoading: false,
      error: null,
    })
  })

  it('should render text input and propagate changes', async () => {
    const onChange = vi.fn()
    renderBaseField({
      formSchema: {
        type: FormTypeEnum.textInput,
        name: 'title',
        label: 'Title',
        required: true,
      },
      defaultValues: { title: 'Hello' },
      onChange,
    })

    const input = screen.getByDisplayValue('Hello')
    expect(input).toHaveValue('Hello')

    await act(async () => {
      fireEvent.change(input, { target: { value: 'Updated' } })
    })
    expect(onChange).toHaveBeenCalledWith('title', 'Updated')
    expect(screen.getByText('Title')).toBeInTheDocument()
    expect(screen.getAllByText('*')).toHaveLength(1)
  })

  it('should render only options that satisfy show_on conditions', async () => {
    renderBaseField({
      formSchema: {
        type: FormTypeEnum.select,
        name: 'mode',
        label: 'Mode',
        required: false,
        options: [
          { label: 'Alpha', value: 'alpha' },
          { label: 'Beta', value: 'beta', show_on: [{ variable: 'enabled', value: 'yes' }] },
        ],
      },
      defaultValues: { mode: 'alpha', enabled: 'no' },
    })

    await act(async () => {
      fireEvent.click(screen.getByText('Alpha'))
    })
    expect(screen.queryByText('Beta')).not.toBeInTheDocument()
  })

  it('should not render current select value when it is filtered out by show_on conditions', () => {
    renderBaseField({
      formSchema: {
        type: FormTypeEnum.select,
        name: 'mode',
        label: 'Mode',
        required: false,
        options: [
          { label: 'Alpha', value: 'alpha' },
          { label: 'Beta', value: 'beta', show_on: [{ variable: 'enabled', value: 'yes' }] },
        ],
      },
      defaultValues: { mode: 'beta', enabled: 'no' },
    })

    expect(screen.getByRole('combobox', { name: 'Mode' })).not.toHaveTextContent('beta')
    expect(screen.getByRole('combobox', { name: 'Mode' })).toHaveTextContent(
      'common.placeholder.input',
    )
  })

  it('should render dynamic select loading state', () => {
    mockDynamicOptions.mockReturnValue({
      data: undefined,
      isLoading: true,
      error: null,
    })

    renderBaseField({
      formSchema: {
        type: FormTypeEnum.dynamicSelect,
        name: 'plugin',
        label: 'Plugin',
        required: false,
      },
      defaultValues: { plugin: '' },
    })

    expect(screen.getByText('common.dynamicSelect.loading')).toBeInTheDocument()
  })

  it('should update value when users click a radio option', async () => {
    const onChange = vi.fn()
    renderBaseField({
      formSchema: {
        type: FormTypeEnum.radio,
        name: 'visibility',
        label: 'Visibility',
        required: false,
        options: [
          { label: 'Public', value: 'public' },
          { label: 'Private', value: 'private' },
        ],
      },
      defaultValues: { visibility: 'public' },
      onChange,
    })

    const radioGroup = screen.getByRole('radiogroup', { name: 'Visibility' })
    expect(radioGroup).toHaveClass('flex')
    expect(radioGroup).toHaveClass('items-center')
    expect(radioGroup).not.toHaveClass('flex-col')

    await act(async () => {
      fireEvent.click(screen.getByText('Private'))
    })
    expect(onChange).toHaveBeenCalledWith('visibility', 'private')
  })

  it('should show validation message when field state has an error', () => {
    renderBaseField({
      formSchema: {
        type: FormTypeEnum.textInput,
        name: 'name',
        label: 'Name',
        required: false,
      },
      fieldState: {
        validateStatus: FormItemValidateStatusEnum.Error,
        errors: ['Name is required'],
      },
    })

    expect(screen.getByText('Name is required')).toBeInTheDocument()
  })

  it('should render description and help link when provided', () => {
    renderBaseField({
      formSchema: {
        type: FormTypeEnum.textInput,
        name: 'doc',
        label: 'Documentation',
        required: false,
        description: 'Read the description',
        url: 'https://example.com/help',
        help: 'Open help docs',
      },
      defaultValues: { doc: '' },
    })

    expect(screen.getByText('Read the description')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Open help docs' })).toHaveAttribute(
      'href',
      'https://example.com/help',
    )
  })

  it('should expose provider help as a tooltip when no help link is configured', async () => {
    renderBaseField({
      formSchema: {
        type: FormTypeEnum.secretInput,
        name: 'credential',
        label: 'Credential',
        required: false,
        help: 'How this credential is used',
      },
      defaultValues: { credential: '' },
    })

    fireEvent.click(screen.getByRole('button', { name: 'How this credential is used' }))
    expect(await screen.findByRole('dialog')).toHaveTextContent('How this credential is used')
  })

  it('should render secret input with password type', () => {
    const onChange = vi.fn()
    renderBaseField({
      formSchema: {
        type: FormTypeEnum.secretInput,
        name: 'token',
        label: 'Token',
        required: false,
        showCopy: true,
      },
      defaultValues: { token: 'abc' },
      onChange,
    })

    const input = screen.getByDisplayValue('abc')
    expect(input.tagName).toBe('INPUT')
    expect(input).toHaveAttribute('type', 'password')
    expect(input).toHaveAttribute('name', 'token')
    expect(screen.getByRole('button')).toBeInTheDocument()

    fireEvent.change(input, { target: { value: 'single-line-key' } })
    expect(onChange).toHaveBeenCalledWith('token', 'single-line-key')
    expect(screen.getByDisplayValue('single-line-key').tagName).toBe('INPUT')
    expect(screen.getByDisplayValue('single-line-key')).toHaveAttribute('type', 'password')
  })

  it('should keep focus, keyboard input, and LF form values after a multiline paste', async () => {
    const user = userEvent.setup()
    const onChange = vi.fn()
    const formSchema: FormSchema = {
      type: FormTypeEnum.secretInput,
      name: 'pem_secret',
      label: 'PEM secret',
      required: false,
    }
    const { form } = renderBaseField({
      formSchema,
      defaultValues: { pem_secret: '' },
      onChange,
      withOutsideButton: true,
    })

    const input = screen.getByPlaceholderText('common.placeholder.input')
    expect(input.tagName).toBe('INPUT')
    await user.click(input)
    await user.paste('first line\r\n\r\nsecond line\r')

    const pastedValue = 'first line\n\nsecond line\n'
    const textarea = screen.getByPlaceholderText('common.placeholder.input') as HTMLTextAreaElement
    expect(textarea.tagName).toBe('TEXTAREA')
    expect(textarea).toHaveFocus()
    expect(textarea).toHaveValue(pastedValue)
    expect(textarea).toHaveAttribute('spellcheck', 'false')
    expect(textarea).toHaveAttribute('autocorrect', 'off')
    expect(textarea).toHaveAttribute('autocapitalize', 'off')
    expect(textarea.selectionStart).toBe(pastedValue.length)
    expect(textarea.selectionEnd).toBe(pastedValue.length)
    expect(onChange).toHaveBeenLastCalledWith('pem_secret', pastedValue)
    expect(form.store.state.values.pem_secret).toBe(pastedValue)

    await user.keyboard('third')
    const editedValue = `${pastedValue}third`
    expect(textarea).toHaveFocus()
    expect(textarea).toHaveValue(editedValue)
    expect(form.store.state.values.pem_secret).toBe(editedValue)
    expect(getTransformedValuesWhenSecretInputPristine([formSchema], form).pem_secret).toBe(
      editedValue,
    )

    await user.click(screen.getByRole('button', { name: 'Outside' }))
    expect(textarea).not.toHaveFocus()
    expect(textarea).toHaveValue('••••••••••\n\n•••••••••••\n•••••')
    expect(form.store.state.values.pem_secret).toBe(editedValue)
    expect(getTransformedValuesWhenSecretInputPristine([formSchema], form).pem_secret).toBe(
      editedValue,
    )
  })

  it('should normalize pasted line endings and restore the caret after replacing a selection', async () => {
    const user = userEvent.setup()
    const onChange = vi.fn()
    const formSchema: FormSchema = {
      type: FormTypeEnum.secretInput,
      name: 'other_secret',
      label: 'Other secret',
      required: false,
    }
    const { form } = renderBaseField({
      formSchema,
      defaultValues: { other_secret: 'prefix--suffix' },
      onChange,
    })

    const input = screen.getByDisplayValue('prefix--suffix') as HTMLInputElement
    await user.click(input)
    input.setSelectionRange(7, 8)
    await user.paste('middle\r\nnext\rlast')

    const pastedValue = 'prefix-middle\nnext\nlastsuffix'
    const textarea = screen.getByPlaceholderText('common.placeholder.input') as HTMLTextAreaElement
    expect(textarea).toHaveFocus()
    expect(textarea.selectionStart).toBe(23)
    expect(textarea.selectionEnd).toBe(23)
    expect(onChange).toHaveBeenLastCalledWith('other_secret', pastedValue)
    expect(form.store.state.values.other_secret).toBe(pastedValue)

    await user.keyboard('!')
    expect(form.store.state.values.other_secret).toBe('prefix-middle\nnext\nlast!suffix')
  })

  it('should keep DOM focus and focus state aligned when an external value enables multiline', async () => {
    const user = userEvent.setup()
    const { form } = renderBaseField({
      formSchema: {
        type: FormTypeEnum.secretInput,
        name: 'other_secret',
        label: 'Other secret',
        required: false,
      },
      defaultValues: { other_secret: 'single-value' },
    })

    const input = screen.getByDisplayValue('single-value')
    await user.click(input)
    expect(input).toHaveFocus()

    act(() => {
      form.setFieldValue('other_secret', 'external\r\nvalue')
    })

    const textarea = screen.getByPlaceholderText('common.placeholder.input') as HTMLTextAreaElement
    expect(textarea.tagName).toBe('TEXTAREA')
    expect(textarea).toHaveFocus()
    expect(form.store.state.values.other_secret).toBe('external\r\nvalue')

    textarea.setSelectionRange(textarea.value.length, textarea.value.length)
    await user.keyboard('!')
    expect(form.store.state.values.other_secret).toBe('external\nvalue!')
  })
  it('should restore a stable single-line password input whenever a multiline secret is cleared', async () => {
    const user = userEvent.setup()
    const { form } = renderBaseField({
      formSchema: {
        type: FormTypeEnum.secretInput,
        name: 'other_secret',
        label: 'Other secret',
        required: false,
      },
      defaultValues: { other_secret: 'first line\nsecond line' },
      withOutsideButton: true,
    })

    const textarea = document.getElementById('other_secret') as HTMLTextAreaElement
    await user.click(textarea)
    await user.clear(textarea)

    const input = document.getElementById('other_secret') as HTMLInputElement
    expect(input.tagName).toBe('INPUT')
    expect(input).toHaveAttribute('type', 'password')
    expect(input).toHaveValue('')
    expect(input).toHaveFocus()
    expect(form.store.state.values.other_secret).toBe('')

    await user.keyboard('fresh-secret')
    expect(input).toHaveValue('fresh-secret')
    expect(form.store.state.values.other_secret).toBe('fresh-secret')

    await user.paste('new first line\nnew second line')
    const nextTextarea = document.getElementById('other_secret') as HTMLTextAreaElement
    expect(nextTextarea.tagName).toBe('TEXTAREA')
    expect(nextTextarea).toHaveFocus()
    await user.clear(nextTextarea)

    const nextInput = document.getElementById('other_secret') as HTMLInputElement
    expect(nextInput.tagName).toBe('INPUT')
    expect(nextInput).toHaveValue('')
    expect(nextInput).toHaveFocus()
    expect(form.store.state.values.other_secret).toBe('')

    await user.click(screen.getByRole('button', { name: 'Outside' }))
    expect(nextInput).not.toHaveFocus()
    expect(nextInput.tagName).toBe('INPUT')
  })

  it('should keep disabled multiline values masked without changing pristine submission', () => {
    const initialValue = 'alpha\r\n\r\nbeta\rgamma'
    const formSchema: FormSchema = {
      type: FormTypeEnum.secretInput,
      name: 'other_secret',
      label: 'Other secret',
      required: false,
      placeholder: 'Enter a secret',
      disabled: true,
      showCopy: true,
    }
    const { form } = renderBaseField({
      formSchema,
      defaultValues: { other_secret: initialValue },
      fieldState: {
        validateStatus: FormItemValidateStatusEnum.Error,
        errors: ['Invalid secret'],
      },
    })

    const textarea = screen.getByPlaceholderText('Enter a secret')
    expect(textarea).toHaveValue('•••••\n\n••••\n•••••')
    expect(textarea).toHaveAttribute('id', 'other_secret')
    expect(textarea).toHaveAttribute('name', 'other_secret')
    expect(textarea).toHaveAttribute('placeholder', 'Enter a secret')
    expect(textarea).toBeDisabled()
    expect(textarea).toHaveClass('border-components-input-border-destructive')
    expect(screen.getByRole('button')).toBeInTheDocument()
    expect(form.store.state.values.other_secret).toBe(initialValue)
    expect(getTransformedValuesWhenSecretInputPristine([formSchema], form).other_secret).toBe(
      '[__HIDDEN__]',
    )
  })

  it('should edit with LF line endings and copy the real value instead of the mask', async () => {
    const user = userEvent.setup()
    const onChange = vi.fn()
    const initialValue = 'alpha\r\n\r\nbeta\rgamma'
    const normalizedValue = 'alpha\n\nbeta\ngamma'
    const formSchema: FormSchema = {
      type: FormTypeEnum.secretInput,
      name: 'other_secret',
      label: 'Other secret',
      required: false,
      showCopy: true,
    }
    const { form } = renderBaseField({
      formSchema,
      defaultValues: { other_secret: initialValue },
      onChange,
    })

    const textarea = screen.getByPlaceholderText('common.placeholder.input') as HTMLTextAreaElement
    expect(textarea).toHaveValue('•••••\n\n••••\n•••••')
    expect(form.store.state.values.other_secret).toBe(initialValue)
    expect(getTransformedValuesWhenSecretInputPristine([formSchema], form).other_secret).toBe(
      '[__HIDDEN__]',
    )

    await user.click(textarea)
    expect(textarea).toHaveFocus()
    expect(textarea).toHaveValue(normalizedValue)
    textarea.setSelectionRange(normalizedValue.length, normalizedValue.length)
    await user.keyboard('!')

    const editedValue = `${normalizedValue}!`
    expect(onChange).toHaveBeenLastCalledWith('other_secret', editedValue)
    expect(form.store.state.values.other_secret).toBe(editedValue)
    expect(getTransformedValuesWhenSecretInputPristine([formSchema], form).other_secret).toBe(
      editedValue,
    )

    await user.click(screen.getByRole('button'))
    expect(mockCopy).toHaveBeenCalledWith(editedValue)
    expect(textarea).toHaveValue('•••••\n\n••••\n••••••')
    expect(form.store.state.values.other_secret).toBe(editedValue)
  })

  it('should render number input with number type', () => {
    renderBaseField({
      formSchema: {
        type: FormTypeEnum.textNumber,
        name: 'count',
        label: 'Count',
        required: false,
      },
      defaultValues: { count: 7 },
    })

    expect(screen.getByDisplayValue('7')).toHaveAttribute('type', 'number')
  })

  it('should render translated object label content', () => {
    renderBaseField({
      formSchema: {
        type: FormTypeEnum.textInput,
        name: 'title_i18n',
        label: { en_US: 'Localized title', zh_Hans: '标题' },
        required: false,
      },
      defaultValues: { title_i18n: '' },
    })

    expect(screen.getByText('Localized title')).toBeInTheDocument()
  })

  it('should render dynamic options and allow selecting one', async () => {
    const user = userEvent.setup()
    mockDynamicOptions.mockReturnValue({
      data: {
        options: [{ label: { en_US: 'Option A', zh_Hans: '选项A' }, value: 'a' }],
      },
      isLoading: false,
      error: null,
    })

    renderBaseField({
      formSchema: {
        type: FormTypeEnum.dynamicSelect,
        name: 'plugin_option',
        label: 'Plugin option',
        required: false,
      },
      defaultValues: { plugin_option: '' },
    })

    await user.click(screen.getByRole('combobox', { name: 'Plugin option' }))
    await user.click(screen.getByRole('option', { name: 'Option A' }))
    expect(screen.getByRole('combobox', { name: 'Plugin option' })).toHaveTextContent('Option A')
  })

  it('should preserve multiple dynamic select values', async () => {
    const user = userEvent.setup()
    mockDynamicOptions.mockReturnValue({
      data: {
        options: [
          { label: { en_US: 'Option A', zh_Hans: '选项A' }, value: 'a' },
          { label: { en_US: 'Option B', zh_Hans: '选项B' }, value: 'b' },
        ],
      },
      isLoading: false,
      error: null,
    })

    renderBaseField({
      formSchema: {
        type: FormTypeEnum.dynamicSelect,
        name: 'plugin_options',
        label: 'Plugin options',
        required: false,
        multiple: true,
      },
      defaultValues: { plugin_options: ['a'] },
      showCurrentValue: true,
    })

    expect(screen.getByRole('combobox', { name: 'Plugin options' })).toHaveTextContent(
      'common.dynamicSelect.selected',
    )

    await user.click(screen.getByRole('combobox', { name: 'Plugin options' }))
    await user.click(screen.getByRole('option', { name: 'Option B' }))

    expect(screen.getByTestId('field-value')).toHaveTextContent('a,b')
  })

  it('should update boolean field when users choose false', async () => {
    renderBaseField({
      formSchema: {
        type: FormTypeEnum.boolean,
        name: 'enabled',
        label: 'Enabled',
        required: false,
      },
      defaultValues: { enabled: true },
      showCurrentValue: true,
    })

    expect(screen.getByTestId('field-value')).toHaveTextContent('true')
    await act(async () => {
      fireEvent.click(screen.getByText('False'))
    })
    expect(screen.getByTestId('field-value')).toHaveTextContent('false')
  })

  it('should render warning message when field state has a warning', () => {
    renderBaseField({
      formSchema: {
        type: FormTypeEnum.textInput,
        name: 'warning_field',
        label: 'Warning field',
        required: false,
      },
      fieldState: {
        validateStatus: FormItemValidateStatusEnum.Warning,
        warnings: ['This is a warning'],
      },
    })

    expect(screen.getByText('This is a warning')).toBeInTheDocument()
  })

  it('should render infotip when tooltip content is provided', async () => {
    const user = userEvent.setup()

    renderBaseField({
      formSchema: {
        type: FormTypeEnum.textInput,
        name: 'info',
        label: 'Info',
        required: false,
        tooltip: 'Extra info',
      },
    })

    expect(screen.getByText('Info')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Extra info' }))

    expect(screen.getByText('Extra info')).toBeInTheDocument()
  })

  it('should render checkbox list and handle changes', async () => {
    renderBaseField({
      formSchema: {
        type: FormTypeEnum.checkbox,
        name: 'features',
        label: 'Features',
        required: false,
        options: [
          { label: 'Feature A', value: 'a' },
          { label: 'Feature B', value: 'b' },
        ],
      },
      defaultValues: { features: ['a'] },
    })

    expect(screen.getByText('Feature A')).toBeInTheDocument()
    expect(screen.getByText('Feature B')).toBeInTheDocument()
    await act(async () => {
      fireEvent.click(screen.getByText('Feature B'))
    })

    const checkboxB = screen.getByRole('checkbox', { name: 'Feature B' })
    expect(checkboxB).toHaveAttribute('aria-checked', 'true')
  })

  it('should handle dynamic select error state', () => {
    mockDynamicOptions.mockReturnValue({
      data: undefined,
      isLoading: false,
      error: new Error('Failed'),
    })
    renderBaseField({
      formSchema: {
        type: FormTypeEnum.dynamicSelect,
        name: 'ds_error',
        label: 'DS Error',
        required: false,
      },
    })
    expect(screen.getByText('common.placeholder.input')).toBeInTheDocument()
  })

  it('should handle dynamic select no data state', () => {
    mockDynamicOptions.mockReturnValue({
      data: { options: [] },
      isLoading: false,
      error: null,
    })
    renderBaseField({
      formSchema: {
        type: FormTypeEnum.dynamicSelect,
        name: 'ds_empty',
        label: 'DS Empty',
        required: false,
      },
    })
    expect(screen.getByText('common.placeholder.input')).toBeInTheDocument()
  })

  it('should render radio buttons in vertical layout when length >= 3', () => {
    renderBaseField({
      formSchema: {
        type: FormTypeEnum.radio,
        name: 'vertical_radio',
        label: 'Vertical',
        required: false,
        options: [
          { label: 'O1', value: '1' },
          { label: 'O2', value: '2' },
          { label: 'O3', value: '3' },
        ],
      },
    })
    expect(screen.getByText('O1')).toBeInTheDocument()
    expect(screen.getByText('O2')).toBeInTheDocument()
    expect(screen.getByText('O3')).toBeInTheDocument()

    const radioGroup = screen.getByRole('radiogroup', { name: 'Vertical' })
    expect(radioGroup).toHaveClass('flex-col')
    expect(radioGroup).toHaveClass('items-stretch')
    expect(radioGroup).not.toHaveClass('items-center')
  })

  it('should render radio UI when showRadioUI is true', () => {
    renderBaseField({
      formSchema: {
        type: FormTypeEnum.radio,
        name: 'ui_radio',
        label: 'UI Radio',
        required: false,
        showRadioUI: true,
        options: [{ label: 'Option 1', value: '1' }],
      },
    })
    expect(screen.getByText('Option 1')).toBeInTheDocument()
    expect(screen.getByRole('radiogroup', { name: 'UI Radio' })).toBeInTheDocument()
  })

  it('should return empty string for null content in getTranslatedContent', () => {
    renderBaseField({
      formSchema: {
        type: FormTypeEnum.textInput,
        name: 'null_label',
        label: null as unknown as string,
        required: false,
      },
    })
    // Expecting translatedLabel to be '' so title block only renders required * if applicable
    expect(screen.queryByText('*')).not.toBeInTheDocument()
  })
})
