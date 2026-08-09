---
name: tenant-boundary-review
description: Use for backend, API, task, Agent SDK runtime, MCP/tool, file, knowledge, plugin, credential, or WebSocket/SSE changes that may affect tenant isolation.
---

# Tenant Boundary Review

## Check

- Every tenant-owned read/write is scoped by complete owner chain.
- Do not trust tenant, user, app, session, or resource IDs from frontend payload alone.
- Reconstruct trusted references from database state after API, async, WebSocket/SSE, or tool boundaries.
- Celery tasks re-check ownership and remain idempotent.
- File, knowledge, plugin, MCP and credential access is tenant-scoped.
- Agent runtime session, cwd, env, tool policy and streaming events are tenant/session scoped.

## Output

- Tenant boundary summary.
- Potential cross-tenant paths.
- Required backend checks.
- Tests or manual verification.
- Blocking issues before merge/release.
