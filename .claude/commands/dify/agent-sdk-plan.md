# /dify:agent-sdk-plan

Plan migration from legacy Dify execution paths to AgentForge powered by Claude Agent SDK.

## Usage

```text
/dify:agent-sdk-plan <entry>
```

`<entry>` may be an API, service, frontend page, worker path, old app/agent/workflow/chat execution concept, or module.

## Process

1. Use the `agent-sdk-integration-planner` agent.
2. Map legacy execution flow across backend, frontend, storage, streaming, tasks and deployment.
3. Classify preserve / replace / delete / compat / investigate.
4. Design SDK session, cwd/env isolation, permission/HITL, MCP/tools, streaming, audit and runtime deployment.
5. Produce staged implementation and rollback plan.
6. For large initiatives, add a BMAD-style handoff manifest with stories, disjoint file scopes, dependency waves and validation gates.
7. Recommend `/dify:runtime-security-review` before implementation.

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
