# Claude Code CLI Flags & Permission Modes 完整指南

## 一、什么是 CLI Flags

CLI Flags = **Claude Code 每次启动时的运行参数**。它们决定了这次会话使用什么模型、什么权限模式、是否隔离、是否交互——是把你配置好的所有模块（Settings/Agents/Skills/Hooks...）"激活"的入口。

> CLI Flags 是"钥匙"——配置是锁上的机关，启动参数决定以什么方式打开门。

| | CLI Flags | settings.json | CLAUDE.md |
|---|---|---|---|
| 持久性 | 单次会话 | 永久 | 永久 |
| 优先级 | 高于 settings.json | 低于 CLI Flags | 最低（知识层） |
| 作用 | 运行时行为 | 工具权限/hooks/配置 | 项目知识 |
| 修改方式 | 命令行参数 | 编辑文件 | 编辑文件 |

---

## 二、启动模式：交互式 vs 非交互式

Claude Code 有两种根本不同的运行模式：

### 交互式模式（默认）

```bash
claude                     # 启动 REPL
claude "帮我修 bug"        # 带初始 prompt 启动 REPL
claude -c                  # 继续上次对话
claude -r                  # 选择历史会话恢复
```

- 持续对话，可多轮交互
- 有 TUI 界面（进度条、状态栏、权限弹窗）
- 支持 `/` 命令、`Shift+Tab` 切换模式

### 非交互式模式（`-p` / `--print`）

```bash
claude -p "列出所有 TODO"                    # 执行完输出结果就退出
echo "分析这段代码" | claude -p              # stdin 管道输入
claude -p --output-format json "提取数据"   # JSON 结构化输出
```

- 一次性执行，输出结果后退出
- 无 TUI，适合脚本/CI/管道
- 支持 `--max-turns`、`--max-budget-usd` 限制

**使用场景对照**：

| 场景 | 模式 | 命令 |
|------|------|------|
| 日常开发 | 交互式 | `claude` |
| CI 代码审查 | 非交互式 | `claude -p --output-format json "Review this PR"` |
| 脚本自动化 | 非交互式 | `claude -p --permission-mode bypassPermissions "..."` |
| 恢复工作 | 交互式 | `claude -c` 或 `claude -r` |
| 并行任务 | 交互式+worktree | `claude -w` |

---

## 三、Permission Modes（权限模式）— 核心概念

权限模式决定了 **Claude 的自主权有多大**——从"每步都问"到"完全自主"：

```
←─── 保守 ────────────────────────────────────── 激进 ───→

  plan          default        acceptEdits       auto       bypassPermissions
   │               │                │              │               │
   │ 只能规划      │ 危险操作问      │ 文件编辑     │ AI自动       │ 什么都不问
   │ 不能执行      │ 其余自动        │ 自动通过     │ 判断安全性   │ 完全信任
   │               │                │              │               │
   └───────────────┴────────────────┴──────────────┴───────────────┘
```

### 五种模式详解

| 模式 | 行为 | 适用场景 | 风险等级 |
|------|------|----------|:--------:|
| **plan** | 只能读代码和制定方案，不能执行任何修改 | 方案评审、架构设计 | 最低 |
| **default** | 按 settings.json 的 allow/ask/deny 规则执行 | 日常开发 | 低 |
| **acceptEdits** | 文件编辑（Edit/Write）自动通过，其他仍问 | 信任 Claude 改文件 | 中 |
| **auto** | AI 自动分类判断操作是否安全，安全则自动通过 | 高效开发（beta） | 中高 |
| **bypassPermissions** | 跳过所有权限检查，什么都自动执行 | 沙箱/容器/CI（无网络） | 最高 |

### 启动时指定

```bash
claude --permission-mode plan        # 只做方案，不执行
claude --permission-mode auto        # AI 自动判断
claude --permission-mode bypassPermissions  # 全自动（仅限沙箱！）
```

