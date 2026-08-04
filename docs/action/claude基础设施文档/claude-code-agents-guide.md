# Claude Code Agents 完整指南

## 一、什么是 Agent

Agent（子代理）= **带围栏的专职 Claude**。拥有独立上下文窗口，通过 frontmatter 约束其能力边界，完成任务后只返回结果，不污染主对话。

**核心价值**：通过约束创造可预测性——不是"多一个 Claude"，而是"少一些权限"。

---

## 二、Agent 解决的问题

| 问题 | 无 Agent | 有 Agent |
|------|----------|----------|
| 上下文溢出 | 所有任务挤在一个窗口 | 独立窗口，完成后释放 |
| 安全边界 | 通用 Claude 可调所有工具 | `allowedTools` 最小权限 |
| 成本控制 | 一律用最贵模型 | 简单 haiku，复杂 opus |
| 任务失控 | 无执行时间限制 | `maxTurns` 强制终止 |
| 领域知识 | 每次重新解释背景 | `skills` 预加载，一次配置永久生效 |
| 状态延续 | 每次从零开始 | `memory` 跨会话记忆 |

---

## 三、文件位置与发现机制

```
.claude/agents/
├── weather-agent.md                        ← 顶层代理
├── time-agent.md
├── presentation-vibe-coding.md
├── presentation-claude-code.md
├── presentation-claude-gemini.md
├── development-workflows-research-agent.md
└── workflows/                              ← 按功能分组（嵌套子目录）
    └── best-practice/
        ├── workflow-claude-commands-agent.md
        ├── workflow-claude-settings-agent.md
        ├── workflow-claude-skills-agent.md
        ├── workflow-claude-subagents-agent.md
        └── workflow-concepts-agent.md
```

启动时扫描 `.claude/agents/` 下所有 `.md` 文件（含子目录），解析 YAML frontmatter 注册为可用代理。目录嵌套是组织约定，不影响注册。

---

## 四、Frontmatter 字段总览

| 字段 | 类型 | 必填 | 作用 |
|------|------|:----:|------|
| **name** | `string` | 是 | 代理标识符，`subagent_type: "name"` 调用 |
| **description** | `string` | 是 | 何时触发。含 `PROACTIVELY` 则自动路由 |
| **model** | `string` | 否 | `haiku` / `sonnet` / `opus` / `inherit`（默认继承） |
| **allowedTools** | `string[]` | 否 | 工具白名单（省略则继承全部） |
| **disallowedTools** | `string[]` | 否 | 工具黑名单，从继承列表中移除 |
| **maxTurns** | `number` | 否 | 最大对话轮次，防无限循环 |
| **permissionMode** | `string` | 否 | `acceptEdits` / `plan` / `bypassPermissions` |
| **skills** | `string[]` | 否 | 预加载技能列表（agent skill 模式） |
| **memory** | `string` | 否 | 持久记忆：`user` / `project` / `local` |
| **color** | `string` | 否 | CLI 输出颜色标识 |
| **hooks** | `object` | 否 | 代理级生命周期钩子 |
| **mcpServers** | `string[]` | 否 | 可用 MCP 服务器 |
| **background** | `boolean` | 否 | `true` = 始终后台运行 |
| **effort** | `string` | 否 | 推理努力：`low` / `medium` / `high` / `max` |
| **isolation** | `string` | 否 | `"worktree"` = 临时 git worktree 中运行 |

---

## 五、Agent 调用方式

```javascript
Agent(
  subagent_type: "weather-agent",     // frontmatter 的 name
  description: "Fetch Dubai weather", // 简短描述
  prompt: "...",                       // 任务指令
  model: "haiku"                      // 可选，覆盖 agent 定义的 model
)
```

两种触发模式：

| 模式 | description 写法 | 行为 |
|------|------------------|------|
| **主动** | 含 `PROACTIVELY` | Claude 主循环每次提问自动评估是否匹配 |
| **被动** | 普通描述 | 仅被 Command / 其他 Agent 显式调用 |

---

## 六、三层架构模式

```
Command（编排层）→ Agent（执行层）→ Skill（能力层）
```

| 层 | 职责 | 不做什么 | 对应 | 示例 |
|----|------|----------|------|------|
| Command | 编排流程、收集输入 | 不做具体执行 | Controller | `/weather-orchestrator` |
| Agent | 执行策略、决策分支 | 不做原始 IO | Service | `weather-agent` |
| Skill | 原子操作、API 调用 | 不做决策 | Repository | `weather-fetcher` |

好处：**可独立替换**。改 API → 只改 Skill。改流程 → 只改 Command。改策略 → 只改 Agent。

---

## 七、完整示例：天气代理调用链路

