/**
 * litellm provider 白名单的展示元数据（ADR-3/ADR-9）。
 *
 * 必须与后端 api/core/model_config/entities.py 的 SUPPORTED_LITELLM_PROVIDERS 保持一致；
 * 后端才有最终校验权，这里只负责表单展示与 api_base 字段模板。
 */

export type ModelProviderApiBaseMode = 'optional' | 'required'

export type ModelProviderOption = {
  value: string
  label: string
  /** 官方 provider 免 api_base（留空走默认端点）；自建/聚合端点必填。 */
  apiBase: ModelProviderApiBaseMode
  /** docs.litellm.ai/docs/providers/<docPath> */
  docPath: string
}

export const LITELLM_PROVIDER_DOC_BASE = 'https://docs.litellm.ai/docs/providers'

export const MODEL_PROVIDER_OPTIONS: ModelProviderOption[] = [
  { value: 'openai', label: 'OpenAI', apiBase: 'optional', docPath: 'openai' },
  { value: 'anthropic', label: 'Anthropic', apiBase: 'optional', docPath: 'anthropic' },
  { value: 'gemini', label: 'Google Gemini', apiBase: 'optional', docPath: 'gemini' },
  { value: 'deepseek', label: 'DeepSeek', apiBase: 'optional', docPath: 'deepseek' },
  { value: 'cohere', label: 'Cohere', apiBase: 'optional', docPath: 'cohere' },
  { value: 'mistral', label: 'Mistral AI', apiBase: 'optional', docPath: 'mistral' },
  { value: 'dashscope', label: 'Alibaba DashScope', apiBase: 'optional', docPath: 'dashscope' },
  { value: 'xai', label: 'xAI', apiBase: 'optional', docPath: 'xai' },
  { value: 'openrouter', label: 'OpenRouter', apiBase: 'optional', docPath: 'openrouter' },
  { value: 'azure_ai', label: 'Azure AI', apiBase: 'required', docPath: 'azure_ai' },
  { value: 'lm_studio', label: 'LM Studio', apiBase: 'required', docPath: 'lmstudio' },
]

export const modelProviderOption = (value: string): ModelProviderOption | undefined =>
  MODEL_PROVIDER_OPTIONS.find(option => option.value === value)
