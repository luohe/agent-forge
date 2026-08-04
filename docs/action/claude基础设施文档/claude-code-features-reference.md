# Claude Code 功能特性速查手册

本文档覆盖不需要独立指南但值得了解的功能特性。每个特性提供：是什么、怎么用、适合什么场景。

---

## 一、文件与回退

### Checkpointing（自动文件追踪）

**是什么**：Claude 每次编辑文件时自动记录快照，支持回退到任意历史状态。

**怎么用**：

```bash
# 交互式回退
/rewind                    # 选择回退到哪个消息时的文件状态

# 快捷键
Esc-Esc                    # 快速撤销上一次修改

# SDK 中
conversation.rewindFiles(messageId, { dryRun: true })  # 预览回退
conversation.rewindFiles(messageId)                     # 执行回退
```

**SDK 启用**：

```typescript
query({ prompt: "...", options: { enableFileCheckpointing: true } })
```

**适合**：实验性修改后发现不对想回退；Claude 改坏了代码需要恢复。

---

## 二、模型与性能

### Fast Mode（快速模式）

**是什么**：让 Opus 模型以更快的输出速度运行（不降级为更小模型）。

**怎么用**：

```bash
/fast                      # 切换快速模式
```

或 settings.json：

```json
{ "fastMode": true }
```

**适合**：不需要最深推理但想用 Opus 能力时（如代码生成、文档撰写）。

---

### Advisor（双模型策略）

**是什么**：在主模型旁运行一个"顾问"模型——主模型做决策，advisor 提供额外视角或验证。

**怎么用**：

```bash
/advisor                           # 启用 advisor
claude --advisor                   # 启动时带 advisor
```

或 settings.json：

```json
{ "advisorModel": "sonnet" }       // 指定 advisor 使用的模型
```

**原理**：

```
用户 prompt → 主模型 (opus) 处理
                 ↕ advisor 模型 (sonnet) 提供建议/验证
             → 最终响应
```

**适合**：复杂决策需要"第二意见"；降低单模型盲点风险。

**状态**：Beta。

---

### Goal（自动停止条件）

**是什么**：设定一个条件，Claude 在满足条件时自动停止，不再继续。

**怎么用**：

```bash
/goal "all tests pass"             # 设定目标
/goal "no TypeScript errors"       # 另一个例子
/goal clear                        # 清除目标
```

**原理**：每轮结束时 Claude 检查条件是否满足——满足则自动停止，不满足则继续。

**适合**：`/loop` 配合使用——"持续修复直到测试全过"。

---

## 三、交互增强

### Remote Control（远程操控）

**是什么**：从手机/另一台设备向终端中的 Claude 发送 prompt 和接收通知。

**怎么用**：

```bash
/remote-control                    # 启用并获取连接 URL/二维码
/rc                                # 简写
claude --remote-control            # 启动时启用
```

**工作原理**：

```
手机浏览器 ──push prompt──→ Claude Code (终端)
           ←──通知/结果──
```

**适合**：Claude 长时间运行任务时你离开电脑，想从手机补充指令或查看结果。

---

### Voice Dictation（语音输入）

**是什么**：用语音代替打字输入 prompt。

**怎么用**：

```bash
/voice                             # 开始语音输入
```

**适合**：长 prompt 懒得打字；手不方便时（站立式办公、行走中）。

**状态**：Beta。

---

### Power-ups（功能教学）

**是什么**：10 个交互式教学课程，通过动画演示教你 Claude Code 的核心功能。

**怎么用**：

```bash
/powerup                           # 打开 power-up 菜单
```

**10 个课程**：

| # | 主题 | 教什么 |
|---|------|--------|
| 1 | Talk to your codebase | `@` 引用文件 |
| 2 | Steer with modes | `Shift+Tab`、plan、auto |
| 3 | Undo anything | `/rewind`、`Esc-Esc` |
| 4 | Run in the background | tasks、`/tasks` |
| 5 | Teach Claude your rules | CLAUDE.md、`/memory` |
| 6 | Extend with tools | MCP、`/mcp` |
| 7 | Automate your workflow | skills、hooks |
| 8 | Multiply yourself | subagents、`/agents` |
| 9 | Code from anywhere | remote-control、teleport |
| 10 | Dial the model | `/model`、`/effort` |

**适合**：新手快速上手；发现自己不知道的功能。

---

### No Flicker Mode（全屏无闪烁）

**是什么**：替代默认的 TUI 渲染方式，消除终端闪烁。

