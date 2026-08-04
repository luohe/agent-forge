# Claude Code Agent Teams 完整指南

## 一、什么是 Agent Teams

Agent Teams = **多个独立 Claude Code 会话组成的协作团队**。每个 Teammate 拥有完整的上下文窗口、CLAUDE.md、MCP 服务器、Skills——不是受限的子代理，而是"完整的同事"，通过共享任务列表协调工作。

> Agent Teams 是"项目组"——不是一个人（主 Claude）指挥临时工（Agent），而是一群全职同事并行开发，通过任务看板协作。

| | Agent Teams | Dynamic Workflows | Subagents (Agent 工具) |
|---|---|---|---|
| 成员身份 | 完整 Claude Code 会话 | 轻量代理函数 | 独立上下文窗口 |
| 上下文 | 完整（CLAUDE.md + MCP + Skills 全加载） | 仅 prompt + schema | 独立但受限（allowedTools） |
| 通信方式 | 共享任务列表 + SendMessage | 函数返回值 | 返回文本/结构化数据 |
| 并行方式 | tmux/iTerm2 分屏 或 in-process | parallel()/pipeline() | 后台运行 |
| 编排控制 | Lead 分配 + Teammates 自主 | 脚本确定性控制 | 调用方控制 |
| 适合 | 多人并行开发同一项目 | 批量分析/验证/研究 | 单一委托任务 |
| 状态 | Beta（实验性） | 稳定 | 稳定 |

---

## 二、Agent Teams 解决的问题

| 问题 | 无 Agent Teams | 有 Agent Teams |
|------|----------------|----------------|
| 并行开发互相阻塞 | 一个 Claude 改文件时不能同时改别的 | 3 个 Teammate 各改各的 |
| 上下文不够用 | 一个窗口装不下前端+后端+测试 | 每人独立窗口，专注自己领域 |
| 子代理太"轻" | Subagent 没有完整 CLAUDE.md/MCP | Teammate 完整加载所有配置 |
| 协调靠 prompt | 主 Claude 手动安排每步 | 共享任务列表自动协调 |
| 无法可视化并行 | 后台 agent 看不到进度 | tmux/iTerm2 分屏实时看 |

---

## 三、核心概念详解

### 3.1 Team 角色

```
┌────────────────────────────────────────────────────┐
│                     LEAD（你）                       │
│          主 Claude Code 会话                        │
│          负责：分配任务、创建团队、协调合并           │
└───────────────────┬────────────────────────────────┘
                    │ 生成 Teammates
        ┌───────────┼───────────┐
        ▼           ▼           ▼
┌──────────────┐ ┌──────────┐ ┌──────────────┐
│ Teammate A   │ │Teammate B│ │ Teammate C   │
│ 完整 Claude  │ │完整 Claude│ │ 完整 Claude  │
│ 会话         │ │ 会话     │ │ 会话         │
│              │ │          │ │              │
│ 有 CLAUDE.md │ │有 MCP    │ │有 Skills     │
│ 有 Hooks     │ │有 Hooks  │ │有 Hooks      │
└──────┬───────┘ └────┬─────┘ └──────┬───────┘
       │              │              │
       └──────────────┼──────────────┘
                      ▼
        ┌──────────────────────────┐
        │    Shared Task List      │
        │    共享任务列表            │
        └──────────────────────────┘
```

### 3.2 共享任务列表

Teammates 通过共享任务列表（TaskCreate/TaskCompleted）协调：

```
Task List:
  ☐ Agree on data contract: {time, tz, formatted}
  ☐ Command uses Agent tool (not bash)
  ☐ Agent preloads time-fetcher skill
  ☐ Skill reads time from context (no re-fetch)
  ☐ All files inside agent-teams/.claude/
```

- Lead 创建初始任务
- Teammates 认领、完成、报告
- Hooks 可监控 TaskCreated / TaskCompleted / TeammateIdle 事件

### 3.3 Teammate vs Subagent

| 维度 | Teammate | Subagent (Agent 工具) |
|------|----------|----------------------|
| 上下文大小 | 完整（与主 Claude 相同） | 受限（仅 prompt + agent body） |
| 配置加载 | CLAUDE.md + Rules + Skills + MCP + Hooks 全加载 | 仅 allowedTools + skills 字段 |
| 通信方式 | SendMessage + 共享任务 | 返回值 |
| 生命周期 | 持续存在直到任务完成 | 执行完立即释放 |
| 可见性 | tmux/iTerm2 分屏可视 | 后台不可见 |
| 独立性 | 可自主决策、自主探索 | 严格按 prompt 执行 |
| 文件隔离 | 默认共享文件系统 | 可用 `isolation: "worktree"` |

