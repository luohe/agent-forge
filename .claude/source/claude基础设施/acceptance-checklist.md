# Acceptance Checklist

本文档用于验收 Claude 基础设施建设是否完成，并记录试运行结果、已知问题和后续优化。

## 1. 单项验收

### 1.1 目录结构

- [ ] `.claude/rules/` 存在并包含 Dify 专用 rules。
- [ ] `.claude/skills/` 存在并保留已有 skills symlink。
- [ ] `.claude/agents/` 存在并包含核心 agents。
- [ ] `.claude/commands/dify/` 存在并包含常用 commands。
- [ ] `.claude/workflows/` 存在并包含核心 workflows。
- [ ] `.claude/hooks/` 存在并包含安全 hooks。
- [ ] `.claude/source/claude基础设施/` 存在并包含建设文档。
- [ ] `.mcp.json` 按需存在且不包含密钥。

### 1.2 Rules

- [ ] 现有 rules 中的 `server/**`、`client/src/**` 等旧路径已修正。
- [ ] `api-python.md` 可覆盖 `api/**/*.py`。
- [ ] `api-tenant-boundary.md` 可覆盖租户敏感后端代码。
- [ ] `web-frontend.md` 可覆盖 `web/**/*.{ts,tsx}`。
- [ ] `e2e-playwright.md` 可覆盖 `e2e/**`。
- [ ] `docker-release.md` 可覆盖 docker/env/compose。
- [ ] `docs-action.md` 可覆盖 `docs/action/**`。
- [ ] `agentforge-target.md` 可约束 Dify → AgentForge 方向。
- [ ] `deletion-safety.md` 可阻止直接大删除。

### 1.3 Settings / Hooks

- [ ] `.claude/settings.json` 保留 `block-no-verify`。
- [ ] 高危 Bash 有 ask / deny 策略。
- [ ] `.claude/settings.local.json` 不提交。
- [ ] `guard-bash.mjs` 能拦截 `--no-verify`。
- [ ] `guard-bash.mjs` 能拦截明显 `rm -rf`。
- [ ] `audit-tool-use.mjs` 能记录高风险操作。
- [ ] `file-change-guard.mjs` 能提示敏感文件修改。
- [ ] hooks 不影响普通只读命令。

### 1.4 Skills

- [ ] `backend-code-review` 可用。
- [ ] `frontend-code-review` 可用。
- [ ] `frontend-testing` 可用。
- [ ] `how-to-write-component` 可用。
- [ ] `e2e-cucumber-playwright` 可用。
- [ ] `dify-backend-commands` 已创建。
- [ ] `dify-frontend-commands` 已创建。
- [ ] `dify-test-strategy` 已创建。
- [ ] `docs-action-summarizer` 已创建。
- [ ] `tenant-boundary-review` 已创建。
- [ ] `agent-sdk-integration` 已创建。
- [ ] `agent-runtime-security` 已创建。
- [ ] `migration-decision-log` 已创建。

### 1.5 Agents

- [ ] `deletion-impact-scanner` 已创建并默认只读。
- [ ] `stub-debt-auditor` 已创建并可按风险排序。
- [ ] `api-surface-diff` 已创建并覆盖后端/前端/docs。
- [ ] `agent-sdk-integration-planner` 已创建。
- [ ] `agent-runtime-security-reviewer` 已创建。
- [ ] `architecture-drift-auditor` 已创建。
- [ ] `docs-action-curator` 已创建。
- [ ] `backend-boundary-reviewer` 已创建。
- [ ] `frontend-contract-reviewer` 已创建。
- [ ] `e2e-reviewer` 已创建。

### 1.6 Commands

- [ ] `/dify:review-changes` 可用。
- [ ] `/dify:scan-deletion <target>` 可用。
- [ ] `/dify:audit-stubs` 可用。
- [ ] `/dify:api-surface-diff` 可用。
- [ ] `/dify:agent-sdk-plan <entry>` 可用。
- [ ] `/dify:runtime-security-review` 可用。
- [ ] `/dify:docs-action-scan <path>` 可用。
- [ ] `/dify:verify-startup` 可用。
- [ ] `/dify:workflow-removal-audit` 可用。

### 1.7 Workflows

- [ ] `review-changes.js` 能完成多 agent review。
- [ ] `deletion-impact.js` 能输出删除影响矩阵。
- [ ] `agent-sdk-migration.js` 能输出 SDK 迁移计划。
- [ ] 高风险 findings 有验证或明确标注。
- [ ] workflow 成本和耗时有说明。

### 1.8 MCP / LSP

- [ ] `.mcp.json` 已创建。
- [ ] Playwright MCP 按需可用。
- [ ] Context7 MCP 按需可用。
- [ ] MCP 配置不包含密钥。
- [ ] 高风险 MCP 默认 ask。
- [ ] 不访问生产环境、不读取 cookie/token。
- [ ] `mcp-setup.md` 已完成。
- [ ] `lsp-setup.md` 已完成。
- [ ] TypeScript LSP 可用于 `web/**` 引用跳转。
- [ ] Pyright LSP 可用于 `api/**` 引用跳转。
- [ ] LSP 不可用时输出 grep-only evidence 风险提示。

