# Workflows Reference

本文档定义 `.claude/workflows/` 中 dynamic workflows 的使用方式、阶段、调用 agents、输出、成本和失败处理。

Workflow 用于需要多 agent 协作、结构化编排、对抗验证或跨模块分析的任务。普通小改动优先使用 command + 单 agent；大型删除、迁移和 review 再使用 workflow。

## 总体原则

1. Workflow 适合复杂任务，不适合作为所有任务默认入口。
2. 每个 workflow 必须有清晰输入和终止条件。
3. Findings 必须经过验证或标注为未经验证。
4. 修改型 workflow 应先输出计划，再由用户确认执行。
5. 对大仓扫描要分阶段，避免一次性读全仓库。
6. 大型规划参考 BMAD：Analysis → Planning → Solutioning → Implementation-handoff。
7. BMAD-style workflow 只做规划和交接，不直接写业务代码。

## `bmad-planning`

### 适用场景

- Agent SDK runtime、workflow removal、平台级安全架构等大型任务。
- 多个 agent 或多轮会话会参与的计划。
- 需要把工作拆成互不冲突的 stories 和 dependency waves。

### 阶段

1. **Analysis**：扫描当前代码、docs/action、约束和风险。
2. **Planning**：确定目标、范围、非目标、里程碑和验收标准。
3. **Solutioning**：形成统一架构、数据模型、API 风格、安全策略和命名。
4. **Implementation-handoff**：输出 story 列表、disjoint file scope、dependency waves、validation gates 和 handoff manifest。

### 输出

```markdown
# BMAD Planning Handoff

## Initiative

## Analysis Summary

## Target Architecture

## Decisions

## Stories

## Dependency Waves

## File Ownership

## Validation Gates

## Risks

## Handoff Manifest
```

### 注意事项

- 只做 planning/orchestration，不直接实现业务代码。
- 不覆盖 Dify-specific rules 和安全边界。
- 每个 story 进入实施前仍需按本仓 commands/agents 执行。

## `review-changes`

### 适用场景

- 提交前 review 当前 git diff。
- 大改后检查 backend/frontend/e2e/docker/docs 影响。
- Agent SDK runtime 或 workflow 删除相关 PR 的多维审查。

### 输入

- 当前 git diff。
- 可选：用户指定关注点，如 security、API、frontend、tenant。
- 可选：变更背景。

### 阶段

1. **Diff 分组**
   - backend: `api/**`
   - frontend: `web/**`、`packages/**`
   - e2e: `e2e/**`
   - docker/release: `docker/**`、`.env*`、compose 文件
   - docs: `docs/**`、`.claude/source/**`

2. **并行审查**
   - backend diff → `backend-boundary-reviewer`
   - frontend diff → `frontend-contract-reviewer`
   - e2e diff → `e2e-reviewer`
   - 架构性 diff → `architecture-drift-auditor`
   - runtime/security diff → `agent-runtime-security-reviewer`
   - docs/action diff → `docs-action-curator`

3. **Finding 去重与验证**
   - 合并重复 findings。
   - 对高风险 finding 做 adversarial verification。
   - 将未验证发现标记为 `plausible`。

4. **输出验证建议**
   - 结合 `dify-test-strategy` 输出最小验证命令。
   - 标注 CI-only 或手动验证项。

### 输出

```markdown
# Review Changes Report

## Summary

## Changed Areas

## Confirmed Findings

## Plausible Findings

## Architecture / Security Risks

## Recommended Fixes

## Recommended Validation

## Manual Review Required
```

### 成本/耗时注意事项

- 小 diff：2-5 分钟。
- 中等 diff：5-15 分钟。
- 大规模删除/迁移：15-40 分钟。
- 如 diff 过大，应先按路径分批 review。

### 失败处理

- diff 过大：输出分批建议。
- agent 结果冲突：保留证据，交由主流程判断。
- 无法验证：标记为 `plausible`，不作为 confirmed finding。

## `deletion-impact`

### 适用场景

- 删除旧 Dify workflow、agent、sandbox、socket.io 相关代码前。
- 删除 route、service、task、model、配置、前端页面前。
- 大规模清理残留引用前。

### 输入

```ts
{
  target: string,
  scope?: string[],
  reason?: string,
  preserveCompatibility?: boolean
}
```

### 阶段

1. **Target 归一化**
   - 识别 target 是路径、symbol、API、任务、配置还是业务概念。
   - 如果模糊，先输出候选项并要求确认。

2. **多维引用扫描**
   - Python imports / symbol references。
   - routes / API resources。
   - Celery tasks / queues / schedulers。
   - frontend routes / components / hooks / generated client。
   - docker / env / CI。
   - tests / fixtures / docs。
   - DB models / migrations。

3. **运行时可达性判断**
   - active：仍在运行时路径上。
   - dead：未发现运行时可达路径。
   - docs-only：仅文档残留。
   - test-only：仅测试残留。
   - uncertain：证据不足。

