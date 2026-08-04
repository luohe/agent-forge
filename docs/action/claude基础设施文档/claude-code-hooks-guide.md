# Claude Code Hooks 完整指南

## 一、什么是 Hook

Hook（钩子）= **生命周期事件的自动化响应器**。它在 Claude Code 运行过程中的特定事件点（工具调用前/后、会话开始/结束、权限请求等）自动触发外部脚本或命令。

> Hook 是"监控摄像头 + 自动门禁"——它观察 Claude 的每个动作，可以记录、通知、甚至拦截。

| | Hook | Rule | Skill | Agent |
|---|------|------|-------|-------|
| 本质 | 事件响应器 | 路径级约束 | 知识包 | 执行者 |
| 触发方式 | 事件发生时自动 | 路径匹配时 | 被调用时 | 被调用/PROACTIVELY |
| 执行位置 | 外部进程（Python/Shell/HTTP） | Claude 上下文内 | Claude 上下文内 | 独立上下文 |
| 能否拦截 Claude？ | **是**（可阻止工具调用） | 否（只是建议） | 否 | 否 |
| 作用 | 自动化、审计、安全卡控 | 知识注入 | 知识注入 | 任务执行 |

**关键区别**：Hook 是唯一能在 Claude 体外运行代码、并反过来影响 Claude 行为的机制。其他模块都在 Claude 的"脑内"工作。

---

## 二、Hook 解决的问题

| 问题 | 无 Hook | 有 Hook |
|------|---------|---------|
| 不知道 Claude 在干什么 | 只能盯着屏幕看 | 音效/通知告诉你状态 |
| 无法阻止危险操作 | 只能依赖权限规则 | PreToolUse 可程序化拦截 |
| 无审计记录 | 操作完就消失了 | 每个事件自动记录日志 |
| 团队无统一自动化 | 各人手动操作 | settings.json 共享 hook 配置 |
| CI/CD 无法集成 | Claude 是孤岛 | HTTP hooks 对接外部服务 |
| Agent 状态不透明 | 子代理静默运行 | SubagentStart/Stop 通知 |

---

## 三、核心概念详解

### 3.1 Hook 的执行模型

```
Claude Code 运行时
  │
  ├─ 事件发生（如 PreToolUse）
  │     │
  │     ▼
  │   检查 settings.json 中是否注册了该事件的 hook
  │     │
  │     ├─ 有 matcher？→ 检查是否匹配当前工具/文件
  │     │     │
  │     │     ├─ 匹配 → 触发 hook
  │     │     └─ 不匹配 → 跳过
  │     │
  │     └─ 无 matcher → 直接触发 hook
  │           │
  │           ▼
  │     ┌─────────────────────────────┐
  │     │ 执行外部命令/脚本           │
  │     │ - stdin 接收 JSON 上下文    │
  │     │ - stdout 返回 JSON 响应     │
  │     │ - 退出码决定结果            │
  │     └─────────────────────────────┘
  │           │
  │           ▼
  │     async: true → Claude 不等待，继续工作
  │     async: false → Claude 等待结果，可能被阻止
  │
  └─ 继续执行...
```

### 3.2 同步 vs 异步

| | 同步（`async: false`） | 异步（`async: true`） |
|---|---|---|
| Claude 是否等待 | 是，等 hook 完成 | 否，立即继续 |
| 能否拦截/修改行为 | 能（返回 block/deny） | 不能（仅副作用） |
| 适用场景 | 安全审计、输入验证、决策卡控 | 通知、日志、音效 |
| 对性能的影响 | 增加延迟 | 零影响 |
| 本仓库用法 | 未使用 | **全部使用**（纯音效通知） |

### 3.3 四种 Hook 类型

| 类型 | 执行方式 | 适用场景 | 本仓库使用 |
|------|----------|----------|:----------:|
| **`command`** | 运行 shell 命令，stdin/stdout JSON | 通用，最灵活 | ✓ |
| **`prompt`** | 发送 prompt 给模型，获取 yes/no 判断 | 需要 AI 判断力的决策 | — |
| **`agent`** | 生成子代理（可读文件），返回决定 | 需要检查文件/测试的验证 | — |
| **`http`** | POST JSON 到 URL，接收 JSON 响应 | 与外部服务/webhook 集成 | — |

### 3.4 Matcher 机制

Matcher 是事件级过滤器——决定"这个事件发生时，hook 是否应该触发"。

