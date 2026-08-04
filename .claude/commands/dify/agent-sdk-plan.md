# /dify:agent-sdk-plan

Plan migration from legacy Dify execution paths to AgentForge powered by Claude Agent SDK.

## Usage

```text
/dify:agent-sdk-plan <entry>
```

`<entry>` may be an API, service, frontend page, worker path, old app/agent/workflow/chat execution concept, or module.

## Process

1. Read `.claude/source/claude-agent-sdk/python-sdk-index.md` first for SDK doc navigation.
2. Use `.claude/source/claude-agent-sdk/python-sdk-cheatsheet.md` for common SDK concepts.
3. Only read relevant excerpts from `docs/action/API文档/python.md` when exact signatures or behavior matter.
4. Use the `agent-sdk-integration-planner` agent.
5. Map legacy execution flow across backend, frontend, storage, streaming, tasks and deployment.
6. Classify preserve / replace / delete / compat / investigate.
7. Design SDK session, cwd/env isolation, permission/HITL, MCP/tools, streaming, audit and runtime deployment.
8. Produce staged implementation and rollback plan.
9. For large initiatives, add a BMAD-style handoff manifest with stories, disjoint file scopes, dependency waves and validation gates.
10. Recommend `/dify:runtime-security-review` before implementation.

## Output

- Legacy execution map.
- Target runtime architecture.
- Session/cwd/env/permission/streaming design.
- API and frontend migration plan.
- Security review points.
- Implementation phases.
- Validation plan.
- Open questions and rollback plan.

This command is planning-first; do not implement until the plan is approved.
