import type { TFunction } from 'i18next'
import type { FormGroup, FormSchema } from '@/app/components/base/form/types'

export type CredentialFormGuide = {
  notice?: string
  groups: FormGroup[]
  formSchemas: FormSchema[]
}

export type CredentialFormGuideBuilder = (
  schemas: FormSchema[],
  t: TFunction,
) => CredentialFormGuide | null