```json
{
  "hooks": {
    "PreToolUse": [
      {
        "matcher": "Bash",           ← 只在 Bash 工具调用时触发
        "hooks": [{ "type": "command", "command": "..." }]
      }
    ],
    "FileChanged": [
      {
        "matcher": ".envrc|.env",    ← 只在这些文件变更时触发
        "hooks": [{ "type": "command", "command": "..." }]
      }
    ]
  }
}
```

**不同事件的 matcher 匹配字段不同**：

| 事件 | matcher 匹配的字段 | 示例值 |
|------|-------------------|--------|
| PreToolUse / PostToolUse | `tool_name` | `Bash`、`Edit`、`mcp__memory__.*` |
| SubagentStart / SubagentStop | `agent_type` | `Explore`、`Plan`、自定义名称 |
| SessionStart | `source` | `startup`、`resume`、`clear` |
| FileChanged | `filename`（基本名） | `.envrc|.env|.env.local` |
| ConfigChange | `config_source` | `project_settings`、`user_settings` |
| StopFailure | `error` | `rate_limit`、`authentication_failed` |

**不支持 matcher 的事件**（始终触发）：`UserPromptSubmit`、`Stop`、`Setup`、`CwdChanged`、`WorktreeCreate`、`WorktreeRemove`、`TeammateIdle`、`TaskCreated`、`TaskCompleted`。

### 3.5 决策控制（拦截能力）

Hook 不仅能"观察"，还能"干预"。这是 Hook 最强大也最危险的能力：

```
Hook 返回 JSON → Claude 读取并执行决策

┌────────────────────────────────────────────────────┐
│ PreToolUse hook 返回:                               │
│ { "hookSpecificOutput": {                          │
│     "permissionDecision": "deny",                  │
│     "permissionDecisionReason": "不允许删除文件"    │
│ }}                                                  │
│                                                    │
│ → Claude 停止该工具调用，显示原因给用户              │
└────────────────────────────────────────────────────┘
```

| 事件 | 控制能力 | 用法 |
|------|----------|------|
| PreToolUse | 阻止/允许/询问 工具调用 | 安全卡控 |
| Stop | 阻止 Claude 停止（强制继续） | 确保任务完成 |
| UserPromptSubmit | 修改用户输入的 prompt | 输入预处理 |
| PostToolBatch | 阻止下一轮模型调用 | 批量审查 |
| PreCompact | 阻止上下文压缩 | 防止关键信息丢失 |

---

## 四、文件位置与目录结构

```
.claude/hooks/
├── HOOKS-README.md                    ← 详细文档
├── scripts/
│   └── hooks.py                       ← 统一入口脚本（所有事件路由到此）
├── config/
│   ├── hooks-config.json              ← 团队共享配置（提交到 git）
│   └── hooks-config.local.json        ← 个人覆盖（git-ignored）
└── sounds/                            ← 按事件分类的音效文件
    ├── pretooluse/
    │   ├── pretooluse.mp3
    │   ├── pretooluse.wav
    │   └── pretooluse-git-committing.mp3   ← 特殊子事件音效
    ├── posttooluse/
    ├── sessionstart/
    ├── sessionend/
    ├── stop/
    ├── subagentstart/
    ├── subagentstop/
    ├── permissionrequest/
    ├── permissiondenied/
    ├── notification/
    ├── ... (共 30+ 个事件目录)
    └── agent_pretooluse/              ← Agent 专属音效（前缀 agent_）
        ├── agent_pretooluse.mp3
        └── agent_pretooluse.wav
```

**注册位置**：Hook 在 `.claude/settings.json` 的 `hooks` 字段中声明（见 Settings 文档）。

---

## 五、settings.json 中的 Hook 配置结构

```json
{
  "hooks": {
    "<EventName>": [              ← 事件名称
      {
        "matcher": "pattern",     ← 可选：过滤条件（正则）
        "hooks": [                ← 该事件下的处理器数组
          {
            "type": "command",    ← 处理器类型
            "command": "...",     ← 要执行的命令
            "timeout": 5000,      ← 超时（毫秒）
            "async": true,        ← 异步执行
            "once": true,         ← 可选：仅触发一次
            "statusMessage": "",  ← 状态栏消息
            "if": "Bash(git *)"   ← 可选：条件执行
          }
        ]
      }
    ]
  }
}
```

