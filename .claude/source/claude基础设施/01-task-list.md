# Claude 基础设施建设任务列表

## Phase 0：方法论协同决策

### 0.1 引入 Matt Pocock Skills / BMAD 参考层

- [ ] 阅读并记录 Matt Pocock Skills 对澄清、spec、tickets、TDD、diagnosis、code-review 的启发。
- [ ] 阅读并记录 BMAD 对 Analysis → Planning → Solutioning → Implementation-handoff 的启发。
- [ ] 明确本仓不直接复制外部完整技能库，先以协同设计方式接入。
- [ ] 明确外部方法论不得覆盖 Dify-specific rules、tenant boundary、deletion safety 和 AgentForge target。
- [ ] 新增 `methodology-coordination.md`。

验收标准：

- [ ] 小任务、中型任务、大型任务分别有推荐工作流。
- [ ] Matt 风格能力映射到本仓 skills/commands。
- [ ] BMAD 风格能力映射到 planning-only workflow 和 handoff manifest。
- [ ] Task1 已落地内容的调整项明确。

## Phase 1：整理现状与确定基础结构

### 1.1 盘点现有 Claude 基础设施

- [ ] 盘点 `.claude/` 当前目录结构。
- [ ] 盘点 `.claude/rules/`。
- [ ] 盘点 `.claude/settings.json`。
- [ ] 盘点 `.claude/skills/` 与 `.agents/skills/`。
- [ ] 盘点根 `CLAUDE.md` / `AGENTS.md`。
- [ ] 盘点子目录指令文件：
  - [ ] `api/AGENTS.md`
  - [ ] `web/AGENTS.md`
  - [ ] `e2e/AGENTS.md`
  - [ ] `cli/AGENTS.md`
  - [ ] `packages/dify-ui/AGENTS.md`

产物：`00-current-state.md`。

验收标准：

- [ ] 明确现有能力。
- [ ] 明确缺失能力。
- [ ] 明确哪些文件可复用。
- [ ] 明确哪些 rules 路径不适配当前仓库结构。

### 1.2 建立目标目录结构

- [ ] 创建 `.claude/agents/`。
- [ ] 创建 `.claude/commands/`。
- [ ] 创建 `.claude/commands/dify/`。
- [ ] 创建 `.claude/workflows/`。
- [ ] 创建 `.claude/hooks/`。
- [ ] 创建 `.claude/source/claude基础设施/`。
- [ ] 创建 `.claude/README.md`。

验收标准：

- [ ] 目录职责清楚。
- [ ] 后续新增 rules / skills / agents / commands 有固定位置。

## Phase 2：建设 Rules 规则层

### 2.1 修正现有 rules 路径

- [ ] 检查 `.claude/rules/ddd.md`。
- [ ] 检查 `.claude/rules/ddia.md`。
- [ ] 检查 `.claude/rules/deep-modules.md`。
- [ ] 检查 `.claude/rules/poeaa.md`。
- [ ] 检查 `.claude/rules/release-it.md`。
- [ ] 将不适配路径替换为当前仓库路径：
  - [ ] `server/**` → `api/**`
  - [ ] `client/src/**` → `web/**`
  - [ ] 按需补充 `cli/**`、`e2e/**`、`packages/**`、`docker/**`

验收标准：

- [ ] rules 能在当前 Dify 仓库路径下正确触发。
- [ ] 不再保留明显来自其他项目模板的路径。

### 2.2 新增 Dify / AgentForge 专用 rules

- [ ] `.claude/rules/api-python.md`
- [ ] `.claude/rules/api-tenant-boundary.md`
- [ ] `.claude/rules/web-frontend.md`
- [ ] `.claude/rules/e2e-playwright.md`
- [ ] `.claude/rules/docker-release.md`
- [ ] `.claude/rules/docs-action.md`
- [ ] `.claude/rules/agentforge-target.md`
- [ ] `.claude/rules/deletion-safety.md`

验收标准：

- [ ] 后端、前端、E2E、Docker、Docs、删除、AgentForge 目标都有明确规则。
- [ ] 每个 rule 都有准确 `paths`。
- [ ] 每个 rule 控制在较短长度，避免上下文污染。

