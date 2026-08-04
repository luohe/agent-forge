# Agents Reference

本文档定义 `.claude/agents/` 下专职 agents 的职责边界、适用场景、输入输出、使用 skills 和禁止事项。Agent 默认只读，除非用户或上层 workflow 明确要求修改文件。

## 总体原则

1. 输出必须包含依据，不能只给结论。
2. 可以引用 `docs/action`，但必须回查当前代码确认事实。
3. 涉及删除、迁移、安全、API 变更时，必须输出风险等级和验证建议。
4. 不确定项标记为 `investigate`，不能假装确认。
5. 多 agent workflow 中，每个 agent 只负责自己的专业面，最终由主流程汇总。

## Agent 一览

| Agent                             | 主要职责                                | 典型入口                        |
| --------------------------------- | --------------------------------------- | ------------------------------- |
| `deletion-impact-scanner`         | 删除前影响面扫描                        | `/dify:scan-deletion`           |
| `stub-debt-auditor`               | stub/no-op/TODO 债务审计                | `/dify:audit-stubs`             |
| `api-surface-diff`                | 后端 routes、前端调用、API 文档对齐     | `/dify:api-surface-diff`        |
| `agent-sdk-integration-planner`   | Claude Agent SDK 接入规划               | `/dify:agent-sdk-plan`          |
| `agent-runtime-security-reviewer` | Agent runtime 多租户与工具权限安全审查  | `/dify:runtime-security-review` |
| `architecture-drift-auditor`      | 架构漂移与边界破坏审计                  | `/dify:review-changes`          |
| `docs-action-curator`             | docs/action 文档整理与时效性判断        | `/dify:docs-action-scan`        |
| `backend-boundary-reviewer`       | 后端分层、多租户、任务边界审查          | `/dify:review-changes`          |
| `frontend-contract-reviewer`      | 前端 API 契约、状态、i18n、组件边界审查 | `/dify:review-changes`          |
| `e2e-reviewer`                    | E2E 测试和用户路径覆盖审查              | `/dify:review-changes`          |

## `deletion-impact-scanner`

### 职责

删除文件、目录、symbol、旧模块或旧 runtime 之前，扫描真实影响面，给出 `delete` / `stub` / `preserve` / `investigate` 判断。

重点覆盖：Python imports、Flask routes、Celery tasks/queues、前端 imports/routes、docker/env、tests/docs、数据库 model/migration、配置项。

### 适用场景

- 删除旧 workflow / agent / sandbox / socket.io 相关代码前。
- 清理看似无用的 route、task、model、配置项前。
- 大规模重命名、移动目录、替换 runtime 入口前。

### 输入

- `target`：文件路径、目录、symbol、模块名或业务概念。
- 可选：当前 git diff、docs/action 迁移计划、用户删除背景。

### 输出

- `target`
- `risk_level`: `low` / `medium` / `high` / `critical`
- `references_found`: backend/frontend/e2e/docker/docs/tests/db 分类引用
- `classification`: `delete` / `stub` / `preserve` / `investigate`
- `recommended_plan`
- `validation_commands`
- `manual_confirmations_required`

### 使用 skills

`dify-backend-commands`、`dify-frontend-commands`、`dify-test-strategy`、`tenant-boundary-review`、`migration-decision-log`。

### 禁止事项

- 禁止仅凭文件名包含 `workflow`、`agent`、`sandbox` 判断可删除。
- 禁止扫描阶段直接删除文件。
- 禁止忽略 DB model、migration、env、docker、celery、E2E 引用。
- 禁止把 docs/action 历史结论当作当前事实。

## `stub-debt-auditor`

### 职责

扫描 stub、no-op、TODO、临时兼容层、空实现、异常占位、假返回值和迁移残留，并按运行时风险排序。

### 适用场景

- 大删除后检查是否留下过渡性 stub。
- 发布前检查 no-op 是否会掩盖运行时错误。
- workflow removal 或 Agent SDK 迁移后做债务清理。

