# Claude Code Settings 完整指南

## 一、什么是 Settings

Settings = **Claude Code 的横切控制面（Control Plane）**。它不属于任何一层功能模块，而是治理所有层的权限/开关/配置——决定 Claude "能用什么工具"、"怎么响应事件"、"以什么风格输出"。

> Settings 是"操作系统的 kernel config"——它自己不执行任务，但决定了所有模块的行为边界。

```
         Settings（横切控制面 — 治理所有层）
─────────────────────────────────────────────
  Layer 1: 知识层       Memory, Rules, Skills
  Layer 2: 能力层       MCP, LSP, Hooks
  Layer 3: 编排层       Dynamic Workflows, Ultracode
  Layer 4: 运行层       CLI Flags, Scheduled Tasks
  Layer 5: 分发层       Plugins
```

### Settings 对每层的控制

| 层 | Settings 控制什么 |
|----|------------------|
| 知识层 | `respectGitignore`（搜索范围）、`plansDirectory`（方案存放） |
| 能力层 | `permissions`（工具 allow/deny/ask）、`enableAllProjectMcpServers`（MCP 开关）、`hooks`（注册事件）、`disableAllHooks` |
| 编排层 | `workflowKeywordTriggerEnabled`（ultracode 关键词开关）、`ultracode`（自动编排开关） |
| 运行层 | `env`（环境变量注入）、`outputStyle`、`spinnerVerbs`、`statusLine` |
| 分发层 | `enabledMcpjsonServers` / `disabledMcpjsonServers`（Plugin MCP 白/黑名单） |

---

## 二、配置层级（优先级从高到低）

```
┌─────────────────────────────────────────────────────────────┐
│  1. managed-settings.json        组织强制 (MDM 下发, 不可覆盖)   │
│     /Library/Managed Preferences/...                         │
├─────────────────────────────────────────────────────────────┤
│  2. 命令行参数                    单次会话 (不落盘)              │
│     claude --model opus --permission-mode plan               │
├─────────────────────────────────────────────────────────────┤
│  3. .claude/settings.local.json   项目个人 (git-ignored)       │
│     <project>/.claude/settings.local.json                    │
├─────────────────────────────────────────────────────────────┤
│  4. .claude/settings.json         团队共享 (提交到 git)         │
│     <project>/.claude/settings.json                          │
├─────────────────────────────────────────────────────────────┤
│  5. ~/.claude/settings.json       全局个人默认                  │
│     ~/.claude/settings.json                                  │
└─────────────────────────────────────────────────────────────┘
```

### 合并规则

- **字段级 merge**，非整体替换——多层的 `allow` 列表合并生效
- **deny 高层追加后下层无法解除**——managed 里 deny 的工具，任何下层都不能 allow 回来
- **CLI Flags 优先级高于 settings.json**——`--model opus` 覆盖 settings 里的模型
- **managed-settings 是最终防线**——即使 `bypassPermissions` 也无法绕过

### 物理文件位置

| 层级 | 路径 | 说明 |
|------|------|------|
| 组织强制 | `/Library/Managed Preferences/<bundle-id>/managed-settings.json`（macOS） | IT 通过 MDM 下发，开发者无法修改 |
| 命令行参数 | 不落盘 | `claude --model opus` 等，仅当次生效 |
| 项目个人 | `<project>/.claude/settings.local.json` | git-ignored，个人偏好 |
| 团队共享 | `<project>/.claude/settings.json` | 提交到 git，团队统一 |
| 全局个人 | `~/.claude/settings.json` | 跨所有项目的个人默认 |

---

## 三、settings.json 字段总览