## Phase 3：建设 Settings 与 Hooks 安全层

### 3.1 强化 `.claude/settings.json`

- [ ] 保留当前 `block-no-verify` hook。
- [ ] 增加权限策略。
- [ ] 对高危命令设为 ask 或 deny。
- [ ] 对常用只读命令适度 allow。
- [ ] 明确 `.claude/settings.local.json` 用于个人配置和密钥。

高危操作清单：

- [ ] `rm -rf`
- [ ] `git reset --hard`
- [ ] `git clean`
- [ ] `git push`
- [ ] `docker compose down -v`
- [ ] 修改 `.env*`
- [ ] destructive migration
- [ ] 删除 `api/models/**`
- [ ] 删除 `docker/**`
- [ ] 批量删除文件

### 3.2 建设 Hooks

- [ ] `.claude/hooks/guard-bash.mjs`
- [ ] `.claude/hooks/audit-tool-use.mjs`
- [ ] `.claude/hooks/file-change-guard.mjs`

验收标准：

- [ ] 高危 Bash 能被拦截或提示确认。
- [ ] 敏感文件修改有提示。
- [ ] hook 失败不会破坏正常开发流程。
- [ ] hook 输出清晰，不制造噪音。

## Phase 4：建设 Skills 能力包

### 4.1 保留并整理已有 skills

- [ ] `backend-code-review`
- [ ] `frontend-code-review`
- [ ] `frontend-testing`
- [ ] `how-to-write-component`
- [ ] `e2e-cucumber-playwright`
- [ ] 检查 `.claude/skills/` symlink 是否稳定。
- [ ] 在文档中说明真实源目录是 `.agents/skills/`。
- [ ] 给 `api/AGENTS.md` 补充 `backend-code-review` 使用说明。

### 4.2 新增项目基础 skills

- [ ] `.claude/skills/dify-backend-commands/`
- [ ] `.claude/skills/dify-frontend-commands/`
- [ ] `.claude/skills/dify-test-strategy/`
- [ ] `.claude/skills/docs-action-summarizer/`
- [ ] `.claude/skills/dify-grill-with-docs/`，参考 Matt Pocock 的 grilling / shared language 思路，用于实现前澄清需求和领域语言。
- [ ] `.claude/skills/dify-tdd/`，参考 Matt Pocock 的 red-green-refactor 思路，用于可测试 seam 的小步实现。
- [ ] `.claude/skills/dify-diagnosing-bugs/`，参考 reproduce → minimise → hypothesise → instrument → fix → regression-test 诊断循环。

### 4.3 新增迁移与安全 skills

- [ ] `.claude/skills/tenant-boundary-review/`
- [ ] `.claude/skills/agent-sdk-integration/`
- [ ] `.claude/skills/agent-runtime-security/`
- [ ] `.claude/skills/migration-decision-log/`

验收标准：

- [ ] Claude 能稳定选择正确命令。
- [ ] Agent SDK 接入任务有标准方法论。
- [ ] 多租户安全不靠临场发挥。
- [ ] 大改造决策可追溯。

## Phase 5：建设 Agents 专职代理

### 5.1 建设核心 agents

- [ ] `.claude/agents/deletion-impact-scanner.md`
- [ ] `.claude/agents/stub-debt-auditor.md`
- [ ] `.claude/agents/api-surface-diff.md`
- [ ] `.claude/agents/agent-sdk-integration-planner.md`
- [ ] `.claude/agents/agent-runtime-security-reviewer.md`

验收标准：

- [ ] 每个 agent 有清晰职责。
- [ ] 每个 agent 默认只读，除非明确需要改文件。
- [ ] 每个 agent 有输出格式。
- [ ] 每个 agent 有不该做的事情。

### 5.2 建设辅助 agents

- [ ] `.claude/agents/architecture-drift-auditor.md`
- [ ] `.claude/agents/docs-action-curator.md`
- [ ] `.claude/agents/backend-boundary-reviewer.md`
- [ ] `.claude/agents/frontend-contract-reviewer.md`
- [ ] `.claude/agents/e2e-reviewer.md`