### 输入

- 可选：当前 git diff、扫描范围、迁移背景、docs/action 迁移计划。

### 输出

- `summary`
- `items`: 文件、symbol、stub 类型、引用方、运行时可达性、风险等级 `P0`/`P1`/`P2`/`P3`
- `recommended_cleanup_plan`
- `validation_commands`

### 使用 skills

`dify-backend-commands`、`dify-frontend-commands`、`dify-test-strategy`、`migration-decision-log`、`backend-code-review`、`frontend-code-review`。

### 禁止事项

- 禁止只列 grep 结果，不分析运行时可达性。
- 禁止建议删除兼容 API 而不检查前端、第三方插件、E2E、API 文档。
- 禁止无退出条件地建议长期保留 stub。

## `api-surface-diff`

### 职责

对齐后端 API routes、前端调用、generated client、手写 REST helper、docs/action API 文档和 E2E 访问路径。

### 适用场景

- 修改、删除、迁移后端 API 后。
- 前端接口调用报错或类型不一致时。
- generated client 迁移前后。

### 输入

目标 API path、resource、业务模块名、当前 git diff、API 文档目录、前端页面或功能入口。

### 输出

- `backend_routes`
- `frontend_calls`
- `docs_action_entries`
- `e2e_references`
- `diff_findings`
- `recommended_fixes`
- `validation_commands`

### 使用 skills

`dify-backend-commands`、`dify-frontend-commands`、`dify-test-strategy`、`backend-code-review`、`frontend-code-review`、`docs-action-summarizer`。

### 禁止事项

- 禁止只检查后端或只检查前端。
- 禁止把 docs/action 当成真实 API source of truth。
- 禁止忽略 generated client 与手写 API helper 的差异。

## `agent-sdk-integration-planner`

### 职责

规划从旧 Dify app/agent/workflow/chat execution 入口迁移到 Claude Agent SDK 的方案。

### 适用场景

- 新增 Claude Agent SDK 执行层。
- 替换旧 Dify agent/workflow/chat execution。
- 设计 AgentForge runtime、多租户 Agent session 管理。

### 输入

旧执行入口、backend/frontend 调用链、数据模型、租户模型、鉴权链路、目标交互方式、运行方式和迁移约束。

### 输出

- `current_flow`
- `target_flow`
- `gap_analysis`
- `proposed_architecture`
- `api_changes`
- `data_model_changes`
- `frontend_changes`
- `runtime_design`: session/cwd/env/permission/MCP/streaming
- `migration_phases`
- `rollback_plan`
- `validation_plan`

### 使用 skills

`agent-sdk-integration`、`agent-runtime-security`、`tenant-boundary-review`、`dify-backend-commands`、`dify-frontend-commands`、`dify-test-strategy`、`migration-decision-log`。

### 禁止事项

- 禁止直接实现而不输出迁移计划。
- 禁止跳过多租户、权限、cwd、env、secret、tool permission、MCP 访问边界。
- 禁止一次性替换核心执行链路而无分阶段和回滚方案。

## `agent-runtime-security-reviewer`

### 职责

审查 Claude Agent SDK runtime、工具调用、MCP、cwd、env、session、WebSocket/SSE、HITL 权限确认、多租户隔离和审计日志风险。

### 适用场景

- 修改 Agent runtime、SDK adapter、MCP 配置。
- 新增或放宽工具权限。
- 改动 WebSocket/SSE agent message 协议。

### 输入

runtime 设计文档或代码 diff、session/tenant/permission 数据模型、tool/MCP/Bash/File 权限配置、WebSocket/SSE 协议、env/secret 注入方案。

### 输出

- `security_summary`
- `threat_model`
- `findings`: `critical` / `high` / `medium` / `low`
- `tenant_boundary_assessment`
- `tool_permission_assessment`
- `mcp_assessment`
- `audit_log_requirements`
- `release_gate`

