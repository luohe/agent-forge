# Claude Code Commands 完整指南

## 一、什么是 Command

Command（命令）= **用户触发的入口点**。用户在对话中输入 `/command-name` 时激活，Claude 按命令文件中的指令执行流程。

**与 Agent 的本质区别**：

| | Command | Agent |
|---|---------|-------|
| 触发方式 | 用户显式输入 `/name` | 被 Command/Agent 调用，或 PROACTIVELY 自动触发 |
| 运行位置 | 主对话上下文内 | 独立上下文窗口 |
| 角色定位 | 编排者（Orchestrator） | 执行者（Worker） |
| 典型行为 | 收集输入 → 分派代理 → 汇总结果 | 执行具体任务 → 返回数据 |

一句话：**Command 是编排层，Agent 是执行层**。

---

## 二、文件位置与发现机制

```
.claude/commands/
├── time-command.md                         ← 顶层命令 → /time-command
├── weather-orchestrator.md                 ← 顶层命令 → /weather-orchestrator
└── workflows/                              ← 子目录分组
    ├── agent-collections.md                ← → /workflows:agent-collections
    ├── development-workflows.md            ← → /workflows:development-workflows
    ├── skill-collections.md                ← → /workflows:skill-collections
    └── best-practice/                      ← 嵌套子目录
        ├── workflow-claude-commands.md      ← → /workflows:best-practice:workflow-claude-commands
        ├── workflow-claude-settings.md
        ├── workflow-claude-skills.md
        ├── workflow-claude-subagents.md
        └── workflow-concepts.md
```

**命名规则**：
- 文件名（去掉 `.md`）= 命令名
- 子目录用 `:` 分隔作为命名空间：`workflows/best-practice/x.md` → `/workflows:best-practice:x`

---

## 三、Frontmatter 字段总览

| 字段 | 类型 | 必填 | 作用 |
|------|------|:----:|------|
| **description** | `string` | 是 | 命令说明，显示在 `/` 自动补全菜单中 |
| **model** | `string` | 否 | 执行命令时使用的模型 |
| **allowed-tools** | `string[]` | 否 | 命令可用的工具白名单 |
| **argument-hint** | `string` | 否 | 自动补全时显示的参数提示，如 `[issue-number]` |

相比 Agent 的 14+ 个字段，Command 的 frontmatter **极为精简**——因为它是编排层，复杂逻辑委托给 Agent。

---

## 四、参数传递机制

```yaml
argument-hint: [number of versions to check, default 10]
```

用户输入 `/workflow-claude-subagents 20` 时，`20` 作为 `$ARGUMENTS` 变量注入命令 body：

```markdown
**Versions to check:** `$ARGUMENTS` (default: 10 if empty or not a number)
```

---

## 五、三种 Command 类型

### 类型 A：直接执行型（简单）

```yaml
---
description: Display the current time in Pakistan Standard Time (PKT, UTC+5)
---
```

- 无 Agent 调用，Command 自己用 Bash 执行
- 适合：单步、无需编排的简单任务

### 类型 B：Agent 编排型（中等）

```yaml
---
description: Fetch Dubai weather and create an SVG weather card
model: haiku
allowed-tools: [AskUserQuestion, Agent, Skill]
---
```

- 收集用户输入 → 调用 Agent → 调用 Skill
- Command 自身用 haiku（便宜），重活委托给 Agent
- 适合：多步流程、需要用户交互

### 类型 C：Workflow 编排型（复杂）

```yaml
---
description: Track Claude Code subagents report changes and find what needs updating
argument-hint: [number of versions to check, default 10]
---
```

- 多阶段流水线（Phase 0 → 1 → 2 → 3 → 4）
- 调用专属研究 Agent → 等待结果 → 比对旧数据 → 生成报告 → 询问执行
- 适合：定期检测、批量更新、需审批的变更

---

## 六、Workflow Command 标准模板

本仓库的 workflow commands 遵循统一阶段模式：

```
Phase 0: Read Current State
  └─ 读取本地现有数据/表格/changelog

Phase 1: Launch Research Agent
  └─ 派出 Agent 抓取外部数据源

Phase 2: Compare & Report
  └─ 等待 Agent → 比对新旧差异 → 生成报告

Phase 2.5: Append to Changelog (MANDATORY)
  └─ 追加记录到 changelog（不可跳过）

Phase 2.6: Update Badge (MANDATORY)
  └─ 更新 README 上的时间戳徽章

Phase 3: Execute (User-Gated)
  └─ 询问用户：执行全部 / 选择执行 / 跳过
```

---

## 七、Command Body 结构

```markdown
---
(frontmatter)
---

# Command Name              ← 标题
## 概述/数据源               ← 定义操作对象
## Table Format             ← 定义输出格式规范
## Phase N: ...             ← 分阶段流程
## Critical Rules           ← 不可违反的硬约束
```

关键设计原则：

| 原则 | 做法 |
|------|------|
| **Never guess** | 只使用 Agent 返回的数据，不自行推测 |
| **Don't auto-execute** | 先展示报告，等用户审批 |
| **Always append changelog** | 强制追加记录，不可跳过或覆盖 |
| **Compare with previous** | 标记 NEW / RECURRING / RESOLVED |

---

## 八、Command 与 Agent 的协作关系

```
┌─────────────────────────────────────────────────────────────┐
│                    Commands (编排层)                         │
├─────────────────────────────────────────────────────────────┤
│  /weather-orchestrator                                      │
│     └─ Agent: weather-agent                                 │
│  /workflows:development-workflows                           │
│     └─ Agent: development-workflows-research-agent          │
│  /workflows:best-practice:workflow-claude-subagents          │
│     └─ Agent: workflow-claude-subagents-agent                │
│  /workflows:best-practice:workflow-claude-settings           │
│     └─ Agent: workflow-claude-settings-agent                 │
│  /workflows:best-practice:workflow-claude-skills             │
│     └─ Agent: workflow-claude-skills-agent                   │
│  /workflows:best-practice:workflow-claude-commands           │
│     └─ Agent: workflow-claude-commands-agent                 │
│  /workflows:best-practice:workflow-concepts                  │
│     └─ Agent: workflow-concepts-agent                        │
│  /workflows:agent-collections                               │
│     └─ Agent: development-workflows-research-agent (复用)    │
│  /workflows:skill-collections                               │
│     └─ Agent: development-workflows-research-agent (复用)    │
│  /time-command                                              │
│     └─ (无 Agent，直接 Bash 执行)                            │
└─────────────────────────────────────────────────────────────┘
```

---

## 九、Command 设计最佳实践

| 实践 | 原因 |
|------|------|
| Command 用 haiku，Agent 用 sonnet/opus | 编排逻辑简单不需要强模型，省成本 |
| 先报告再执行（User-Gated） | 防止自动化批量修改出错 |
| 强制 changelog 追加 | 审计追踪，知道每次运行改了什么 |
| 标记 NEW/RECURRING/RESOLVED | 区分首次发现 vs 历史遗留 vs 已解决 |
| 单 Agent 处理多 repo | 减少 Agent 数量，利用并行子请求 |
| `$ARGUMENTS` 参数化 | 同一命令支持不同粒度的执行 |
| 子目录做命名空间 | `/` 菜单不会被 10 个命令平铺淹没 |
| MANDATORY 标记关键步骤 | 防止 Claude "聪明地"跳过它认为不重要的步骤 |
