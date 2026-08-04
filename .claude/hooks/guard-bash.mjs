#!/usr/bin/env node

import { readFileSync } from 'node:fs'

const input = readStdinJson()
const command = getCommand(input)

if (!command) {
  process.exit(0)
}

const checks = [
  {
    level: 'deny',
    name: 'bypass hooks',
    pattern: /--no-verify\b/,
    message: 'Do not bypass git hooks with --no-verify.',
  },
  {
    level: 'deny',
    name: 'dangerous rm root/current dir',
    pattern: /\brm\s+(-[A-Za-z]*[rf][A-Za-z]*|-[A-Za-z]*[fr][A-Za-z]*)\s+(\/|\.|\.\/|\*|~)(\s|$)/,
    message: 'Refusing broad rm -rf against root/current/home/glob target.',
  },
  {
    level: 'deny',
    name: 'git reset hard',
    pattern: /\bgit\s+reset\s+--hard\b/,
    message: 'Refusing git reset --hard because it discards local changes.',
  },
  {
    level: 'deny',
    name: 'git clean force all',
    pattern: /\bgit\s+clean\s+[^\n;|&]*-[^\n;|&]*x[^\n;|&]*/,
    message: 'Refusing git clean with -x because it deletes ignored/untracked files.',
  },
  {
    level: 'deny',
    name: 'docker volume deletion',
    pattern: /\bdocker\s+compose\s+down\b[^\n;|&]*\s-v\b|\bdocker\s+volume\s+rm\b/,
    message: 'Refusing Docker volume deletion.',
  },
  {
    level: 'deny',
    name: 'remote shell pipe',
    pattern: /\b(curl|wget)\b[^\n|]*\|\s*(sh|bash)\b/,
    message: 'Refusing to pipe remote content directly into a shell.',
  },
  {
    level: 'warn',
    name: 'force push',
    pattern: /\bgit\s+push\b[^\n;|&]*(--force|-f)\b/,
    message: 'Force push is high risk and requires explicit user confirmation.',
  },
  {
    level: 'warn',
    name: 'env file access',
    pattern: /\b(cat|less|more|sed|awk|grep|rg|vim|nano|code)\b[^\n;|&]*\s\.env[\w.-]*/,
    message: 'Accessing .env files may expose secrets. Prefer examples or key names only.',
  },
]

for (const check of checks) {
  if (check.pattern.test(command)) {
    const prefix = check.level === 'deny' ? 'BLOCKED' : 'WARNING'
    console.error(`[claude guard-bash] ${prefix}: ${check.name}. ${check.message}`)
    if (check.level === 'deny') {
      process.exit(2)
    }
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

function getCommand(payload) {
  return payload?.tool_input?.command || payload?.toolInput?.command || payload?.command || ''
}
