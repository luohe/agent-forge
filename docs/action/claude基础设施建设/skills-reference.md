# Skills Reference

本文档定义 `.claude/skills/` 下 skills 的用途、触发场景、内容边界，以及它们与 agents、commands、workflows 的关系。

Skills 是可复用的方法论和操作手册，回答“怎么做某类事”。Agent 负责“谁来做”，command 负责“从哪里开始”，workflow 负责“如何编排多个 agent/skill”。

## 总体原则

1. Skill 应提供稳定的方法论、检查清单和命令选择规则。
2. Skill 不应绑定单次任务的具体结论。
3. Command 可以触发 agent，agent 可以使用 skill。
4. Workflow 可以组合多个 agents，并要求它们使用不同 skills。
5. Skills 中涉及 docs/action 的内容必须提醒回查当前代码。
6. 后端命令通过 `uv run --project api <command>`。
7. 后端 integration tests 通常是 CI-only，不作为本地默认要求。
8. 长服务启动和破坏性命令不得默认执行。

## Skills 一览

| Skill                     | 类型 | 用途                                                              |
| ------------------------- | ---- | ----------------------------------------------------------------- |
| `backend-code-review`     | 已有 | 后端代码 review 方法论                                            |
| `frontend-code-review`    | 已有 | 前端代码 review 方法论                                            |
| `frontend-testing`        | 已有 | 前端测试策略和写法                                                |
| `how-to-write-component`  | 已有 | 前端组件开发规范                                                  |
| `e2e-cucumber-playwright` | 已有 | E2E Cucumber/Playwright 方法论                                    |
| `dify-backend-commands`   | 新增 | Dify 后端命令选择手册                                             |
| `dify-frontend-commands`  | 新增 | Dify 前端命令选择手册                                             |
| `dify-test-strategy`      | 新增 | 跨 backend/frontend/e2e 的测试分层策略                            |
| `docs-action-summarizer`  | 新增 | docs/action 文档摘要、分类、时效性判断                            |
| `dify-grill-with-docs`    | 新增 | 参考 Matt Pocock grilling/shared language，在实现前澄清需求和术语 |
| `dify-tdd`                | 新增 | 参考 Matt Pocock TDD，按 red-green-refactor 小步实现              |
| `dify-diagnosing-bugs`    | 新增 | 参考 Matt Pocock diagnosis loop，复现并最小化 bug                 |
| `tenant-boundary-review`  | 新增 | 多租户边界审查方法论                                              |
| `agent-sdk-integration`   | 新增 | Claude Agent SDK 接入方法论                                       |
| `agent-runtime-security`  | 新增 | Agent runtime 安全审查方法论                                      |
| `migration-decision-log`  | 新增 | 迁移决策记录方法论                                                |

## 已有 skills

### `backend-code-review`

用途：指导 `api/` 后端代码审查，覆盖 Python 代码质量、分层边界、错误处理、数据库访问、任务执行、权限检查和可维护性。

触发场景：修改 `api/` 后端代码后；`/dify:review-changes` 分派到 backend review 时；修改 route、service、model、migration、task、plugin、knowledge、MCP 相关代码时。

内容边界：包含后端分层、数据访问、事务边界、权限、租户和测试建议；不包含前端契约、E2E 细节、Agent SDK runtime 专项安全模型。

关系：被 `backend-boundary-reviewer`、`architecture-drift-auditor` 使用，与 `dify-backend-commands`、`tenant-boundary-review` 配合。

### `frontend-code-review`

用途：指导 `web/` 前端代码审查，覆盖 React/TypeScript、组件边界、API 调用、状态管理、错误处理、i18n、可访问性。

触发场景：修改前端代码后；`frontend-contract-reviewer` 审查前端 diff 时；Agent SDK streaming、tool call、permission prompt UI 接入时。

内容边界：包含前端 review、组件职责、API 调用方式、状态、缓存、i18n、测试建议；不包含后端实现判断和生产 runtime 安全审查。

关系：被 `frontend-contract-reviewer`、`architecture-drift-auditor` 使用，与 `frontend-testing`、`dify-frontend-commands`、`api-surface-diff` 配合。

### `frontend-testing`

用途：指导前端测试策略和测试写法，覆盖单元测试、组件测试、hooks 测试、交互测试、mock 策略。

触发场景：前端改动需要新增或调整测试；复杂组件、hooks、状态管理或 API 调用改动；Agent SDK 前端交互接入后验证 streaming、权限确认、错误态。