**怎么用**：

```bash
CLAUDE_CODE_NO_FLICKER=1 claude    # 环境变量启用
/tui fullscreen                    # 运行时切换
```

**适合**：录屏/演示时避免视觉干扰；对闪烁敏感的用户。

**状态**：Beta。

---

## 四、输出与分享

### Artifacts（可分享产物）

**是什么**：将 Claude 的输出打包为可分享的链接/文件。

**怎么用**：

```bash
/share                             # 生成分享链接
```

**适合**：把 Claude 生成的方案/代码分享给同事查看。

**状态**：Beta。

---

### Deep Links（URL 快速打开）

**是什么**：通过 URL scheme 直接打开 Claude Code 并定位到特定项目/prompt。

**格式**：

```
claude-cli://open?repo=https://github.com/user/repo&q=Fix+the+auth+bug
```

**适合**：从浏览器/文档中一键跳转到 Claude Code 开始工作。

---

## 五、内置 Skills（Bundled Skills）

Claude Code 自带一些预置技能，无需安装：

| Skill | 触发方式 | 功能 |
|-------|----------|------|
| **`/code-review`** | `/code-review [target]` | 代码审查（本地）。加 `ultra` 触发云端深度审查 |
| **`/batch`** | `/batch <pattern> <prompt>` | 对匹配的多个文件批量执行同一操作 |
| **`/doctor`** | `/doctor` | 诊断 Claude Code 配置健康状况 |
| **`/simplify`** | `/simplify` | 审查并简化最近修改的代码 |
| **`/init`** | `/init` | 初始化项目（生成 CLAUDE.md） |
| **`/review`** | `/review` | 审查代码变更 |
| **`/compact`** | `/compact` | 手动触发上下文压缩 |
| **`/model`** | `/model` | 切换模型 + effort level |
| **`/memory`** | `/memory` | 编辑 auto memory |
| **`/mcp`** | `/mcp` | 管理 MCP 服务器 |
| **`/hooks`** | `/hooks` | 管理 hooks |
| **`/config`** | `/config` | 快速配置项 |

---

## 六、CI/CD 集成

### GitHub Actions

**是什么**：在 GitHub Actions workflow 中运行 Claude Code 实现自动化。

**怎么用**：

```yaml
# .github/workflows/claude-review.yml
jobs:
  review:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - run: npm install -g @anthropic-ai/claude-code
      - run: |
          claude -p --output-format json \
            --permission-mode bypassPermissions \
            --max-budget-usd 2 \
            "Review the changes in this PR" > review.json
        env:
          ANTHROPIC_API_KEY: ${{ secrets.ANTHROPIC_API_KEY }}
```

**本质**：就是在 CI 环境中用 `-p` mode 运行 Claude Code CLI。

### GitLab CI/CD

同理，在 `.gitlab-ci.yml` 中使用 `claude -p`。

---

## 七、浏览器集成

### Chrome 集成

**是什么**：连接你的真实 Chrome 浏览器，Claude 可以看到控制台日志、网络请求、DOM。

**怎么用**：

```bash
claude --chrome                    # 启动时启用
```

**与 Playwright MCP 的区别**：

| | Chrome 集成 | Playwright MCP |
|---|---|---|
| 连接对象 | 你正在使用的真实浏览器 | 新启动的自动化浏览器 |
| 能看到 | 你的登录状态、cookie、控制台 | 干净环境 |
| 适合 | 调试你正在看的页面 | 自动化测试 |

---

### Computer Use（桌面操控）

**是什么**：让 Claude 通过 MCP Server 操控你的桌面——移动鼠标、点击、键入。

**怎么用**：通过 `computer-use` MCP server 启用（Desktop App 中可直接开启）。

**适合**：需要操作 GUI 应用（非 Web）的自动化场景。

**状态**：Beta，需谨慎使用。

---

## 八、高级模式

### Ultrareview（云端深度审查）

**是什么**：在云端沙箱中运行多代理并行代码审查。

**怎么用**：

```bash
/code-review ultra                 # 推荐方式
/ultrareview                       # 别名
claude ultrareview 123             # CLI 直接指定 PR
```

**与本地 /code-review 的区别**：

| | /code-review | /code-review ultra |
|---|---|---|
| 运行位置 | 本地 | 云端沙箱 |
| 深度 | 单代理 | 多代理并行 |
| 费用 | token 计费 | 3 次/月免费，之后 credits |
| 结果 | 对话中显示 | 结构化 findings 报告 |

