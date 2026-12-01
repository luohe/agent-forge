import type { CredentialFormGuideBuilder } from './types'
import { FormTypeEnum } from '@/app/components/base/form/types'

const GIT_CREDENTIAL_FIELDS = [
  'git_transport',
  'git_username',
  'git_secret',
  'ssh_private_key',
  'enable_push',
]

export const buildCodingCredentialFormGuide: CredentialFormGuideBuilder = (schemas, t) => {
  const fieldNames = new Set(schemas.map((schema) => schema.name))
  const gitFields = GIT_CREDENTIAL_FIELDS.filter((name) => fieldNames.has(name))
  const groups = []
  const badge = t(($) => $['auth.credentialGroups.onDemand'], { ns: 'plugin' })
  const hasSshCredentials = fieldNames.has('ssh_private_key')
  const hasLegacyCredentials = fieldNames.has('git_username') || fieldNames.has('git_secret')
  const gitDescription = hasSshCredentials
    ? hasLegacyCredentials
      ? 'auth.credentialGroups.gitTransportDescription'
      : 'auth.credentialGroups.gitSshDescription'
    : hasLegacyCredentials
      ? 'auth.credentialGroups.gitLegacyDescription'
      : 'auth.credentialGroups.gitTransportDescription'
  const formSchemas = schemas.map((schema) => {
    if (
      schema.name === 'ssh_private_key' &&
      schema.type === FormTypeEnum.secretInput &&
      schema.showCopy === undefined
    ) {
      return { ...schema, showCopy: true }
    }
    return schema
  })

  if (gitFields.length) {
    groups.push({
      id: 'git-credentials',
      label: t(($) => $['auth.credentialGroups.git'], { ns: 'plugin' }),
      badge,
      description: t(($) => $[gitDescription], { ns: 'plugin' }),
      fields: gitFields,
    })
  }

  if (fieldNames.has('private_token')) {
    groups.push({
      id: 'api-token',
      label: t(($) => $['auth.credentialGroups.api'], { ns: 'plugin' }),
      badge,
      description: t(($) => $['auth.credentialGroups.apiDescription'], { ns: 'plugin' }),
      fields: ['private_token'],
    })
  }

  if (!groups.length) return null

  return {
    notice: t(($) => $['auth.credentialGroups.notice'], { ns: 'plugin' }),
    groups,
    formSchemas,
  }
}