### 1.9 文档

- [ ] `README.md` 完成。
- [ ] `00-current-state.md` 完成。
- [ ] `01-task-list.md` 完成。
- [ ] `02-target-architecture.md` 完成。
- [ ] `usage-guide.md` 完成。
- [ ] `commands-reference.md` 完成。
- [ ] `agents-reference.md` 完成。
- [ ] `skills-reference.md` 完成。
- [ ] `workflows-reference.md` 完成。
- [ ] `security-and-permissions.md` 完成。
- [ ] `maintenance-guide.md` 完成。
- [ ] `acceptance-checklist.md` 完成。

## 2. 场景验收

### 场景 1：删除残留

- [ ] 运行 `/dify:scan-deletion <target>`。
- [ ] 输出 active/dead/docs-only/test-only/uncertain 分类。
- [ ] 输出 delete/stub/preserve/investigate 决策。
- [ ] 输出推荐验证命令。
- [ ] 没有直接执行删除。

记录：

```text
日期：
目标：
结果摘要：
发现问题：
后续动作：
```

### 场景 2：stub 治理

- [ ] 运行 `/dify:audit-stubs`。
- [ ] 输出 P0/P1/P2/P3 排序。
- [ ] 选一个 P0/P1 项修复或记录。
- [ ] 运行推荐验证。

记录：

```text
日期：
扫描范围：
最高风险项：
处理结果：
验证结果：
```

### 场景 3：接口对齐

- [ ] 运行 `/dify:api-surface-diff`。
- [ ] 找到至少一类接口差异或确认无差异。
- [ ] 输出后端 routes、前端调用、docs/action 对照。
- [ ] 给出修复建议。

记录：

```text
日期：
模块/API：
差异：
处理建议：
```

### 场景 4：Agent SDK 接入规划

- [ ] 运行 `/dify:agent-sdk-plan <entry>`。
- [ ] 输出 legacy execution map。
- [ ] 输出 session/cwd/env/permission/message streaming 设计。
- [ ] 输出分阶段实施计划。
- [ ] 调用或建议 `/dify:runtime-security-review`。

记录：

```text
日期：
入口：
目标 runtime：
open questions：
下一步：
```

### 场景 5：安全审查

- [ ] 运行 `/dify:runtime-security-review`。
- [ ] 输出 tenant/cwd/env/tool/MCP/streaming/audit 检查。
- [ ] 对 P0/P1 风险给出阻断条件。
- [ ] 给出修复建议和验证方式。

记录：

```text
日期：
审查范围：
P0/P1 风险：
是否阻断：
修复建议：
```

### 场景 6：提交前 review

- [ ] 运行 `/dify:review-changes`。
- [ ] 多 agent review 当前 diff。
- [ ] 输出 confirmed findings。
- [ ] 输出 recommended validation。
- [ ] 修复 confirmed findings 后再次 review。

记录：

```text
日期：
diff 摘要：
confirmed findings：
修复结果：
验证命令：
```

## 3. 最终交付清单

### 配置与代码

- [ ] `.claude/settings.json`
- [ ] `.claude/rules/*.md`
- [ ] `.claude/skills/*`
- [ ] `.claude/agents/*.md`
- [ ] `.claude/commands/dify/*.md`
- [ ] `.claude/workflows/*.js`
- [ ] `.claude/hooks/*.mjs`
- [ ] `.mcp.json`

### 文档

- [ ] `.claude/source/claude基础设施/README.md`
- [ ] `.claude/source/claude基础设施/00-current-state.md`
- [ ] `.claude/source/claude基础设施/01-task-list.md`
- [ ] `.claude/source/claude基础设施/02-target-architecture.md`
- [ ] `.claude/source/claude基础设施/usage-guide.md`
- [ ] `.claude/source/claude基础设施/commands-reference.md`
- [ ] `.claude/source/claude基础设施/agents-reference.md`
- [ ] `.claude/source/claude基础设施/skills-reference.md`
- [ ] `.claude/source/claude基础设施/workflows-reference.md`
- [ ] `.claude/source/claude基础设施/security-and-permissions.md`
- [ ] `.claude/source/claude基础设施/maintenance-guide.md`
- [ ] `.claude/source/claude基础设施/acceptance-checklist.md`

## 4. 已知问题模板

```md
## Known Issue: <title>

- 日期：
- 影响范围：
- 严重程度：P0 / P1 / P2 / P3
- 现象：
- 原因：
- 临时 workaround：
- 最终修复方案：
- owner：
- 状态：open / in-progress / resolved
```

## 5. 后续优化 TODO 模板

```md
## TODO: <title>

- 背景：
- 目标：
- 涉及文件：
- 依赖项：
- 风险：
- 验收标准：
- 优先级：P0 / P1 / P2 / P3
```