### 运行时切换

| 操作 | 方式 |
|------|------|
| 切换到 auto mode | `Shift+Tab` 或 输入 `!auto` |
| 临时进入 plan mode | `/plan` 命令 |
| 查看当前模式 | 状态栏显示 |

### auto mode 的工作原理

```
Claude 想执行操作（如 Bash(rm file.txt)）
    │
    ▼
Auto Mode 分类器评估：
    ├─ 操作是否可逆？
    ├─ 是否影响系统外部（网络/文件系统/进程）？
    ├─ 是否在 allow 规则内？
    ├─ 是否在 ask/deny 规则内？
    │
    ├─ 判定安全 → 自动执行，不弹窗
    └─ 判定不确定/危险 → 仍然弹窗确认
```

auto mode 不是 bypass——它仍然会对高风险操作弹窗，只是减少了低风险的确认噪音。

---

## 四、CLI Flags 完整分类

### 4.1 会话管理

```bash
claude -c                    # 继续最近一次对话
claude -r                    # 交互式选择历史会话
claude -r "search term"      # 按关键词搜索会话
claude --resume <session-id> # 按 ID 恢复指定会话
claude --from-pr 123         # 恢复关联 PR #123 的会话
claude --fork-session -r     # 恢复但创建新会话 ID（不修改原会话）
claude --session-id <uuid>   # 使用指定 UUID 作为会话 ID
claude -n "feature-auth"     # 给会话命名（显示在 /resume 列表中）
```

### 4.2 模型与性能

```bash
claude --model opus          # 使用 Opus（最强，最贵）
claude --model sonnet        # 使用 Sonnet（均衡）
claude --model haiku         # 使用 Haiku（最快，最便宜）
claude --effort high         # 高推理努力
claude --effort low          # 低推理努力（快但浅）
claude --fallback-model sonnet  # 主模型不可用时退而求其次（仅 -p）
```

### 4.3 权限与安全

```bash
claude --permission-mode auto                # AI 自动判断
claude --permission-mode plan                # 只读方案模式
claude --permission-mode acceptEdits         # 文件编辑自动通过
claude --permission-mode bypassPermissions   # 跳过所有检查（沙箱专用）
claude --dangerously-skip-permissions        # 终极 bypass（仅限隔离环境！）
claude --allowedTools "Bash(git *) Edit"     # 额外放行的工具
claude --disallowedTools "Bash(rm *)"        # 额外禁止的工具
claude --tools "Bash,Edit,Read"              # 仅保留这些工具
```

### 4.4 输出格式（非交互式专用）

```bash
claude -p "query"                            # 文本输出
claude -p --output-format json "query"       # JSON 单次输出
claude -p --output-format stream-json "q"    # 实时流式 JSON
claude -p --json-schema '{"type":"object"}'  # 强制输出符合 schema
claude -p --verbose "query"                  # 详细日志输出
```

### 4.5 System Prompt

```bash
claude --system-prompt "你是安全审计员"           # 完全替换系统 prompt
claude --system-prompt-file ./my-prompt.md       # 从文件加载
claude --append-system-prompt "额外规则..."      # 追加到默认 prompt
claude --append-system-prompt-file ./extra.md    # 追加文件内容
```

### 4.6 Agent 与多代理

```bash
claude --agent code-reviewer                     # 以特定代理启动
claude --agents '{"reviewer": {"description": "...", "prompt": "..."}}'  # 动态定义
claude -w                                        # 在 git worktree 中启动（隔离）
claude -w my-feature                             # 命名 worktree
claude -w --tmux                                 # worktree + tmux 分屏
```

### 4.7 MCP 与 Plugins

```bash
claude --mcp-config ./my-servers.json            # 加载额外 MCP 配置
claude --strict-mcp-config                       # 只用 --mcp-config 的服务器
claude --plugin-dir ./path/to/plugin             # 临时加载本地 plugin
claude --plugin-url https://example.com/p.zip    # 从 URL 加载 plugin
```

