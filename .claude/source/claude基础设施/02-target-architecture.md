# Claude 基础设施目标架构

## 1. 总体结构

目标目录结构：

```text
.claude/
  settings.json
  rules/
  skills/
  agents/
  commands/
  workflows/
  hooks/
  source/
    claude基础设施/
.mcp.json
```

## 2. 分层职责

| 层                   | 目录/文件                               | 职责                                                  |
| -------------------- | --------------------------------------- | ----------------------------------------------------- |
| 项目记忆             | `CLAUDE.md`、`AGENTS.md`                | 项目总纲、不可违反的工程约束                          |
| Rules                | `.claude/rules/`                        | 路径敏感规则，回答“怎么写”                            |
| Skills               | `.claude/skills/`                       | 可复用方法论和操作手册，回答“怎么做某类事”            |
| Agents               | `.claude/agents/`                       | 专职子代理，回答“谁来做”                              |
| Commands             | `.claude/commands/`                     | 用户显式入口，回答“从哪里开始”                        |
| Workflows            | `.claude/workflows/`                    | 多 agent 可编程编排，处理复杂任务                     |
| Hooks                | `.claude/hooks/`                        | 安全、审计、变更守卫                                  |
| MCP                  | `.mcp.json`                             | 外部工具接入                                          |
| LSP                  | plugin / settings                       | 语义级代码理解                                        |
| Source docs          | `.claude/source/claude基础设施/`        | 基础设施建设中间文档                                  |
| External methodology | plugins / imported skills / source docs | Matt Pocock Skills 与 BMAD 的协同参考，不覆盖项目规则 |

## 3. 推荐最终目录

```text
.claude/
  settings.json

  rules/
    language.md
    api-python.md
    api-tenant-boundary.md
    web-frontend.md
    e2e-playwright.md
    docker-release.md
    docs-action.md
    agentforge-target.md
    deletion-safety.md
    clean-code.mini.md
    clean-architecture.mini.md

  skills/
    backend-code-review -> ../../.agents/skills/backend-code-review
    frontend-code-review -> ../../.agents/skills/frontend-code-review
    frontend-testing -> ../../.agents/skills/frontend-testing
    how-to-write-component -> ../../.agents/skills/how-to-write-component
    e2e-cucumber-playwright -> ../../.agents/skills/e2e-cucumber-playwright
    dify-backend-commands/
    dify-frontend-commands/
    dify-test-strategy/
    tenant-boundary-review/
    agent-sdk-integration/
    agent-runtime-security/
    docs-action-summarizer/
    migration-decision-log/

  agents/
    deletion-impact-scanner.md
    stub-debt-auditor.md
    api-surface-diff.md
    agent-sdk-integration-planner.md
    agent-runtime-security-reviewer.md
    architecture-drift-auditor.md
    docs-action-curator.md
    backend-boundary-reviewer.md
    frontend-contract-reviewer.md
    e2e-reviewer.md

  commands/
    dify/
      review-changes.md
      scan-deletion.md
      audit-stubs.md
      api-surface-diff.md
      agent-sdk-plan.md
      runtime-security-review.md
      docs-action-scan.md
      verify-startup.md
      workflow-removal-audit.md

  workflows/
    review-changes.js
    deletion-impact.js
    agent-sdk-migration.js

  hooks/
    guard-bash.mjs
    audit-tool-use.mjs
    file-change-guard.mjs

  source/
    claude基础设施/
      methodology-coordination.md
```

可选外部协同：

- `mattpocock-skills`：作为澄清、spec、tickets、TDD、diagnosis、code review 方法论参考或插件协同。
- `BMAD Planning Orchestrator`：作为大型任务 Analysis → Planning → Solutioning → Implementation-handoff 的 planning-only 协同。

外部方法论不得覆盖本仓 Dify-specific rules、tenant boundary、deletion safety 和 AgentForge target。

## 4. 运行原则

1. 大删除任务必须先扫描影响面。
2. Agent SDK 接入必须先规划 session、cwd、env、permission、message streaming。
3. 涉及多租户 runtime 的任务必须做安全审查。
4. 大 PR review 应使用多 agent workflow。
5. docs/action 只能作为线索，当前事实必须回查代码。
6. rules 保持短小，skills 放方法论，commands 做入口，workflows 做复杂编排。

## 5. 方法论协同层

本基础设施参考但不直接依赖两类外部方法论：

1. Matt Pocock Skills：用于小到中型工程任务的澄清、spec、tickets、TDD、diagnosis、codebase design 和 review discipline。
2. BMAD：用于大型迁移或平台级任务的 planning-only 生命周期：Analysis → Planning → Solutioning → Implementation-handoff。

落地原则：

- 小任务使用 Dify commands + Matt 风格反馈循环。
- 中型任务先 scan/plan，再 spec/tickets，再 implementation slices。
- 大型任务使用 BMAD 风格 handoff manifest 和 dependency waves，再进入具体 implementation。
- BMAD 不直接写代码，避免与 Dify repo-local agents/commands 的执行职责冲突。

详细协同见 `methodology-coordination.md`。

## 6. 最小可用版本

第一批只需要完成：

1. 修正现有 rules 路径。
2. 新增 Dify 专用 rules。
3. 新增 5 个核心 agents。
4. 新增 5 个核心 commands。
5. 写 usage-guide 初版。

完成后即可支撑：

- 删除影响扫描。
- stub 债务审计。
- API surface diff。
- Agent SDK 接入规划。
- runtime 安全审查。
- 提交前 review。