### 处理器字段详解

| 字段 | 类型 | 必填 | 作用 |
|------|------|:----:|------|
| **type** | `string` | 是 | `command` / `prompt` / `agent` / `http` |
| **command** | `string` | type=command 时 | 要执行的 shell 命令 |
| **url** | `string` | type=http 时 | POST 目标 URL |
| **prompt** | `string` | type=prompt/agent 时 | 发送给模型的 prompt |
| **timeout** | `number` | 否 | 超时毫秒数（默认 5000，Setup 建议 30000） |
| **async** | `boolean` | 否 | `true` = 异步不阻塞 |
| **asyncRewake** | `boolean` | 否 | 异步但失败时唤醒模型（v2.1.72+） |
| **once** | `boolean` | 否 | `true` = 每会话仅触发一次 |
| **statusMessage** | `string` | 否 | hook 运行时状态栏显示的文字 |
| **if** | `string` | 否 | 条件执行，权限规则语法（v2.1.85+） |
| **headers** | `object` | type=http 时 | HTTP 请求头 |
| **allowedEnvVars** | `string[]` | type=http 时 | 允许在 headers 中使用的环境变量 |

---

## 六、全部 30 个 Hook 事件

### 工具调用类

| # | 事件 | 触发时机 | 能否拦截 | matcher 字段 |
|---|------|----------|:--------:|-------------|
| 1 | **PreToolUse** | 工具执行**前** | ✓ 可阻止 | `tool_name` |
| 2 | **PostToolUse** | 工具执行成功**后** | — | `tool_name` |
| 3 | **PostToolUseFailure** | 工具执行失败**后** | — | `tool_name` |
| 4 | **PostToolBatch** | 一批并行工具全部完成后 | ✓ 可阻止下轮 | 不支持 |

### 权限类

| # | 事件 | 触发时机 | 能否拦截 | matcher 字段 |
|---|------|----------|:--------:|-------------|
| 5 | **PermissionRequest** | 弹出权限确认时 | ✓ 可自动决定 | `tool_name` |
| 6 | **PermissionDenied** | 权限被拒绝后 | ✓ 可标记重试 | `tool_name` |

### 用户交互类

| # | 事件 | 触发时机 | 能否拦截 | matcher 字段 |
|---|------|----------|:--------:|-------------|
| 7 | **UserPromptSubmit** | 用户发送消息时 | ✓ 可修改 prompt | 不支持 |
| 8 | **UserPromptExpansion** | 斜杠命令展开时 | ✓ 可阻止展开 | `command_name` |
| 9 | **Elicitation** | MCP 请求用户输入时 | ✓ 可自动回复 | `server_name` |
| 10 | **ElicitationResult** | 用户回答 MCP 问题后 | ✓ 可覆盖回答 | `server_name` |

### 会话生命周期类

| # | 事件 | 触发时机 | 能否拦截 | 特殊选项 |
|---|------|----------|:--------:|----------|
| 11 | **SessionStart** | 会话启动/恢复 | — | `once: true` 推荐 |
| 12 | **SessionEnd** | 会话结束 | — | `once: true` 推荐 |
| 13 | **Setup** | 执行 /setup 初始化时 | — | timeout 建议 30000 |
| 14 | **Stop** | Claude 完成响应时 | ✓ 可阻止停止 | 不支持 matcher |
| 15 | **StopFailure** | API 错误导致终止时 | — | `error` |

### 子代理/团队类

| # | 事件 | 触发时机 | 能否拦截 | matcher 字段 |
|---|------|----------|:--------:|-------------|
| 16 | **SubagentStart** | 子代理启动时 | — | `agent_type` |
| 17 | **SubagentStop** | 子代理完成时 | — | `agent_type` |
| 18 | **TeammateIdle** | Agent Team 成员空闲 | ✓ 可停止 | 不支持 |
| 19 | **TaskCreated** | 后台任务创建时 | ✓ 可阻止创建 | 不支持 |
| 20 | **TaskCompleted** | 后台任务完成时 | — | 不支持 |

### 上下文管理类

| # | 事件 | 触发时机 | 能否拦截 | matcher 字段 |
|---|------|----------|:--------:|-------------|
| 21 | **PreCompact** | 上下文压缩**前** | ✓ 可阻止压缩 | `compact_trigger` |
| 22 | **PostCompact** | 上下文压缩**后** | — | `compact_trigger` |
| 23 | **InstructionsLoaded** | CLAUDE.md/Rules 加载时 | — | `load_reason` |