```
用户: /weather-orchestrator
      │
      ▼
┌──────────────────────────────────────┐
│  Command: weather-orchestrator       │
│  model: haiku (成本低)               │
│  tools: [AskUserQuestion, Agent, Skill] │
│                                      │
│  1. AskUserQuestion → 用户选 °C / °F │
│  2. Agent(weather-agent) → 获取温度  │
│  3. Skill(weather-svg-creator) → SVG │
└──────────────────────────────────────┘
      │
      │ Step 2
      ▼
┌──────────────────────────────────────┐
│  Agent: weather-agent                │
│  model: sonnet                       │
│  tools: [Read, Skill] ← 无网络工具   │
│  skills: [weather-fetcher] (预加载)  │
│  memory: project (跨会话)            │
│                                      │
│  1. Skill("weather-fetcher") → 温度  │
│  2. 更新 agent-memory 历史记录       │
│  3. 返回结果给 Command               │
└──────────────────────────────────────┘
      │
      │ Skill 调用
      ▼
┌──────────────────────────────────────┐
│  Skill: weather-fetcher              │
│  allowed-tools: [WebFetch(*)]        │
│  user-invocable: false               │
│                                      │
│  WebFetch(api.open-meteo.com/...)    │
│  → 返回: 38.5°C                     │
└──────────────────────────────────────┘
```

---

## 八、安全设计：纵深防御

```
攻击面          │ 防御层
───────────────┼──────────────────────────────
Agent prompt   │ allowedTools 无网络工具 → 硬性拒绝
injection      │
               │
Skill 指令篡改  │ WebFetch 只允许特定域名 → 无法外泄
               │
Agent 无限循环  │ maxTurns: 5 → 强制终止
               │
越权操作        │ permissionMode → 系统级拦截
```

每层不依赖上层的"诚实"——即使上游被绕过，本层仍能拦截。

---

## 九、三种典型 Agent 模式

### 模式 A：领域专家型（PROACTIVELY 触发）

```yaml
name: presentation-vibe-coding
description: PROACTIVELY use this agent whenever...
model: sonnet
color: magenta
skills:
  - presentation/vibe-to-agentic-framework
  - presentation/presentation-structure
  - presentation/presentation-styling
```

- 自动触发（PROACTIVELY）
- 多 skills 预加载 → 深度领域知识
- 适合：反复编辑的特定文件/模块

### 模式 B：受限执行者型（最小权限）

```yaml
name: weather-agent
model: sonnet
allowedTools: [Read, Skill]    # 刻意排除网络
skills: [weather-fetcher]
memory: project
maxTurns: 5
```

- 工具白名单极小 → 最小权限
- 通过 Skill 间接操作 → 安全隔离
- 适合：涉及外部 API / 敏感操作

### 模式 C：批量研究型（高自主度）

```yaml
name: development-workflows-research-agent
model: sonnet
maxTurns: 30
permissionMode: bypassPermissions
```

- 长时间运行，无权限弹窗
- body 中软约束 "read-only, do NOT modify"
- 适合：代码分析、文档漂移检测、数据采集

---

## 十、permissionMode 详解

| 值 | 行为 | 适用场景 |
|----|------|----------|
| *(未设置)* | 继承父级权限 | 一般代理 |
| `acceptEdits` | 文件编辑自动通过，其他仍需确认 | 已知安全的文件操作 |
| `plan` | 只能规划不能执行 | 方案设计阶段 |
| `bypassPermissions` | 跳过所有确认弹窗 | 纯研究型（配合 allowedTools 限制） |

---

## 十一、Agent Memory（跨会话状态）

```
.claude/agent-memory/<agent-name>/
├── MEMORY.md       ← 记忆索引（每次启动加载）
└── readings.md     ← 具体记忆文件
```

| memory 值 | 范围 | 适用场景 |
|-----------|------|----------|
| `user` | 绑定用户 | 偏好、角色 |
| `project` | 绑定项目 | 历史数据、项目状态 |
| `local` | 绑定机器 | 环境相关配置 |

效果：代理变成"有记忆的同事"——记得上次结果、用户偏好，下次对话能延续上下文。

---

## 十二、Agent Body 结构（system prompt）

Frontmatter 下方是代理的行为合约，推荐结构：

```markdown
---
(frontmatter)
---

# Agent Name                ← 角色声明
## Execution Contract       ← 不可违反的硬约束（禁止做什么）
## Your Task               ← 核心职责（一句话）
## Workflow                 ← 步骤化流程（Step 1/2/3）
## Requirements            ← 输出格式 / 质量要求
```

越具体越好。模糊指令 → 代理"创造性发挥" → 偏离意图。

---

## 十三、成本分层策略

```
haiku   → 简单/机械任务     (time-agent, maxTurns: 3)
sonnet  → 中等复杂度        (presentation, weather, research)
opus    → 高复杂度分析      (workflow drift 检测, 架构决策)
inherit → 继承调用方的模型  (默认值)
```

---

## 十四、Agent 设计最佳实践

| 实践 | 原因 |
|------|------|
| `PROACTIVELY` 仅用于高频匹配场景 | 每次用户提问都要评估，过多会影响性能 |
| `allowedTools` 最小化 | 安全硬边界，比 body 中的软约束可靠 |
| `maxTurns` 必须设置 | 防止代理无限循环空转 |
| 简单任务用 haiku | 不浪费 token |
| 研究型代理 + bypassPermissions + 只给读工具 | 速度快 + 安全（没有写工具就写不了） |
| body 中明确"禁止做什么" | Execution Contract 比正面指令更能约束行为 |
| 预加载 skills 而非让代理自己找 | 减少代理"摸索"阶段的 token 消耗 |
| Agent hooks 用独立音效 | 区分"谁在工作" |