内容边界：包含前端测试分层、mock、组件和 hooks 测试；不包含后端测试策略、E2E 详细规范。

关系：被 `frontend-contract-reviewer` 使用，与 `dify-test-strategy`、`dify-frontend-commands` 配合。

### `how-to-write-component`

用途：指导前端组件开发，帮助新增或重构组件时遵守组件设计、props 边界、状态边界、复用、样式、i18n 和可测试性要求。

触发场景：新增 React 组件、拆分大型组件、重构页面局部 UI、接入 Agent SDK 消息组件/工具调用组件/权限确认组件。

内容边界：包含组件职责、props、状态、样式、Dify UI primitives、i18n、可访问性；不包含后端接口设计和 E2E 场景设计。

关系：被 `frontend-contract-reviewer` 使用，与 `frontend-testing`、`agent-sdk-integration` 配合。

### `e2e-cucumber-playwright`

用途：指导 E2E 测试设计和维护，覆盖 Cucumber feature、step definitions、Playwright 操作、selector 稳定性、测试数据和用户路径。

触发场景：修改 `e2e/`；新增关键用户路径 E2E；大删除或迁移后调整 E2E；Agent SDK session、streaming、permission prompt 需要端到端验证。

内容边界：包含 Cucumber 场景表达、Playwright 操作、测试数据隔离、用户路径覆盖；不包含后端单元测试和前端组件测试细节。

关系：被 `e2e-reviewer` 使用，与 `dify-test-strategy`、`dify-frontend-commands` 配合。

## 新增基础 skills

### `dify-backend-commands`

用途：规范 Dify 后端命令选择和执行方式，避免 Claude 使用错误环境。

核心约定：

- 后端命令必须通过 `uv run --project api <command>`。
- 优先运行 targeted tests。
- 后端 integration tests 是 CI-only，不默认本地运行。
- 不默认启动长服务。
- 不默认执行 destructive migration 或修改 `.env*`。

触发场景：后端修改后选择验证命令；`backend-boundary-reviewer` 输出推荐验证命令；`/dify:verify-startup` 生成后端验证建议。

### `dify-frontend-commands`

用途：规范 Dify 前端命令选择和执行方式，覆盖 `web/`、`packages/dify-ui/` 的 typecheck、lint、test、build 或 E2E 命令。

触发场景：修改前端后需要验证；前端 review 输出测试建议；Agent SDK 前端 UI 接入后验证类型和交互。

内容边界：包含前端命令选择、targeted test、前端和 E2E 验证边界、常见失败排查；不包含后端命令。

### `dify-test-strategy`

用途：提供跨 backend、frontend、E2E、API、migration、runtime 的测试分层策略。

测试分层：后端单元测试、后端 targeted tests、前端 typecheck、前端单元/组件/hooks 测试、API surface diff、E2E smoke/regression、手动验证清单、CI-only 项说明。

触发场景：修改完成后不知道该跑什么验证；`/dify:verify-startup`；删除、stub 清理、API 迁移、Agent SDK 接入后。

### `docs-action-summarizer`

用途：整理 `docs/action` 中的行动文档、API 文档、迁移总结、计划和决策记录，提取线索并判断时效性。

触发场景：整理 docs/action；使用 docs/action 作为开发依据前；`/dify:docs-action-scan <path>`；API 文档、迁移总结、旧计划可能过时时。

内容边界：包含文档分类、关键结论、时效性判断、与当前代码的回查建议；不直接认定文档为事实，不自动删除历史文档。

## 新增迁移与安全 skills

### `dify-grill-with-docs`

用途：参考 Matt Pocock 的 grilling / shared language 思路，在实现前澄清需求、边界、术语、验收标准，并把长期有效的信息沉淀到合适文档。

触发场景：需求不清、任务较大、用户描述带有业务目标但缺少边界、要写 spec/tickets 前。

内容边界：只做澄清和文档化，不直接实现；不把未经确认的猜测写入长期规则。

### `dify-tdd`

用途：参考 Matt Pocock 的 red-green-refactor 思路，在可测试 seam 上先写失败测试，再实现，再重构。

触发场景：bugfix、新业务函数、前端组件行为、API 契约、可隔离 service 逻辑。

内容边界：不强制所有任务 TDD；对难以本地运行或 CI-only 的测试，应输出手动验证或更低层测试替代方案。