4. **误删边界识别**
   - RAG / dataset / knowledge pipeline。
   - 文件上传、解析、签名、存储。
   - Plugin tool、MCP tool、model provider tool。
   - 多租户、RBAC、account、workspace、app model。
   - Docker / Redis / PostgreSQL / Celery 共享基础设施。

5. **生成删除决策矩阵**
   - `delete`
   - `stub`
   - `replace`
   - `preserve`
   - `investigate`

6. **输出删除计划**
   - 低风险先删，model/migration/docker/env 最后处理。
   - 高风险对象必须单独确认。

### 调用 agents

- `deletion-impact-scanner`
- `api-surface-diff`
- `stub-debt-auditor`
- `backend-boundary-reviewer`
- `frontend-contract-reviewer`
- `docs-action-curator`
- 必要时 `agent-runtime-security-reviewer`

### 输出

```markdown
# Deletion Impact Report

## Target

## Summary

## Risk Level

## Active References

## Decision Matrix

## Preserve / Do Not Delete

## Safe Delete Candidates

## Replacement / Stub Candidates

## Uncertain Items

## Suggested Deletion Order

## Recommended Validation

## Manual Confirmations Required
```

### 成本/耗时注意事项

- 单个 symbol/API：2-5 分钟。
- 单个目录：5-15 分钟。
- 旧 workflow 子系统：15-40 分钟，需要分批。
- 涉及前后端和 Docker：20-60 分钟。

### 失败处理

- target 模糊：先要求用户选择具体目标。
- 引用太多：按入口类型分组，先识别 active blockers。
- 无法判断可达性：标记 `uncertain`，不建议直接删除。
- 高风险对象：整体风险提升，建议分 PR。

## `agent-sdk-migration`

### 适用场景

- 将旧 Dify chat/app/agent/workflow execution 迁移到 Claude Agent SDK。
- 设计 AgentForge runtime。
- 接入 streaming message、permission prompt、MCP/tools。
- 设计多租户 cwd/env/session 隔离。

### 输入

```ts
{
  entry: string,
  entryType?: "api" | "service" | "frontend-page" | "worker" | "module" | "unknown",
  targetRuntime?: "api-process" | "worker-process" | "separate-service" | "hybrid",
  streaming?: "sse" | "websocket" | "polling" | "unknown",
  tools?: string[],
  compatibilityMode?: boolean
}
```

### 阶段

1. **旧入口识别**
   - API route、service、task、worker、前端页面、streaming endpoint、conversation/message/trace 模型。

2. **保留 / 替换 / 删除分类**
   - preserve：tenant、RBAC、knowledge、plugin、MCP、PostgreSQL、Redis、Celery、Docker。
   - replace：旧 agent execution、旧 workflow runtime。
   - delete：旧 workflow editor、Socket.IO collaboration。
   - compat：短期兼容旧 API shape。

3. **Claude Agent SDK 目标设计**
   - session 模型。
   - cwd/workspace/worktree 隔离。
   - env/secret 注入边界。
   - permission/HITL 模型。
   - MCP/tools 接入。
   - SSE/WebSocket streaming。
   - runtime 部署形态。

4. **安全审查**
   - 调用 `agent-runtime-security-reviewer`。
   - 检查 tenant、cwd、env、permission、MCP、audit、streaming channel。

5. **API 和前端迁移设计**
   - 新 endpoint。
   - generated client 更新。
   - 前端 session/message/tool call/permission UI。
   - cancel/resume/error handling。

6. **分阶段实施计划**
   - Phase 0：只读调研。
   - Phase 1：最小 SDK adapter。
   - Phase 2：Streaming。
   - Phase 3：Permission / HITL。
   - Phase 4：MCP / Tools。
   - Phase 5：替换旧入口并删除旧代码。

### 调用 agents

- `agent-sdk-integration-planner`
- `agent-runtime-security-reviewer`
- `api-surface-diff`
- `backend-boundary-reviewer`
- `frontend-contract-reviewer`
- `deletion-impact-scanner`
- `architecture-drift-auditor`

### 输出

```markdown
# Agent SDK Migration Plan

## Entry

## Legacy Execution Map

## Preserve / Replace / Delete Matrix

## Target Runtime Architecture

## Session Design

## CWD Isolation Design

## Env and Secret Design

## Permission Model

## Message Streaming Design

## API Migration Plan

## Frontend Migration Plan

## Security Review

## Implementation Phases

## Validation Plan

## Open Questions

## Rollback Plan
```

### 成本/耗时注意事项

- 单个 API entry：10-20 分钟。
- chat execution：20-40 分钟。
- workflow engine 替换规划：40-90 分钟。
- 全 runtime 架构规划：1-2 小时，需要拆分多轮。

### 失败处理

- 旧入口不清晰：输出候选入口，要求用户选择。
- SDK 能力不确定：标记 open question，建议查当前 SDK 文档。
- 安全无法闭环：标记 blocked，不进入实现。
- 前后端兼容冲突：建议 compatibility layer 和 deprecation plan。
