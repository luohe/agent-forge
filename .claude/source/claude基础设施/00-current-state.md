# Claude 基础设施现状盘点

## 1. 已有内容

| 类型       | 当前状态                                                                                                  |
| ---------- | --------------------------------------------------------------------------------------------------------- |
| 根指令     | `CLAUDE.md`、`AGENTS.md` 已存在，内容较短                                                                 |
| 子目录指令 | `api/AGENTS.md`、`web/AGENTS.md`、`e2e/AGENTS.md`、`cli/AGENTS.md`、`packages/dify-ui/AGENTS.md` 等已存在 |
| rules      | `.claude/rules/` 已有 8 个规则                                                                            |
| settings   | `.claude/settings.json` 已存在                                                                            |
| hooks      | settings 中已有 Bash PreToolUse hook：`npx -y block-no-verify@1.1.1`                                      |
| skills     | `.claude/skills/` 有 5 个 skill，符号链接到 `.agents/skills/`                                             |
| MCP        | 未发现项目级 `.mcp.json`                                                                                  |
| agents     | 未发现 `.claude/agents/`                                                                                  |
| commands   | 未发现 `.claude/commands/`                                                                                |
| workflows  | 未发现 `.claude/workflows/`                                                                               |
| plugins    | 未发现项目级 plugin 配置                                                                                  |

## 2. 已有 rules

当前 `.claude/rules/` 包括：

- `language.md`：始终使用中文回复。
- `clean-architecture.mini.md`：Clean Architecture 通用规则。
- `clean-code.mini.md`：Clean Code 通用规则。
- `ddd.md`：DDD 规则。
- `ddia.md`：数据设计规则。
- `deep-modules.md`：深模块规则。
- `poeaa.md`：企业应用架构规则。
- `release-it.md`：生产稳定性规则。

主要问题：部分规则路径来自其他项目模板，例如 `server/**`、`client/src/**`，与当前仓库的 `api/**`、`web/**` 不匹配。

## 3. 已有 skills

当前 `.claude/skills/` 通过 symlink 指向 `.agents/skills/`，包括：

- `backend-code-review`
- `frontend-code-review`
- `frontend-testing`
- `how-to-write-component`
- `e2e-cucumber-playwright`

这些 skill 已经覆盖后端审查、前端审查、前端测试、组件开发、E2E 测试等方法论，但还缺少面向 Dify → AgentForge 改造的专项能力。

## 4. 当前工程特点

当前仓库正在从 Dify 改造成 AgentForge：

- 保留 Dify 的多租户、RBAC、知识库、插件、MCP、PostgreSQL、Redis、Celery、Docker 等基础设施。
- 删除或弱化旧 Dify Agent Backend、Sandbox、Socket.IO workflow collaboration、Workflow 后端引擎、Workflow 前端编辑器等。
- 目标是引入 Claude Agent SDK，并围绕 Commands / Agents / Skills / Rules / MCP / Hooks / LSP 建设新执行层。

## 5. 当前缺口

1. rules 路径不适配当前仓库。
2. 缺少 Dify / AgentForge 专用 rules。
3. 缺少 repo-local agents。
4. 缺少 slash commands。
5. 缺少 dynamic workflows。
6. settings 缺少权限治理。
7. hooks 只有一个外部命令，缺少项目内安全和审计 hook。
8. 缺少 MCP / LSP 项目接入说明。
9. 缺少完整使用文档和维护文档。

## 6. 优先补齐方向

1. 修正 rules 路径并新增 Dify 专用 rules。
2. 新增核心 agents：删除扫描、stub 审计、API diff、SDK 接入规划、安全审查。
3. 新增 slash commands，形成用户入口。
4. 新增 workflows，支持大 PR review、删除影响分析、Agent SDK 迁移规划。
5. 强化 settings/hooks/MCP/LSP。
6. 补齐 usage/reference/maintenance 文档。
