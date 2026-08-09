---
name: agent-sdk-integration
description: Use when planning or implementing Claude Agent SDK integration in AgentForge, including session, runtime adapter, tools, MCP, streaming, and frontend UI.
---

# Agent SDK Integration

## Local SDK docs loading strategy

Before making Python SDK API claims, read the lightweight index first:

- `.claude/source/claude-agent-sdk/python-sdk-index.md`

Use the cheatsheet for common concepts:

- `.claude/source/claude-agent-sdk/python-sdk-cheatsheet.md`

Only read relevant excerpts from the full source when exact signatures or behavior matter:

- `docs/action/API文档/python.md`

Do not load the full source document into context by default.

## Design checklist

- Legacy execution map.
- Preserve / replace / delete / compat matrix.
- SDK session lifecycle and persistence.
- Tenant/user/app/session ownership.
- CWD/workspace/worktree isolation.
- Env and secret injection boundary.
- Tool permission/HITL policy.
- MCP allowlist and per-tenant configuration.
- SSE/WebSocket message streaming, cancel and resume.
- Frontend generated client and UI migration.
- Audit logs, quotas, timeout, cleanup.
- Rollback and compatibility plan.

## Output

- Target architecture.
- API and frontend migration plan.
- Security review points.
- Implementation phases.
- Validation plan.
- Open questions.