### 3.4 显示模式

| 模式 | 设置 | 行为 |
|------|------|------|
| **in-process** | `"teammateMode": "in-process"` | 默认。Teammates 在主进程内运行，进度在主界面显示 |
| **tmux** | `"teammateMode": "tmux"` | 每个 Teammate 一个 tmux pane，分屏可视 |
| **iterm2** | `"teammateMode": "iterm2"` | iTerm2 原生分屏（macOS） |
| **auto** | `"teammateMode": "auto"` | 自动检测：有 tmux/iTerm2 就用分屏，否则 in-process |

---

## 四、启用与配置

### 环境变量启用（实验性）

```bash
CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS=1 claude
```

或在 settings.json 的 `env` 中：

```json
{
  "env": {
    "CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS": "1"
  }
}
```

### 相关 Settings

| 字段 | 作用 | 默认值 |
|------|------|--------|
| `teammateMode` | 显示模式 | `"in-process"` |
| `teammateDefaultModel` | Teammate 默认模型 | `null`（继承 Lead） |
| `CLAUDE_CODE_TEAM_NAME` | 团队名称 | — |

### CLI 启动

```bash
# 启用 + tmux 模式
CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS=1 claude --teammate-mode tmux

# 在 tmux 中启动（推荐）
tmux new -s dev
CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS=1 claude
```

---

## 五、使用方式

### 通过 Prompt 创建团队

直接在对话中描述团队结构：

```
创建一个 agent team 来实现用户认证功能：

1. **Frontend Engineer** — 实现登录表单和 OAuth UI
2. **Backend Engineer** — 实现 auth API endpoints 和 JWT
3. **Test Engineer** — 为前后端写集成测试

三人并行开发，通过共享任务列表协调数据契约。
```

Claude（Lead）会：
1. 创建共享任务列表
2. 生成 3 个 Teammate
3. 分配初始任务
4. 监控进度、协调冲突

### 通过 SendMessage 通信

Teammates 之间可以直接发消息：

```javascript
SendMessage({
  to: "backend-engineer",
  summary: "data contract",
  message: "Auth API response format: {token, refreshToken, expiresIn}"
})
```

---

## 六、完整示例：Time Orchestration

本仓库的 `agent-teams/` 目录包含一个完整示例——用 Agent Teams 构建 Command → Agent → Skill 流水线：

### 团队结构

```
Lead: "创建 time orchestration workflow"
  │
  ├─ Teammate 1: Command Architect
  │   └─ 创建 agent-teams/.claude/commands/time-orchestrator.md
  │
  ├─ Teammate 2: Agent Engineer
  │   ├─ 创建 agent-teams/.claude/agents/time-agent.md
  │   └─ 创建 agent-teams/.claude/skills/time-fetcher/SKILL.md
  │
  └─ Teammate 3: Skill Designer
      ├─ 创建 agent-teams/.claude/skills/time-svg-creator/SKILL.md
      ├─ 创建 agent-teams/.claude/skills/time-svg-creator/reference.md
      └─ 创建 agent-teams/.claude/skills/time-svg-creator/examples.md
```

### 协调数据契约

```
Shared Task List:
  ✓ Agree on data contract: {time, timezone, formatted}
  ✓ Command uses Agent tool (not bash)
  ✓ Agent preloads time-fetcher skill
  ✓ Skill reads time from context (no re-fetch)
  ✓ All files inside agent-teams/.claude/
```

### 结果

```bash
cd agent-teams && claude
/time-orchestrator
# → Command 调 Agent → Agent 用 Skill 取时间 → Skill 生成 SVG
# → agent-teams/output/dubai-time.svg
```

---

## 七、Agent Teams vs Dynamic Workflows 的选型

```
你需要的是...
│
├─ 确定性编排（脚本控制每一步）？
│   └─→ Dynamic Workflows（agent()/parallel()/pipeline()）
│
├─ 自主协作（Teammates 自行决策如何完成）？
│   └─→ Agent Teams
│
├─ 轻量批量处理（同一操作 × N 个文件）？
│   └─→ Dynamic Workflows + pipeline
│
├─ 重开发（每人写不同模块的代码）？
│   └─→ Agent Teams（每人完整上下文 + 文件访问）
│
├─ 需要跨 item 验证（对抗检查）？
│   └─→ Dynamic Workflows（parallel + verify stage）
│
└─ 需要长时间持续协作（不是一次性任务）？
    └─→ Agent Teams（持续存在直到完成）
```