### 系统事件类

| # | 事件 | 触发时机 | 能否拦截 | matcher 字段 |
|---|------|----------|:--------:|-------------|
| 24 | **ConfigChange** | 配置文件变更时 | ✓ 可阻止 | `config_source` |
| 25 | **CwdChanged** | 工作目录切换时 | — | 不支持 |
| 26 | **FileChanged** | 被监控文件变更时 | — | `filename` |
| 27 | **WorktreeCreate** | git worktree 创建时 | ✓ 可使创建失败 | 不支持 |
| 28 | **WorktreeRemove** | git worktree 删除时 | — | 不支持 |
| 29 | **Notification** | 桌面通知触发时 | — | `notification_type` |
| 30 | **MessageDisplay** | 消息渲染给用户时 | ✓ 可替换显示文本 | 不支持 |

---

## 七、环境变量

Hook 脚本可使用以下环境变量：

| 变量 | 可用范围 | 含义 |
|------|----------|------|
| `$CLAUDE_PROJECT_DIR` | 所有 hooks | 项目根目录 |
| `$CLAUDE_ENV_FILE` | SessionStart, CwdChanged, FileChanged | 持久化环境变量的文件路径 |
| `$CLAUDE_SKILL_DIR` | Skill hooks | Skill 自身目录 |
| `$CLAUDE_PLUGIN_ROOT` | Plugin hooks | 插件根目录 |
| `$CLAUDE_CODE_REMOTE` | 所有 hooks | 远程环境为 `"true"` |

### stdin JSON 通用字段

每个 hook 通过 stdin 接收 JSON，包含：

| 字段 | 类型 | 含义 |
|------|------|------|
| `hook_event_name` | string | 事件名（如 `"PreToolUse"`） |
| `session_id` | string | 会话标识符 |
| `transcript_path` | string | 对话记录文件路径 |
| `cwd` | string | 当前工作目录 |
| `permission_mode` | string | 权限模式 |
| `agent_id` | string | 子代理 ID（代理内触发时） |
| `agent_type` | string | 代理类型名称 |

每个事件还有自己的特有字段（如 PreToolUse 有 `tool_name`、`tool_input`）。

---

## 八、配置层级与覆盖

### 全局开关

```json
// .claude/settings.local.json
{ "disableAllHooks": true }    ← 一键关闭所有 hook
```

### 逐个开关

```
.claude/hooks/config/
├── hooks-config.json          ← 团队共享默认值
└── hooks-config.local.json    ← 个人覆盖（优先级更高，git-ignored）
```

```json
// hooks-config.json（团队默认：全部启用）
{
  "disableLogging": false,
  "disablePreToolUseHook": false,
  "disableSessionStartHook": false,
  ...
}

// hooks-config.local.json（个人：关掉太吵的）
{
  "disablePostToolUseHook": true,
  "disableLogging": true
}
```

**覆盖优先级**：

```
managed-settings (组织强制 hooks，不可禁用)
    ↓
.claude/settings.local.json 的 disableAllHooks
    ↓
hooks-config.local.json (个人逐个开关)
    ↓
hooks-config.json (团队逐个开关)
```

---

## 九、Agent Hooks（代理级钩子）

Agent 可以在 frontmatter 中定义**仅在自身生命周期内生效**的 hooks：

```yaml
# .claude/agents/weather-agent.md
---
hooks:
  PreToolUse:
    - matcher: ".*"
      hooks:
        - type: command
          command: python3 ${CLAUDE_PROJECT_DIR}/.claude/hooks/scripts/hooks.py --agent=voice-hook-agent
          timeout: 5000
          async: true
---
```

### 支持的 Agent Hook 事件（6 个）

| 事件 | 触发时机 |
|------|----------|
| PreToolUse | Agent 调用工具前 |
| PostToolUse | Agent 工具调用成功后 |
| PermissionRequest | Agent 工具需要权限时 |
| PostToolUseFailure | Agent 工具调用失败后 |
| Stop | Agent 完成时（实际接收为 `SubagentStop`） |
| SubagentStop | Agent 的子代理完成时 |

**注意**：Agent frontmatter hooks 不支持 `once: true` 选项。

### Agent 专属音效