验收标准：

- [ ] review 能按路径自动分派。
- [ ] 大 PR 不再只靠一个通用 Claude 检查。

## Phase 6：建设 Commands 用户入口

在 `.claude/commands/dify/` 下新增：

- [ ] `review-changes.md`
- [ ] `scan-deletion.md`
- [ ] `audit-stubs.md`
- [ ] `api-surface-diff.md`
- [ ] `agent-sdk-plan.md`
- [ ] `runtime-security-review.md`
- [ ] `docs-action-scan.md`
- [ ] `verify-startup.md`
- [ ] `workflow-removal-audit.md`
- [ ] `to-spec.md`，参考 Matt Pocock `to-spec`，把对话/计划整理为 spec 或 decision log。
- [ ] `to-tickets.md`，参考 Matt Pocock `to-tickets`，把计划拆成带依赖边的小任务。
- [ ] `diagnose-bug.md`，参考 Matt Pocock diagnosis loop。
- [ ] `bmad-plan.md`，参考 BMAD planning-only 生命周期，为大型任务输出 handoff manifest。

验收标准：

- [ ] 用户可以通过命令触发标准流程。
- [ ] command 不承载复杂逻辑，只做路由和编排。
- [ ] 每个 command 有输入、流程、输出格式。

## Phase 7：建设 Dynamic Workflows

- [ ] `.claude/workflows/review-changes.js`
- [ ] `.claude/workflows/deletion-impact.js`
- [ ] `.claude/workflows/agent-sdk-migration.js`
- [ ] `.claude/workflows/bmad-planning.js`，参考 BMAD Analysis → Planning → Solutioning → Implementation-handoff，只做 planning 和交接，不直接写业务代码。
- [ ] `.claude/source/claude基础设施/handoff-manifest-template.md`，定义 story、disjoint files、dependency waves、validation gate。

验收标准：

- [ ] 大 PR 可以多 agent review。
- [ ] 删除任务不再直接动手。
- [ ] Claude Agent SDK 接入不靠临场设计。
- [ ] findings 经过验证，减少误报。

## Phase 8：建设 MCP / LSP 能力

### MCP

- [ ] 新增 `.mcp.json`。
- [ ] 接入 Playwright MCP。
- [ ] 接入 Context7 MCP。
- [ ] 可选接入 Chrome DevTools MCP。
- [ ] 可选接入内部 CI / issue / log MCP。

### LSP

- [ ] 启用 TypeScript LSP。
- [ ] 启用 Pyright LSP。
- [ ] 验证 `web/**` 引用跳转。
- [ ] 验证 `api/**` 引用跳转。
- [ ] 写入使用说明。

## Phase 9：建设最终使用文档

- [ ] `README.md`
- [ ] `00-current-state.md`
- [ ] `usage-guide.md`
- [ ] `commands-reference.md`
- [ ] `agents-reference.md`
- [ ] `skills-reference.md`
- [ ] `workflows-reference.md`
- [ ] `security-and-permissions.md`
- [ ] `maintenance-guide.md`
- [ ] `acceptance-checklist.md`

## Phase 10：验收与试运行

### 单项验收

- [ ] 验收 rules 是否触发正确。
- [ ] 验收 skills 是否可调用。
- [ ] 验收 agents 是否职责明确。
- [ ] 验收 commands 是否能跑通。
- [ ] 验收 workflows 是否能完成输出。
- [ ] 验收 hooks 是否不会误伤正常开发。
- [ ] 验收 MCP 是否可用。
- [ ] 验收 LSP 是否可用。

### 场景验收

- [ ] 删除残留：运行 `/dify:scan-deletion <target>`。
- [ ] stub 治理：运行 `/dify:audit-stubs`。
- [ ] 接口对齐：运行 `/dify:api-surface-diff`。
- [ ] Agent SDK 接入规划：运行 `/dify:agent-sdk-plan <entry>`。
- [ ] 安全审查：运行 `/dify:runtime-security-review`。
- [ ] 提交前 review：运行 `/dify:review-changes`。