| 维度 | Agent Teams | Dynamic Workflows |
|------|-------------|-------------------|
| 控制方式 | 声明意图，Teammates 自主执行 | 脚本精确控制每一步 |
| 适合任务类型 | 开发/构建/创造 | 分析/审查/验证 |
| 通信方式 | 任务列表 + 消息 | 函数返回值 |
| 可预测性 | 较低（自主决策） | 高（脚本确定性） |
| 上下文 | 完整（每人独立满窗口） | 受限（agent prompt） |
| 状态 | Beta | 稳定 |

---

## 八、相关 Hook 事件

Agent Teams 有 3 个专属 Hook 事件：

| Hook | 触发时机 | 用途 |
|------|----------|------|
| **TeammateIdle** | Teammate 完成当前任务，等待新任务 | 分配下一个任务 / 决定是否结束 |
| **TaskCreated** | 通过 TaskCreate 工具创建新任务 | 审计 / 通知 |
| **TaskCompleted** | 后台任务完成 | 通知 Lead / 触发下一步 |

### Hook 决策控制

```json
// TeammateIdle hook 可以停止 teammate
{
  "continue": false,
  "stopReason": "All tasks completed"
}

// TaskCreated hook 可以阻止任务创建
// 退出码 2 → 阻止创建，stderr 反馈给模型
```

---

## 九、前置条件

| 需求 | 说明 |
|------|------|
| 环境变量 | `CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS=1` |
| tmux（推荐） | `brew install tmux`（分屏可视化） |
| iTerm2（macOS 推荐） | 原生分屏支持 |
| 足够的 token 额度 | 每个 Teammate 是独立计费的完整会话 |

---

## 十、Agent Teams 在整体架构中的位置

```
┌─────────────────────────────────────────────────────────────┐
│  多代理协作层                                                 │
│                                                             │
│  ┌────────────────────────┐  ┌────────────────────────────┐ │
│  │   Agent Teams          │  │   Dynamic Workflows         │ │
│  │   自主协作团队          │  │   确定性编排脚本             │ │
│  │   (完整上下文×N)        │  │   (轻量agent()×N)          │ │
│  │                        │  │                            │ │
│  │  适合: 开发/构建        │  │  适合: 分析/验证            │ │
│  └────────────────────────┘  └────────────────────────────┘ │
│                                                             │
│  两者底层都使用：                                             │
│  ├─ Agents (执行者)                                         │
│  ├─ Skills (知识)                                           │
│  ├─ MCP/LSP (工具)                                          │
│  ├─ Hooks (监控: TeammateIdle, TaskCreated, TaskCompleted)   │
│  └─ Settings (权限/配置)                                     │
└─────────────────────────────────────────────────────────────┘
```

Agent Teams 和 Dynamic Workflows 是并列的两种多代理模式：
- **Workflows** = 导演精确控制每个演员的动作（确定性）
- **Teams** = 导演只说目标，演员自行配合完成（自主性）

---

## 十一、Agent Teams 设计最佳实践

| 实践 | 原因 |
|------|------|
| 明确数据契约后再开始并行 | 避免 Teammates 产出不兼容的接口 |
| 用共享任务列表而非长消息通信 | 任务列表是结构化的、可追踪的 |
| 每个 Teammate 负责一个清晰模块 | 减少文件冲突 |
| tmux/iTerm2 模式用于调试 | 实时看每人在做什么 |
| in-process 模式用于生产 | 稳定性更高 |
| 不超过 3-5 个 Teammates | 协调成本随人数指数增长 |
| 简单任务不要用 Teams | 用 Subagent 或 Workflow 更高效 |
| 设 `teammateDefaultModel` 控制成本 | 不是每个 Teammate 都需要 Opus |
| 文件分区避免冲突 | 各 Teammate 写不同目录 |

---

## 十二、限制与注意事项

| 限制 | 说明 |
|------|------|
| **实验性** | 需要环境变量启用，API 可能变化 |
| **成本高** | 每个 Teammate 是独立完整会话，N 个 Teammate ≈ N 倍成本 |
| **文件冲突** | 多 Teammates 可能写同一文件——需要明确分工 |
| **通信延迟** | 任务列表不是实时同步——Teammates 可能基于过时信息决策 |
| **调试困难** | in-process 模式下 Teammates 的详细输出不易看到 |
| **上限不明** | 无官方文档说明最大 Teammate 数量 |