```
sounds/
├── pretooluse/           ← 全局事件音效
├── agent_pretooluse/     ← Agent 事件音效（前缀 agent_）
├── agent_posttooluse/
├── agent_stop/
└── agent_subagentstop/
```

通过 `--agent=` 参数，`hooks.py` 知道当前是 Agent 上下文，播放 `agent_*` 目录的音效。

---

## 十、本仓库的 Hook 实现模式

### 统一路由架构

```
所有 30 个事件
     │
     ▼
settings.json 注册
     │
     ▼
python3 .claude/hooks/scripts/hooks.py    ← 单入口
     │
     ├─ 读取 stdin JSON → 获取 hook_event_name
     ├─ 检查 hooks-config.json / .local.json → 是否被禁用
     ├─ 根据事件名 → 定位音效文件目录
     ├─ 根据平台 → 选择播放器（afplay/paplay/winsound）
     └─ 播放音效（异步，不阻塞）
```

### 特殊事件处理

| 事件 | 特殊逻辑 |
|------|----------|
| PreToolUse (git commit) | 检测到 `git commit` 命令时，播放 `pretooluse-git-committing` 而非通用 `pretooluse` 音效 |
| FileChanged | 有 `matcher: ".envrc|.env|.env.local"`，只监控环境变量文件 |
| SessionStart / SessionEnd / PreCompact | 设置 `once: true`，每会话仅触发一次 |
| Setup | timeout 设为 30000ms（其他都是 5000ms） |

---

## 十一、典型使用场景

### 场景 1：音效通知系统（本仓库）

```json
{
  "type": "command",
  "command": "python3 ${CLAUDE_PROJECT_DIR}/.claude/hooks/scripts/hooks.py",
  "async": true
}
```

- 所有事件异步播放音效
- 不看屏幕也知道 Claude 状态
- 零性能影响

### 场景 2：安全卡控（同步拦截）

```json
{
  "hooks": {
    "PreToolUse": [{
      "matcher": "Bash",
      "hooks": [{
        "type": "command",
        "command": "./scripts/validate-command.sh",
        "timeout": 5000
      }]
    }]
  }
}
```

脚本检查命令是否安全，不安全时返回 `{"hookSpecificOutput": {"permissionDecision": "deny"}}`。

### 场景 3：CI/CD 集成（HTTP hook）

```json
{
  "hooks": {
    "Stop": [{
      "hooks": [{
        "type": "http",
        "url": "http://localhost:8080/hooks/task-complete",
        "timeout": 10000
      }]
    }]
  }
}
```

Claude 完成任务时通知外部系统。

### 场景 4：审计日志

```json
{
  "hooks": {
    "PostToolUse": [{
      "hooks": [{
        "type": "command",
        "command": "python3 ./scripts/audit-logger.py",
        "async": true
      }]
    }]
  }
}
```

记录每个工具调用到日志文件，合规审计用。

### 场景 5：自动回答（无头模式）

```json
{
  "hooks": {
    "PreToolUse": [{
      "matcher": "AskUserQuestion",
      "hooks": [{
        "type": "command",
        "command": "./scripts/auto-answer.sh"
      }]
    }]
  }
}
```

CI 环境中自动回答 Claude 的提问，无需人工介入。

---

## 十二、Hook 设计最佳实践

| 实践 | 原因 |
|------|------|
| 副作用 hook 用 `async: true` | 音效/日志/通知不应阻塞 Claude |
| 安全卡控 hook 用 `async: false` | 必须等待判定结果才能继续 |
| 单入口脚本 + 事件分发 | 避免 30 个独立脚本的维护噩梦 |
| `hooks-config.local.json` 允许个人覆盖 | 团队统一配置，个人可按需静音 |
| `once: true` 用于 SessionStart/End | 避免恢复会话时重复触发 |
| `timeout` 不宜过长 | 同步 hook 超时会导致 Claude 卡住 |
| `matcher` 尽量精确 | 减少不必要的进程生成 |
| 用 `if` 进一步细化（v2.1.85+） | matcher 匹配工具名，`if` 匹配工具参数 |
| Agent hooks 用独立音效目录 | 区分全局事件和 Agent 内事件 |

---

## 十三、Hook 在整体架构中的位置

