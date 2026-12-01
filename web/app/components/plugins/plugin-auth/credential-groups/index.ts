import type { TFunction } from 'i18next'
import type { CredentialFormGuide, CredentialFormGuideBuilder } from './types'
import type { FormSchema } from '@/app/components/base/form/types'
import { buildCodingCredentialFormGuide } from './coding'

const builders = new Map<string, CredentialFormGuideBuilder>([
  ['coding-tools', buildCodingCredentialFormGuide],
  ['coding_tools', buildCodingCredentialFormGuide],
])

const normalizeProviderName = (provider: string) => {
  const name = provider.split('/').pop() || provider
  return name.split(':')[0] || name
}

export const getCredentialFormGuide = (
  provider: string,
  schemas: FormSchema[],
  t: TFunction,
): CredentialFormGuide | null => {
  const builder = builders.get(normalizeProviderName(provider))
  return builder?.(schemas, t) ?? null
}