---

### Ultraplan（云端深度计划）

**是什么**：在云端生成多代理并行的实现计划，支持浏览器查看和编辑。

**怎么用**：

```bash
/ultraplan "实现用户认证模块"
```

**流程**：生成计划 → 浏览器中查看/修改 → 确认后可执行或发回终端。

**状态**：Beta。

---

### Ralph Wiggum Loop（自演化循环）

**是什么**：让 Claude 在长循环中自主运行——执行 → 检查结果 → 调整策略 → 继续，直到任务完成。

**怎么用**：

```bash
claude plugins install ralph-loop  # 安装插件
```

**与 /loop 的区别**：

| | /loop | Ralph Wiggum |
|---|---|---|
| 执行方式 | 定时重复同一 prompt | 每轮根据上轮结果调整 |
| 智能 | 机械 | 自演化 |
| 时长 | 分钟/小时 | 小时/天 |
| 实现 | CronCreate | Plugin + Stop Hook + 自动 resume |

**适合**：大规模自主任务（构建整个功能、长时间调试）。

---

## 九、会话与工作区

### Git Worktrees（隔离开发）

**是什么**：让 Claude 在独立的 git worktree 中工作，不影响主分支。

**怎么用**：

```bash
claude -w                          # 创建匿名 worktree
claude -w my-experiment            # 创建命名 worktree
claude -w --tmux                   # worktree + tmux 分屏
```

**在 Agent 中**：

```yaml
# agent frontmatter
isolation: "worktree"              # agent 在独立 worktree 中运行
```

**在 Workflow 中**：

```javascript
agent("refactor file", { isolation: "worktree" })  // 并行修改不冲突
```

**适合**：实验性修改（随时丢弃）；并行 agent 避免文件冲突。

---

### Claude Code Web

**是什么**：`claude.ai/code` 的浏览器版 Claude Code。

**特有能力**：
- Routines（云端定时任务）
- 无需本地安装
- 跨设备使用

**与 CLI 的关系**：

```bash
claude --remote                    # 从本地创建 web session
claude --teleport                  # 从 web session 拉回本地
```

---

## 十、Slack 集成

**是什么**：在 Slack 中 `@Claude` 即可使用 Claude Code 能力。

**特点**：
- 在 Slack 频道/DM 中直接对话
- 可以访问关联的代码仓库
- 团队成员无需安装 CLI

**设置**：`/install-slack-app` 或从 claude.ai 管理面板配置。

---

## 十一、Devcontainers

**是什么**：通过 `.devcontainer/` 配置让 Claude Code 在容器化环境中运行。

**适合**：
- 统一开发环境（避免"在我机器上能跑"）
- 隔离风险（容器内操作不影响宿主）
- CI 一致性

---

## 十二、Channels（消息通道）

**是什么**：Plugin 级别的通信通道——让 Claude Code 与外部系统（Slack/Discord/webhook）双向通信。

**状态**：Beta，通过 Plugin 实现。

---

## 十三、特性与架构层的映射

| 特性 | 所属架构层 | 本质 |
|------|-----------|------|
| Checkpointing | 知识层（Memory 的运行时形态） | 文件状态快照 |
| Fast Mode | 运行层（CLI Flag 的配置项） | 模型输出优化 |
| Advisor | 编排层（双模型协作） | 轻量 Agent Teams |
| Goal | 运行层（Scheduled Tasks 的停止条件） | 循环终止条件 |
| Remote Control | 运行层（CLI 的远程入口） | 网络 bridge |
| Voice | 运行层（输入方式） | STT 前端 |
| Power-ups | 知识层（交互式教学） | 内置文档 |
| Bundled Skills | 知识层（Skills 的内置版） | 预装 Skills |
| GitHub Actions | 运行层（CLI -p 的 CI 应用） | 自动化入口 |
| Chrome | 能力层（MCP 的特殊形态） | 浏览器 bridge |
| Computer Use | 能力层（MCP Server） | 桌面操控 |
| Ultrareview/plan | 编排层（预设 Workflow 模板） | 特化 Workflow |
| Ralph Wiggum | 运行层（Scheduled Tasks 的高级形态） | 自演化循环 |
| Worktrees | 运行层（隔离机制） | git 分支隔离 |
| Deep Links | 运行层（启动入口） | URL scheme |
| Artifacts | 分发层（输出分享） | 产物链接 |
| Channels | 能力层（通信 Plugin） | 消息 bridge |
