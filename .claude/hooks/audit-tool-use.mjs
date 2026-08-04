#!/usr/bin/env node

import { appendFileSync, mkdirSync, readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'

const input = readStdinJson()
const event = buildEvent(input)
const logPath = join(process.cwd(), '.claude', 'logs', 'tool-audit.jsonl')

try {
  mkdirSync(dirname(logPath), { recursive: true })
  appendFileSync(logPath, `${JSON.stringify(event)}\n`)
} catch (error) {
  console.error(`[claude audit-tool-use] failed to write audit log: ${error.message}`)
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

function buildEvent(payload) {
  const tool = payload?.tool_name || payload?.toolName || payload?.tool || 'unknown'
  const toolInput = payload?.tool_input || payload?.toolInput || {}
  return {
    timestamp: new Date().toISOString(),
    tool,
    cwd: process.cwd(),
    actionSummary: summarize(tool, toolInput),
  }
}

function summarize(tool, input) {
  if (tool === 'Bash' || input.command) {
    return redact(String(input.command || '')).slice(0, 500)
  }
  if (input.file_path || input.path) {
    return redact(String(input.file_path || input.path)).slice(0, 500)
  }
  return redact(JSON.stringify(input)).slice(0, 500)
}

function redact(value) {
  return value
    .replace(/(Authorization:\s*Bearer\s+)[^\s]+/gi, '$1***')
    .replace(
      /(access_token|refresh_token|api[_-]?key|client_secret|password|secret|token)=([^\s&]+)/gi,
      '$1=***',
    )
    .replace(/(DATABASE_URL|REDIS_URL)=([^\s]+)/gi, '$1=***')
}
