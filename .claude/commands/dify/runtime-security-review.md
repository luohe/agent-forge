# /dify:runtime-security-review

Review Claude Agent SDK runtime security, including multi-tenant boundaries, tools, MCP, cwd/env isolation, session ownership, streaming, permission prompts and audit logs.

## Usage

```text
/dify:runtime-security-review [scope]
```

`scope` may be a diff, file path, runtime design, API, session model, MCP config, or omitted for current relevant changes.

## Process

1. Use the `agent-runtime-security-reviewer` agent.
2. Inspect tenant/session ownership, cwd isolation, env/secret handling, tool policies, MCP permissions, SSE/WebSocket auth, HITL and audit logs.
3. Identify critical/high/medium/low risks.
4. Provide mitigations and validation methods.
5. Decide release gate: pass, blocked, or pass with follow-up.

## Output

- Security summary.
- Threat model assumptions.
- Findings by severity.
- Attack or misuse scenario.
- Evidence paths.
- Required mitigations.
- Validation methods.
- Release gate.

Backend policy must enforce final permissions; frontend permission UI is not sufficient as a security boundary.