### `dify-diagnosing-bugs`

用途：参考 Matt Pocock 的 diagnosis loop：reproduce → minimise → hypothesise → instrument → fix → regression-test。

触发场景：原因不明的 bug、性能回退、间歇失败、前后端契约不一致。

内容边界：先复现和最小化，不直接猜修；instrumentation 需要可回滚，不留下噪音日志。

### `tenant-boundary-review`

用途：提供多租户边界审查方法论，确保 tenant、workspace、account、app、session、file、knowledge、plugin、MCP、credential 等资源不会越权访问。

触发场景：修改鉴权、RBAC、tenant_id、workspace、account 相关代码；新增 Agent SDK session 或 runtime；Celery task、WebSocket/SSE、MCP 工具访问资源时。

内容边界：包含 tenant_id 传播链、resource ownership、后端鉴权位置、异步任务重新鉴权、WebSocket/SSE session ownership、MCP/tool 资源访问边界。

### `agent-sdk-integration`

用途：指导 Claude Agent SDK 接入 Dify/AgentForge，覆盖 session、runtime adapter、cwd、env、permission、MCP、message streaming、frontend UI、审计和迁移策略。

触发场景：新增 Claude Agent SDK runtime；迁移旧 Dify app/agent/workflow/chat execution；`/dify:agent-sdk-plan <entry>`。

内容边界：包含旧入口梳理、SDK session 生命周期、cwd/workspace/worktree 隔离、env/secret 注入、permission prompt/HITL、MCP/tools、message streaming、分阶段迁移和回滚。

### `agent-runtime-security`

用途：提供 Agent runtime 安全审查方法论，覆盖 Claude Agent SDK、tools、MCP、Bash/File 权限、cwd、env、secret、session ownership、WebSocket/SSE、HITL 和 audit log。

触发场景：新增或修改 Agent runtime；放宽工具权限；接入 MCP；修改 cwd/env/secret；修改 WebSocket/SSE；`/dify:runtime-security-review`。

内容边界：包含 threat model、tenant/session ownership、tool permission、MCP 权限、cwd 和文件系统边界、env/secret 泄漏、HITL 可绕过性、audit log、release gate。

### `migration-decision-log`

用途：记录 Dify → AgentForge 改造过程中的关键迁移决策、背景、备选方案、取舍、风险、退出条件和后续验证。

触发场景：删除旧 workflow/agent/sandbox/socket.io；选择 Claude Agent SDK runtime 架构；接口兼容策略、stub 保留策略、数据模型迁移策略确定时。

内容边界：包含决策标题、背景、方案、选择理由、影响范围、风险、退出条件、验证计划、后续 TODO、相关路径和文档链接；不替代 git commit message 或正式 API 文档。

## 推荐组合方式

### 提交前 review

入口：`/dify:review-changes`

常用 agents：`backend-boundary-reviewer`、`frontend-contract-reviewer`、`e2e-reviewer`、`architecture-drift-auditor`。

常用 skills：`backend-code-review`、`frontend-code-review`、`frontend-testing`、`e2e-cucumber-playwright`、`dify-test-strategy`。

### 删除模块

入口：`/dify:scan-deletion <target>`

常用 agents：`deletion-impact-scanner`、`stub-debt-auditor`、`api-surface-diff`、`architecture-drift-auditor`。

常用 skills：`dify-backend-commands`、`dify-frontend-commands`、`dify-test-strategy`、`migration-decision-log`、`tenant-boundary-review`。

### Claude Agent SDK 接入

入口：`/dify:agent-sdk-plan <entry>`、`/dify:runtime-security-review`

常用 agents：`agent-sdk-integration-planner`、`agent-runtime-security-reviewer`、`backend-boundary-reviewer`、`frontend-contract-reviewer`、`e2e-reviewer`。

常用 skills：`agent-sdk-integration`、`agent-runtime-security`、`tenant-boundary-review`、`migration-decision-log`、`dify-test-strategy`。

## 维护要求

1. 新增 skill 时，必须明确用途、触发场景、内容边界、与 agents/commands 的关系。
2. 修改 command 时，应检查是否需要更新相关 skill 的触发说明。
3. 修改 agent 职责时，应检查其依赖 skill 是否仍匹配。
4. skill 中不要写一次性任务结论。
5. skill 中的命令必须定期回查项目实际脚本。
6. 与 Agent SDK、安全、多租户相关的 skill 必须保持保守。