| 字段 | 类型 | 作用 |
|------|------|------|
| **permissions.allow** | `string[]` | 自动放行的工具调用模式 |
| **permissions.deny** | `string[]` | 完全禁止的工具调用模式 |
| **permissions.ask** | `string[]` | 需用户确认的工具调用模式（覆盖 allow） |
| **spinnerVerbs** | `{mode, verbs}` | 加载动画文案，mode: `replace` / `append` |
| **spinnerTipsOverride** | `{tips, excludeDefault}` | 等待时提示文本 |
| **spinnerTipsEnabled** | `boolean` | 是否显示 spinner tips |
| **plansDirectory** | `string` | Plan Mode 文件输出目录 |
| **outputStyle** | `string` | 输出风格：`Explanatory` / `Concise` / `Verbose` / `Formal` |
| **statusLine** | `{type, command, padding}` | CLI 底部状态栏 |
| **attribution** | `{commit, pr}` | git commit / PR 自动署名模板 |
| **respectGitignore** | `boolean` | 搜索时是否遵循 .gitignore |
| **enableAllProjectMcpServers** | `boolean` | 自动启用 .mcp.json 中的 MCP 服务器 |
| **enabledMcpjsonServers** | `string[]` | 允许启用的 MCP 服务器白名单 |
| **disabledMcpjsonServers** | `string[]` | 禁止启用的 MCP 服务器黑名单 |
| **disableAllHooks** | `boolean` | 全局 hook 开关 |
| **env** | `Record<string, string>` | 注入环境变量 |
| **hooks** | `Record<event, HookConfig[]>` | 生命周期钩子注册 |
| **workflowKeywordTriggerEnabled** | `boolean` | 是否允许 prompt 中 "ultracode" 触发 workflow |
| **ultracode** | `boolean` | 会话级自动 workflow 开关（不持久化） |
| **effortLevel** | `string` | 持久化的 effort 级别 |
| **fastMode** | `boolean` | 快速模式（Opus 加速输出） |
| **thinkingBudgetTokens** | `number` | 固定 thinking token 预算 |
| **alwaysThinkingEnabled** | `boolean` | 始终启用 extended thinking |

---

## 四、权限模式语法

### 模式语法

```
Tool(*)                        → 工具所有调用
Tool(domain:xxx.com)           → 按域名限定
Bash(rm *)                     → 按命令前缀匹配
mcp__<server>__*               → MCP 服务器所有方法
mcp__<server>__<method>        → MCP 服务器特定方法
```

### 优先级

```
deny > ask > allow
```

即使 `Bash(*)` 在 allow 中，`Bash(rm *)` 在 ask 中仍会强制确认。deny 列表中的工具无法被任何下层解封。

### 示例

```json
{
  "permissions": {
    "allow": [
      "Edit(*)",                              // 编辑任意文件
      "Bash(*)",                              // 执行任意命令
      "WebFetch(domain:api.open-meteo.com)",  // 特定域名放行
      "mcp__playwright__*",                   // Playwright 所有工具
      "mcp__reddit__search_reddit"            // Reddit 仅搜索
    ],
    "deny": [
      "mcp__dangerous-server__*"              // 整个服务器禁止
    ],
    "ask": [
      "Bash(rm *)",                           // 删除需确认
      "Bash(docker *)",                       // Docker 需确认
      "Bash(kubectl *)",                      // K8s 需确认
      "Bash(git push *)"                      // push 需确认
    ]
  }
}
```

---

## 五、Hook 事件注册

Settings 中的 `hooks` 字段注册所有 30 个生命周期事件。详细说明见 [claude-code-hooks-guide.md](claude-code-hooks-guide.md)。

### 注册结构

```json
{
  "hooks": {
    "<EventName>": [
      {
        "matcher": "pattern",
        "hooks": [
          {
            "type": "command",
            "command": "python3 ./scripts/hooks.py",
            "timeout": 5000,
            "async": true,
            "once": true,
            "statusMessage": "EventName"
          }
        ]
      }
    ]
  }
}
```

### 事件分类速查

| 类别 | 事件 |
|------|------|
| 工具调用 | `PreToolUse`, `PostToolUse`, `PostToolUseFailure`, `PostToolBatch` |
| 权限 | `PermissionRequest`, `PermissionDenied` |
| 用户交互 | `UserPromptSubmit`, `UserPromptExpansion`, `Elicitation`, `ElicitationResult` |
| 会话 | `SessionStart`, `SessionEnd`, `Setup`, `Stop`, `StopFailure` |
| 压缩 | `PreCompact`, `PostCompact` |
| 子代理 | `SubagentStart`, `SubagentStop`, `TeammateIdle` |
| 任务 | `TaskCreated`, `TaskCompleted` |
| 系统 | `ConfigChange`, `CwdChanged`, `FileChanged`, `InstructionsLoaded`, `MessageDisplay`, `Notification`, `WorktreeCreate`, `WorktreeRemove` |

---

## 六、环境变量注入（env）

```json
{
  "env": {
    "CLAUDE_AUTOCOMPACT_PCT_OVERRIDE": "80",
    "MY_API_TOKEN": "sk-xxx"
  }
}
```

注入到 Claude 运行环境中的变量。常用场景：