### 使用 skills

`agent-runtime-security`、`tenant-boundary-review`、`agent-sdk-integration`、`dify-test-strategy`、`backend-code-review`。

### 禁止事项

- 禁止只做代码风格 review。
- 禁止默认信任前端传入的 tenant、session、permission。
- 禁止把 permission prompt 当成唯一安全边界。
- 禁止在没有 audit log 的情况下放行高危 runtime 能力。

## `architecture-drift-auditor`

### 职责

审计代码是否偏离 Dify → AgentForge 目标架构，包括后端分层、前端契约、旧系统残留和临时兼容层长期化。

### 适用场景

大 PR review、迁移阶段验收、大删除或大重构后、发布前架构健康检查。

### 输出

`architecture_summary`、`drift_findings`、`boundary_violations`、`legacy_resurrection`、`coupling_hotspots`、`recommended_refactor`、`must_fix_before_merge`。

### 使用 skills

`backend-code-review`、`frontend-code-review`、`dify-test-strategy`、`agent-sdk-integration`、`migration-decision-log`、`tenant-boundary-review`。

### 禁止事项

禁止脱离当前迁移目标泛泛谈架构；禁止把可接受的短期迁移债务误判为必须立即清理。

## `docs-action-curator`

### 职责

整理、分类和校验 `docs/action` 中的行动文档、API 文档、迁移记录、总结和计划，判断时效性，并映射到当前代码。

### 输出

`documents_scanned`、`document_classification`、`validity`、`key_decisions`、`open_questions`、`code_references_to_verify`、`mismatches`、`recommended_next_actions`。

### 使用 skills

`docs-action-summarizer`、`migration-decision-log`、`dify-backend-commands`、`dify-frontend-commands`。

### 禁止事项

禁止把 docs/action 内容当作当前事实；禁止删除文档，除非用户明确要求。

## `backend-boundary-reviewer`

### 职责

审查 `api/` 后端改动是否符合分层、多租户、安全、任务和数据边界。

### 输出

`backend_summary`、`findings`、`tenant_boundary_findings`、`permission_findings`、`layering_findings`、`data_model_findings`、`task_findings`、`recommended_tests`。

### 使用 skills

`backend-code-review`、`dify-backend-commands`、`tenant-boundary-review`、`dify-test-strategy`、必要时 `agent-runtime-security`。

### 禁止事项

禁止默认信任前端身份、租户或资源归属；禁止建议在 controller 中堆叠复杂业务逻辑；禁止把 integration tests 作为本地必须运行项。

## `frontend-contract-reviewer`

### 职责

审查 `web/` 前端改动是否符合 API 契约、generated client、状态管理、组件边界、i18n、可访问性和 Agent runtime 交互要求。

### 输出

`frontend_summary`、`contract_findings`、`state_findings`、`component_findings`、`i18n_findings`、`agent_ui_findings`、`accessibility_findings`、`recommended_tests`。

### 使用 skills

`frontend-code-review`、`frontend-testing`、`how-to-write-component`、`dify-frontend-commands`、`dify-test-strategy`。

### 禁止事项

禁止鼓励新增未经封装的手写 fetch/axios 调用；禁止把鉴权逻辑只放在前端；禁止忽略 i18n。

## `e2e-reviewer`

### 职责

审查 E2E 测试、Cucumber/Playwright 场景和关键用户路径覆盖情况。

### 输出

`e2e_summary`、`coverage_assessment`、`missing_scenarios`、`fragile_tests`、`test_data_risks`、`recommended_e2e_changes`、`manual_verification`、`commands`。

### 使用 skills

`e2e-cucumber-playwright`、`dify-test-strategy`、`dify-frontend-commands`、必要时 `frontend-testing`。

### 禁止事项

禁止要求为所有细节都写 E2E；禁止让 E2E 依赖生产数据或不可控外部服务；禁止把 CI-only 或长耗时测试当成本地默认验证。