```
┌─────────────────────────────────────────────────────────┐
│                   上下文注入层                            │
│  CLAUDE.md  │  Rules (paths:)  │  Skills (按需)         │
├─────────────────────────────────────────────────────────┤
│                   执行链路                               │
│  Command ──→ Agent ──→ Skill                            │
├─────────────────────────────────────────────────────────┤
│                   生命周期层（Hooks）                     │
│  ┌─────────────────────────────────────────────────┐    │
│  │  PreToolUse → [工具执行] → PostToolUse           │    │
│  │  SessionStart → [会话] → SessionEnd              │    │
│  │  SubagentStart → [Agent] → SubagentStop          │    │
│  │  PreCompact → [压缩] → PostCompact               │    │
│  └─────────────────────────────────────────────────┘    │
│  ↕ 外部世界（脚本/HTTP/音效/日志/CI）                    │
└─────────────────────────────────────────────────────────┘
```

Hook 是 Claude Code 与外部世界的**唯一程序化桥梁**：

- 上层（Rules/Skills）影响 Claude 的"想法"
- 中层（Command/Agent）控制 Claude 的"行动"
- 下层（Hooks）连接 Claude 与外部系统的"反馈回路"

---

## 十四、本仓库音效文件一览

| 事件目录 | 文件 | 触发时机 |
|----------|------|----------|
| `sessionstart/` | sessionstart.mp3/wav | 会话启动 |
| `sessionend/` | sessionend.mp3/wav | 会话结束 |
| `setup/` | Setup.mp3/wav | /setup 初始化 |
| `userpromptsubmit/` | userpromptsubmit.mp3/wav | 用户发送消息 |
| `userpromptexpansion/` | userpromptexpansion.mp3/wav | 命令展开 |
| `pretooluse/` | pretooluse.mp3/wav | 工具调用前 |
| `pretooluse/` | pretooluse-git-committing.mp3/wav | git commit 前（特殊） |
| `posttooluse/` | posttooluse.mp3/wav | 工具调用成功后 |
| `posttoolusefailure/` | posttoolusefailure.mp3/wav | 工具调用失败后 |
| `posttoolbatch/` | posttoolbatch.wav/mp3 | 一批工具完成后 |
| `permissionrequest/` | permissionrequest.mp3/wav | 权限请求弹出 |
| `permissiondenied/` | permissiondenied.mp3/wav | 权限被拒绝 |
| `notification/` | notification.mp3/wav | 桌面通知 |
| `messagedisplay/` | messagedisplay.mp3/wav | 消息渲染 |
| `stop/` | stop.mp3/wav | Claude 停止响应 |
| `stopfailure/` | stopfailure.mp3/wav | 停止时出错 |
| `subagentstart/` | subagentstart.mp3/wav | 子代理启动 |
| `subagentstop/` | subagentstop.mp3/wav | 子代理结束 |
| `precompact/` | precompact.mp3/wav | 压缩前 |
| `postcompact/` | postcompact.mp3/wav | 压缩后 |
| `configchange/` | configchange.mp3/wav | 配置变更 |
| `cwdchanged/` | cwdchanged.mp3/wav | 目录切换 |
| `filechanged/` | filechanged.mp3/wav | 文件变更 |
| `worktreecreate/` | worktreecreate.mp3/wav | worktree 创建 |
| `worktreeremove/` | worktreeremove.mp3/wav | worktree 删除 |
| `taskcreated/` | taskcreated.mp3/wav | 任务创建 |
| `taskcompleted/` | taskcompleted.mp3/wav | 任务完成 |
| `teammateidle/` | teammateidle.mp3/wav | 队友空闲 |
| `elicitation/` | elicitation.mp3/wav | MCP 请求输入 |
| `elicitationresult/` | elicitationresult.mp3/wav | MCP 输入结果 |
| `instructionsloaded/` | instructionsloaded.mp3/wav | 指令加载 |
| `agent_pretooluse/` | agent_pretooluse.mp3/wav | Agent 工具调用前 |
| `agent_posttooluse/` | agent_posttooluse.mp3/wav | Agent 工具成功后 |
| `agent_posttoolusefailure/` | agent_posttoolusefailure.mp3/wav | Agent 工具失败后 |
| `agent_permissionrequest/` | agent_permissionrequest.mp3/wav | Agent 权限请求 |
| `agent_stop/` | agent_stop.mp3/wav | Agent 停止 |
| `agent_subagentstop/` | agent_subagentstop.mp3/wav | Agent 子代理停止 |

音效由 [ElevenLabs](https://elevenlabs.io/) TTS 生成，语音：Samara X。