| 变量 | 作用 |
|------|------|
| `CLAUDE_AUTOCOMPACT_PCT_OVERRIDE` | 自动压缩阈值（默认更高，设 80 可提前压缩避免溢出） |
| `MAX_THINKING_TOKENS` | 最大思考 token 数 |
| `CLAUDE_CODE_EFFORT_LEVEL` | 强制 effort 级别 |
| `CLAUDE_CODE_DISABLE_CRON` | 禁用定时任务 |
| 自定义 key | MCP Server 的 API 密钥等 |

---

## 七、推荐分层策略

| 放哪 | 放什么 |
|------|--------|
| `~/.claude/settings.json` | 通用模型偏好、全局 MCP 权限、个人 outputStyle |
| `.claude/settings.json` | hooks、团队权限、env、enableAllProjectMcpServers |
| `.claude/settings.local.json` | spinner 个性化、statusLine、个人调试变量、API key |
| `managed-settings.json` | 安全合规限制（deny 敏感工具、强制 hook） |

### 什么该共享 vs 什么该个人

| 团队共享 (settings.json) | 个人 (settings.local.json) |
|---|---|
| hooks 注册（全员统一音效/审计） | spinnerVerbs（个性文案） |
| permissions.ask（高危操作确认） | statusLine（个人状态栏） |
| env.CLAUDE_AUTOCOMPACT_PCT_OVERRIDE | env.MY_API_TOKEN |
| enableAllProjectMcpServers: true | disableAllHooks: true（个人静音） |
| outputStyle（团队统一风格） | 调试用 env 变量 |

---

## 八、permission mode 与 settings 的交互

```
┌────────────────────────────────────────────────────────┐
│  settings.json permissions                              │
│  allow: [Edit(*), Bash(*), mcp__playwright__*]          │
│  ask:   [Bash(rm *), Bash(docker *)]                    │
│  deny:  []                                              │
├────────────────────────────────────────────────────────┤
│  Permission Mode 叠加效果                                │
│                                                        │
│  plan:              所有修改操作禁止（忽略 allow）        │
│  default:           严格按 allow/ask/deny 执行           │
│  acceptEdits:       Edit/Write 自动通过，其余按规则       │
│  auto:              AI 分类器判断，安全则自动通过          │
│  bypassPermissions: 全部自动执行（deny 也忽略！）         │
│                                                        │
│  唯一例外: managed-settings 的 deny 不可绕过             │
└────────────────────────────────────────────────────────┘
```

---

## 九、其他重要字段详解

### outputStyle

```json
{ "outputStyle": "Explanatory" }
```

| 值 | 行为 |
|----|------|
| `Explanatory` | 教育性风格，带 ★ Insight 框 |
| `Concise` | 精简直接，最少字数 |
| `Verbose` | 详尽，多解释 |
| `Formal` | 正式语体 |

### statusLine

```json
{
  "statusLine": {
    "type": "command",
    "command": "echo \"$(git branch --show-current) | $(date +%H:%M)\"",
    "padding": 0
  }
}
```

CLI 底部状态栏，可动态显示 git 分支、时间、自定义信息。

### attribution

```json
{
  "attribution": {
    "commit": "Co-Authored-By: Claude <noreply@anthropic.com>",
    "pr": "Generated with [Claude Code](https://claude.ai/code)"
  }
}
```

自动添加到 Claude 生成的 commit 和 PR 中的署名。

### plansDirectory

```json
{ "plansDirectory": "./reports" }
```

Plan Mode 的方案文件输出位置（默认在 session 目录）。

---

## 十、Settings 设计最佳实践

| 实践 | 原因 |
|------|------|
| `ask` 列表放高危操作（rm/docker/kubectl/push） | 即使 `Bash(*)` 放行也能拦住 |
| 密钥放 `settings.local.json` 而非 `settings.json` | local 是 git-ignored，不会泄露 |
| `env.CLAUDE_AUTOCOMPACT_PCT_OVERRIDE: "80"` | 提前压缩避免上下文溢出 |
| `enableAllProjectMcpServers: true` 团队统一 | 免去每人首次确认 |
| `disableAllHooks: true` 放 local 用于调试 | 快速排查 hook 问题 |
| MCP 权限按工具粒度而非服务器粒度 | `mcp__reddit__search_reddit` 比 `mcp__reddit__*` 更安全 |
| managed-settings 强制 deny 敏感操作 | 企业合规：开发者无法绕过 |
| 不在 settings.json 中放大段注释 | JSON 不支持注释，用文档说明 |