### 4.8 预算与限制

```bash
claude -p --max-budget-usd 5.00                  # 花费上限 $5（仅 -p）
claude -p --max-turns 20                         # 最多 20 轮（仅 -p）
```

### 4.9 特殊模式

```bash
claude --bare                  # 最小模式：跳过 hooks/LSP/plugins/auto-memory/CLAUDE.md
claude --safe-mode             # 禁用所有自定义配置（排障用）
claude --chrome                # 启用 Chrome 浏览器集成
claude --ide                   # 自动连接 IDE
claude --remote-control        # 启用远程控制（手机操控）
claude --debug api,hooks       # 调试模式，按类别过滤
```

---

## 五、环境变量

启动前在 shell 中设置，控制 Claude Code 的底层行为：

| 变量 | 作用 |
|------|------|
| `CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS=1` | 启用实验性 Agent Teams |
| `CLAUDE_CODE_EFFORT_LEVEL=high` | 默认推理努力 |
| `CLAUDE_CODE_SIMPLE=1` | 简单模式（仅 Bash + Edit） |
| `CLAUDE_CODE_NO_FLICKER=1` | 全屏无闪烁模式 |
| `CLAUDE_CODE_SAFE_MODE=1` | 安全模式（禁用自定义配置） |
| `DISABLE_AUTOUPDATER=1` | 禁用自动更新 |
| `CLAUDE_BASH_NO_LOGIN=1` | Bash 不用 login shell |
| `CLAUDE_CODE_TMPDIR=/tmp/claude` | 自定义临时目录 |
| `MAX_THINKING_TOKENS=16000` | 最大思考 token 数 |
| `ANTHROPIC_API_KEY=sk-...` | API 密钥（非 OAuth 时） |

这些变量也可在 `settings.json` 的 `"env"` 字段中配置（参见 Settings 文档）。

---

## 六、常用启动组合（Recipes）

### 日常开发

```bash
claude                         # 最简启动，使用所有默认配置
claude -c                      # 继续上次工作
claude --model opus            # 复杂任务用最强模型
```

### 高效模式

```bash
claude --permission-mode auto  # 减少确认弹窗
claude --effort high           # 更深度思考
claude --permission-mode auto --model opus  # 组合：最强+最自主
```

### 安全/沙箱模式

```bash
# Docker 容器内（无网络）
claude --dangerously-skip-permissions -p "Build the project"

# 方案评审（不执行任何修改）
claude --permission-mode plan "Review this architecture"
```

### CI/CD 自动化

```bash
# 代码审查
claude -p --output-format json --max-budget-usd 2 "Review the diff on stdin"

# 结构化数据提取
claude -p --json-schema '{"type":"object","properties":{"bugs":{"type":"array"}}}' \
  "Find bugs in src/"

# PR 自动审查
claude -p --permission-mode bypassPermissions \
  --max-turns 10 \
  "Review changes since main and output findings"
```

### 隔离开发

```bash
# 在 worktree 中安全实验
claude -w experiment-refactor

# worktree + tmux（多窗口）
claude -w my-feature --tmux
```

### 排障

```bash
claude --safe-mode             # 禁用所有自定义（排查配置问题）
claude --bare                  # 最小启动（排查 hooks/plugins 问题）
claude --debug api,hooks       # 看 API 和 hook 的调试日志
```

---

## 七、Permission Mode 与 Settings 的交互

