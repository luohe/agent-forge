---
name: agent-runtime-security
description: Use for security review of Claude Agent SDK runtime, tools, MCP, Bash/File permissions, cwd/env, session ownership, streaming, HITL, and audit logs.
---

# Agent Runtime Security

## Review areas

- Tenant and session ownership.
- CWD canonical path and symlink escape.
- Env whitelist and secret redaction.
- Bash/File tool allow/ask/deny policy.
- MCP server and tool-level permissions.
- SSE/WebSocket auth, resume, and event visibility.
- HITL permission request/decision binding.
- Audit log coverage.
- Cancel, timeout, quota and cleanup.
- Prompt injection against tools and MCP.

## Output

- Threat model.
- Findings by severity.
- Attack/misuse scenario.
- Evidence paths.
- Required mitigation.
- Validation method.
- Release gate.
