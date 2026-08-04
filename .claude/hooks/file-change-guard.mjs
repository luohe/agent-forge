#!/usr/bin/env node

import { readFileSync } from 'node:fs'

const input = readStdinJson()
const path = getPath(input)

if (!path) {
  process.exit(0)
}

const normalized = path.replaceAll('\\', '/')

const sensitive = [
  {
    pattern: /(^|\/)\.env(\.|$)/,
    level: 'warn',
    message: 'Changing .env files may expose or alter secrets.',
  },
  {
    pattern: /(^|\/)\.mcp\.json$/,
    level: 'warn',
    message: 'Changing MCP config affects external tool access.',
  },
  {
    pattern: /(^|\/)\.claude\/settings\.json$/,
    level: 'warn',
    message: 'Changing Claude settings affects permissions and hooks.',
  },
  {
    pattern: /(^|\/)api\/models\//,
    level: 'warn',
    message: 'Changing models may affect data compatibility.',
  },
  {
    pattern: /(^|\/)api\/migrations\//,
    level: 'warn',
    message: 'Changing migrations may affect database compatibility.',
  },
  {
    pattern: /(^|\/)docker\//,
    level: 'warn',
    message: 'Changing docker assets may affect deployment.',
  },
  {
    pattern: /(^|\/)web\/i18n\//,
    level: 'warn',
    message: 'Changing i18n requires all supported locales to stay aligned.',
  },
]

for (const item of sensitive) {
  if (item.pattern.test(normalized)) {
    console.error(`[claude file-change-guard] WARNING: ${item.message} Path: ${normalized}`)
  }
}

process.exit(0)

function readStdinJson() {
  try {
    const raw = readFileSync(0, 'utf8')
    return raw.trim() ? JSON.parse(raw) : {}
  } catch {
    return {}
  }
}

function getPath(payload) {
  return (
    payload?.tool_input?.file_path ||
    payload?.toolInput?.file_path ||
    payload?.file_path ||
    payload?.path ||
    ''
  )
}