```
┌─────────────────────────────────────────────────────────┐
│  settings.json permissions                               │
│  ┌─────────────────────────────────────────────────┐    │
│  │  allow: [Edit(*), Bash(*), ...]                  │    │
│  │  ask:   [Bash(rm *), Bash(docker *), ...]        │    │
│  │  deny:  []                                       │    │
│  └─────────────────────────────────────────────────┘    │
├─────────────────────────────────────────────────────────┤
│  Permission Mode 叠加效果                                │
│                                                         │
│  plan:                                                  │
│    → 忽略 allow，所有修改操作都禁止                       │
│                                                         │
│  default:                                               │
│    → 严格按 allow/ask/deny 执行                          │
│                                                         │
│  acceptEdits:                                           │
│    → Edit/Write 自动通过（即使不在 allow 中）             │
│    → 其他仍按规则执行                                    │
│                                                         │
│  auto:                                                  │
│    → AI 分类器评估后，安全操作自动通过                     │
│    → ask 列表中的危险操作仍可能弹窗                       │
│                                                         │
│  bypassPermissions:                                     │
│    → 忽略所有规则，全部自动执行                           │
│    → deny 列表也被忽略！（除 managed-settings）           │
└─────────────────────────────────────────────────────────┘
```

**managed-settings 是最终防线**：即使 `bypassPermissions` 也无法绕过组织级强制的 deny 规则。

---

## 八、`-p` (print mode) 的完整能力

Print mode 是 Claude Code 的**程序化接口**——把 AI 当成 CLI 工具用：

```bash
# 管道组合
git diff | claude -p "Review this diff"
cat error.log | claude -p "Diagnose this error"

# JSON 输出 + jq 处理
claude -p --output-format json "List all TODO comments" | jq '.result'

# 结构化提取
claude -p --json-schema '{"type":"object","properties":{"files":{"type":"array","items":{"type":"string"}}}}' \
  "Which files need refactoring?"

# 流式处理
claude -p --output-format stream-json "Generate a report" | process-stream.py

# 预算控制
claude -p --max-budget-usd 1.50 --max-turns 5 "Quick analysis"
```

---

## 九、Worktree 模式详解

```bash
claude -w                    # 创建匿名 worktree，隔离当前 HEAD
claude -w my-experiment      # 创建命名 worktree
claude -w --tmux             # worktree + tmux 并行窗口
```

**解决的问题**：

| 场景 | 无 worktree | 有 worktree |
|------|-------------|-------------|
| Claude 实验性修改 | 在主分支改，改坏了要 `git reset` | 隔离分支，随时删掉 |
| 并行开发 | 一个 Claude 改文件时另一个不能改 | 各在自己的 worktree 互不干扰 |
| Agent isolation | 多代理可能写同一文件冲突 | `isolation: "worktree"` 各代理独立 |

---

## 十、CLI Flags 设计最佳实践

| 实践 | 原因 |
|------|------|
| 日常用 `default` mode + `auto` 偶尔切换 | 兼顾安全和效率 |
| CI/CD 始终用 `-p` + `--max-budget-usd` | 防止意外消耗 |
| 沙箱外永远不要 `bypassPermissions` | 没有安全网 = 灾难 |
| 复杂任务用 `--model opus --effort high` | 更好的推理质量 |
| 排障时用 `--safe-mode` 而非删配置 | 无损排查 |
| 恢复工作用 `-c` 而非重新描述 | 保持上下文连续 |
| `--worktree` 用于实验性修改 | 安全隔离，随时丢弃 |
| `--name` 给重要会话命名 | 方便之后 `/resume` 找到 |
| `--allowedTools` 临时放行而非改 settings | 单次生效不影响未来 |

---

## 十一、启动参数优先级

```
managed-settings.json (组织强制 — 不可覆盖)
       ↓
CLI Flags (本次会话 — 最高用户控制)
       ↓
.claude/settings.local.json (个人)
       ↓
.claude/settings.json (团队)
       ↓
~/.claude/settings.json (全局)
```

CLI Flag 优先级高于 settings.json——但低于 managed-settings。

**实际意味着**：
- `--model opus` 覆盖 settings 里配置的默认模型
- `--permission-mode auto` 覆盖 settings 里的默认权限
- `--allowedTools` 追加到 settings 的 allow 列表
- 但组织 managed deny 的工具，CLI 也无法解封
