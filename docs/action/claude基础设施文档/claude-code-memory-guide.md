# Claude Code Memory 系统完整指南

## 一、什么是 Memory 系统

Memory（记忆）= **Claude Code 的持久化上下文体系**。它让 Claude 能跨会话保持对项目、用户和代码约定的理解，而不是每次对话都从零开始。

> Memory 是"Claude 的长期记忆"——CLAUDE.md 是你写给它的简历，auto memory 是它自己记的笔记，agent memory 是每个代理私有的经验本。

Memory 系统不是单一机制，而是**5 种不同的记忆层**协同工作：

| 记忆层 | 谁写的 | 谁读的 | 存储位置 | 持久化 |
|--------|--------|--------|----------|:------:|
| **CLAUDE.md** | 你（手动） | 主 Claude + 所有代理 | 项目目录 / `~` | ✓ |
| **Rules** | 你（手动） | 主 Claude（路径匹配时） | `.claude/rules/` | ✓ |
| **Auto Memory** | 主 Claude（自动） | 主 Claude | `~/.claude/projects/<project>/memory/` | ✓ |
| **`/memory` 命令** | 你（通过编辑器） | 主 Claude | 同 auto memory 目录 | ✓ |
| **Agent Memory** | 代理自己 | 该代理自己 | `.claude/agent-memory/<agent>/` 或 `~/.claude/agent-memory/<agent>/` | ✓ |

**关键理解**：这 5 层互补而非替代——它们在不同时机、为不同对象、存储不同类型的知识。

---

## 二、Memory 解决的问题

| 问题 | 无 Memory | 有 Memory |
|------|-----------|-----------|
| 每次都要解释项目背景 | "我们项目用 React + FastAPI..." 重复 100 次 | CLAUDE.md 一次写好，永久生效 |
| Claude 忘记你的偏好 | "不要用 var，用 const" 每次都要说 | auto memory 自动记住 feedback |
| 代理没有经验积累 | code-reviewer 每次审查都没有项目历史 | agent memory 跨会话积累模式 |
| 大项目上下文溢出 | 500 行全局规则全塞进去 | Rules 按路径懒加载，CLAUDE.md < 200 行 |
| 团队约定不统一 | 新人不知道代码风格 | CLAUDE.md + Rules 提交到 git，自动应用 |

---

## 三、第一层：CLAUDE.md（项目记忆）

### 核心概念

CLAUDE.md 是**你写给 Claude 的项目简报**——告诉它"这个项目是什么、怎么工作、有什么约定"。

### 文件位置与加载规则

| 位置 | 加载时机 | 作用域 | 版本控制 |
|------|----------|--------|:--------:|
| `~/CLAUDE.md` | 所有会话启动 | 全局（所有项目） | ✗ |
| `<project>/CLAUDE.md` | 当前项目会话启动 | 项目级 | ✓ |
| `<project>/subdir/CLAUDE.md` | 触碰该子目录文件时 | 子目录级 | ✓ |
| `<project>/CLAUDE.local.md` | 当前项目会话启动 | 个人（git-ignored） | ✗ |

### 加载机制：祖先加载 + 后代懒加载

```
Monorepo 示例：

/mymonorepo/
├── CLAUDE.md              ← 根级（所有会话启动时加载）
├── frontend/
│   └── CLAUDE.md          ← 懒加载（触碰 frontend/ 文件时）
├── backend/
│   └── CLAUDE.md          ← 懒加载（触碰 backend/ 文件时）
└── api/
    └── CLAUDE.md          ← 懒加载（触碰 api/ 文件时）
```

**两种加载方向**：

| 方向 | 机制 | 行为 |
|------|------|------|
| **向上（祖先）** | 从 CWD 向根目录遍历 | 所有祖先目录的 CLAUDE.md 在启动时立即加载 |
| **向下（后代）** | 懒加载 | 子目录的 CLAUDE.md 仅在 Claude 读写该子目录文件时加载 |
| **平级（兄弟）** | 永不加载 | 在 `frontend/` 工作时，不会加载 `backend/CLAUDE.md` |

### 最佳实践

| 实践 | 原因 |
|------|------|
| 保持 < 200 行 | 太长 Claude 遵守率下降 |
| 写"是什么"而非"怎么做" | 具体操作步骤放 Skill |
| 根 CLAUDE.md 放全局约定 | 所有子目录都能继承 |
| 子目录 CLAUDE.md 放领域知识 | 不相关时不占上下文 |
| 避免重复 Rules 的内容 | Rules 已覆盖的不要再写 |

---

## 四、第二层：Rules（条件记忆）

Rules 在本系列的 [claude-code-rules-guide.md](claude-code-rules-guide.md) 中已详细覆盖。

**与 CLAUDE.md 的关系**：

```
CLAUDE.md：    "我们项目用 TypeScript + React + FastAPI"      ← 总纲
Rules：        "编辑 .tsx 文件时用函数式组件 + hooks"           ← 具体规则
```

CLAUDE.md 是"项目是什么"，Rules 是"某类文件怎么写"。

---

## 五、第三层：Auto Memory（自动记忆）

### 核心概念

Auto Memory 是 **Claude 自己维护的笔记本**——它在对话过程中自动发现值得记住的信息（你的偏好、反馈、项目细节），写入持久化文件，下次会话自动加载。

### 存储位置

```
~/.claude/projects/<path-encoded-project-name>/memory/
├── MEMORY.md                      ← 记忆索引（前 200 行每次加载）
├── user_role.md                   ← 用户信息类记忆
├── feedback_testing.md            ← 反馈类记忆
├── project_deadline.md            ← 项目类记忆
└── reference_linear.md            ← 参考类记忆
```

项目路径经过编码作为目录名：
- `/Users/you/myproject` → `~/.claude/projects/-Users-you-myproject/memory/`

### 记忆文件格式

每个记忆文件使用 YAML frontmatter：

```markdown
---
name: feedback-lcp-audit-depth
description: LCP审计时必须追踪缓存/hook实现，不能仅凭表面模式判定
metadata:
  type: feedback
---

LCP 审计中遇到"条件渲染 Loading"模式时，不能仅看 state === initialValue 就判定为阻塞。
必须追踪 state 初始化的实际路径。

**Why:** 项目中 useStateWithLocalStorage 有同步直读逻辑，回访用户不会触发 Loading。

**How to apply:** 每个"阻塞渲染"问题登记前，必须读 hook 实现确认实际路径。
```

### 四种记忆类型

| 类型 | 触发场景 | 内容 | 示例 |
|------|----------|------|------|
| **user** | 了解到用户角色/偏好时 | 角色、知识背景、偏好 | "用户是前端工程师，熟悉 React 不熟悉 Python" |
| **feedback** | 用户纠正 Claude 或确认做法时 | 行为指导 | "不要 mock 数据库，用真实连接测试" |
| **project** | 了解到项目进度/决策时 | 项目状态、截止日期 | "3 月 5 日起冻结非关键 PR" |
| **reference** | 了解到外部资源位置时 | 系统/工具的指针 | "Bug 追踪在 Linear 的 INGEST 项目" |

### 自动触发条件

Claude 在以下场景自动写入记忆：

| 场景 | 记忆类型 | 示例 |
|------|----------|------|
| 用户说"我是..." | user | "我是数据科学家，在调查日志系统" |
| 用户说"不要这样做" / "别再..." | feedback | "不要在 response 里加 trailing comma" |
| 用户确认非显然的做法有效 | feedback | "对，单个大 PR 比拆分好" |
| 用户说"我们在做..." / "deadline 是..." | project | "auth 重构是合规要求驱动的" |
| 用户说"去 Linear 看..." / "Grafana 在..." | reference | "pipeline bug 追踪在 Linear INGEST 项目" |

### 什么不该存在 auto memory 中

- 代码模式/架构/文件结构 — 直接读代码就行
- Git 历史 — `git log` 是权威来源
- 调试解决方案 — 修复在代码里，commit message 有上下文
- CLAUDE.md 已记录的内容 — 避免重复
- 临时任务细节 — 用 TodoWrite 追踪

### MEMORY.md 索引

`MEMORY.md` 是记忆的目录文件，每行一个条目指向具体记忆文件：

```markdown
- [LCP审计深度追踪](feedback_lcp_audit_depth.md) — 审计阻塞问题前必须追踪hook/缓存实现
- [用户角色](user_role.md) — 前端工程师，专注性能优化
```

**关键限制**：只有前 200 行会被加载到会话上下文中。超过 200 行的内容会被截断。

---

## 六、第四层：/memory 命令（手动编辑记忆）

```bash
# 在对话中输入
/memory
```

打开编辑器让你直接编辑 auto memory 文件——适合批量整理、删除过时记忆、重新组织。

与 auto memory 使用同一个存储位置，只是提供了手动编辑入口。

---

## 七、第五层：Agent Memory（代理记忆）

### 核心概念

Agent Memory 让子代理拥有**独立于主对话的私有记忆**——每次代理启动时加载自己的经验，结束时更新。

### 开启方式

Agent frontmatter 添加 `memory` 字段：

```yaml
---
name: weather-agent
memory: project        ← user / project / local
---
```

### 三种作用域

| 作用域 | 存储位置 | 版本控制 | 共享 | 适用场景 |
|--------|----------|:--------:|:----:|----------|
| **user** | `~/.claude/agent-memory/<agent>/` | ✗ | ✗ | 跨项目知识（推荐默认） |
| **project** | `.claude/agent-memory/<agent>/` | ✓ | ✓ | 项目特定知识，团队共享 |
| **local** | `.claude/agent-memory-local/<agent>/` | ✗ | ✗ | 项目特定，个人私有 |

### 工作机制

```
Agent 启动
  │
  ├─ 1. 读取 MEMORY.md 前 200 行 → 注入系统提示
  ├─ 2. Read/Write/Edit 工具自动启用（管理记忆用）
  │
  ▼ Agent 执行任务...
  │
  ├─ 3. Agent 可随时读写记忆目录中的文件
  ├─ 4. Agent 更新 MEMORY.md 索引
  │
  ▼ Agent 完成
  │
  └─ 记忆持久化 → 下次启动时加载
```

### 本仓库示例

```
.claude/agent-memory/weather-agent/
├── MEMORY.md            ← "API 配置 + 历史温度记录表"
└── readings.md          ← "详细温度历史数据"
```

weather-agent 每次获取温度后更新 readings.md——下次可以说"比昨天高了 2°C"。

### Agent Memory vs Auto Memory

| | Auto Memory | Agent Memory |
|---|---|---|
| 谁写 | 主 Claude 自动 | 代理自己 |
| 谁读 | 主 Claude | 该代理独有 |
| 存储粒度 | 按项目（所有代理共享） | 按代理（每个代理独立） |
| 内容类型 | 用户偏好、项目状态 | 代理执行经验、模式积累 |
| 隔离性 | 主对话可见 | 对其他代理和主对话不可见 |

---

## 八、五层记忆的加载时间线

```
会话启动
│
├─→ CLAUDE.md 加载（祖先路径所有 CLAUDE.md）
├─→ 全局 Rules 加载（无 paths: frontmatter 的）
├─→ Auto Memory MEMORY.md 前 200 行加载
│
▼ 会话进行中...
│
├─ Claude 触碰 frontend/App.tsx
│   ├─→ frontend/CLAUDE.md 懒加载
│   └─→ .claude/rules/frontend.md 匹配加载
│
├─ Claude 调用 Agent(weather-agent)
│   └─→ Agent Memory MEMORY.md 加载到代理上下文
│
├─ Claude 收到用户反馈 "不要这样做"
│   └─→ 写入 auto memory（feedback 类型）
│
└─ Agent 完成任务，更新 agent memory
```

---

## 九、Memory 层级选择决策树

```
这个知识应该存在哪？
│
├─ 所有人所有会话都需要知道？
│   └─→ CLAUDE.md（项目根级）
│
├─ 只在编辑特定文件时需要？
│   └─→ .claude/rules/（paths: 匹配）
│
├─ 只在特定子目录工作时需要？
│   └─→ 子目录 CLAUDE.md（懒加载）
│
├─ 是用户偏好/反馈/项目状态？
│   └─→ Auto Memory（Claude 自动管理）
│
├─ 是特定代理的执行经验？
│   └─→ Agent Memory（memory: user/project/local）
│
└─ 个人偏好，不想提交到 git？
    └─→ CLAUDE.local.md 或 auto memory
```

---

## 十、Auto Memory 的读写生命周期

### 写入时机

| 触发 | 示例 | 记忆类型 |
|------|------|----------|
| 用户明确说"记住这个" | "记住我喜欢 tabs 不是 spaces" | feedback |
| 用户纠正 Claude | "不对，不要用 var" | feedback |
| 用户确认非显然做法 | "对，就这样一个大 PR" | feedback |
| 了解用户角色 | "我是后端开发，第一次碰 React" | user |
| 了解项目进度 | "周四之后冻结 PR" | project |
| 了解外部系统 | "bug 在 Linear INGEST 项目追踪" | reference |

### 读取时机

| 时机 | 行为 |
|------|------|
| 每次会话启动 | 加载 MEMORY.md 前 200 行 |
| 用户说"你还记得..." | 读取相关记忆文件 |
| 决策时检查是否有相关 feedback | 自动参考 |

### 遗忘/更新

| 操作 | 方式 |
|------|------|
| 用户说"忘掉这个" | 删除对应记忆文件 |
| 记忆过时 | Claude 发现现状不符时主动更新 |
| 手动整理 | `/memory` 命令打开编辑器 |

---

## 十一、Memory 设计最佳实践

| 实践 | 原因 |
|------|------|
| CLAUDE.md < 200 行 | 超出后遵守率显著下降 |
| 不在 CLAUDE.md 中重复 Rules 的内容 | 重复 = 浪费上下文 |
| 用子目录 CLAUDE.md 做领域隔离 | 后端知识不应影响前端工作 |
| Agent memory 选 `project` 给团队共享 | 审查模式、API 约定等全员受益 |
| Agent memory 选 `user` 给个人积累 | 跨项目的通用经验 |
| 不手动写 auto memory 文件 | 让 Claude 按格式自己管理 |
| MEMORY.md 每行 < 150 字符 | 索引保持简洁可扫描 |
| feedback 记忆写明 Why + How to apply | 让 Claude 能在边界情况下判断 |
| 定期 `/memory` 清理过时记忆 | 过时记忆比没有记忆更有害 |

---

## 十二、Memory 在整体架构中的位置

```
┌─────────────────────────────────────────────────────────────────────┐
│                    持久化记忆层（Memory 系统）                         │
│                                                                     │
│  ┌──────────────┐ ┌──────────┐ ┌────────────┐ ┌──────────────────┐ │
│  │  CLAUDE.md   │ │  Rules   │ │Auto Memory │ │  Agent Memory    │ │
│  │  (你写的)    │ │ (你写的) │ │(Claude写的)│ │  (代理写的)      │ │
│  │  项目级      │ │ 路径级   │ │ 用户+项目级│ │  代理级          │ │
│  └──────┬───────┘ └─────┬────┘ └─────┬──────┘ └────────┬─────────┘ │
│         │               │            │                  │           │
│         ▼               ▼            ▼                  ▼           │
│  ┌────────────────────────────────────────────────────────────────┐ │
│  │              加载到 Claude 上下文窗口                             │ │
│  │  启动时: CLAUDE.md + 全局 Rules + Auto Memory MEMORY.md         │ │
│  │  按需时: 子目录 CLAUDE.md + 路径 Rules                          │ │
│  │  代理内: Agent Memory MEMORY.md                                 │ │
│  └────────────────────────────────────────────────────────────────┘ │
├─────────────────────────────────────────────────────────────────────┤
│  执行链路: Command → Agent → Skill                                   │
├─────────────────────────────────────────────────────────────────────┤
│  工具层: MCP Servers │ LSP Servers                                   │
├─────────────────────────────────────────────────────────────────────┤
│  生命周期层: Hooks                                                   │
└─────────────────────────────────────────────────────────────────────┘
```

Memory 是最上层——它定义了 Claude"知道什么"，而下面各层定义了 Claude"能做什么"。

---

## 十三、完整示例：一个项目的 Memory 全景

```
/myproject/
├── CLAUDE.md                              ← "我们用 React 18 + FastAPI + PostgreSQL"
├── CLAUDE.local.md                        ← "我个人偏好 vim keybindings"
├── frontend/
│   └── CLAUDE.md                          ← "组件用函数式，状态管理用 Zustand"
├── backend/
│   └── CLAUDE.md                          ← "路由用 RESTful，测试用 pytest"
├── .claude/
│   ├── rules/
│   │   ├── testing.md                     ← paths: ["**/*.test.*"]
│   │   └── frontend.md                    ← paths: ["frontend/**"]
│   ├── agent-memory/
│   │   └── code-reviewer/                 ← project scope agent memory
│   │       ├── MEMORY.md                  ← "常见问题模式索引"
│   │       └── patterns.md                ← "发现的反模式积累"
│   └── settings.json
└── (不在项目内)
    ~/.claude/projects/-Users-you-myproject/memory/
    ├── MEMORY.md                          ← auto memory 索引
    ├── user_role.md                       ← "全栈工程师，偏后端"
    ├── feedback_no_any.md                 ← "禁止使用 TypeScript any"
    └── project_auth_rewrite.md            ← "auth 重写是合规驱动的"
```

**当你在 frontend/ 工作时，Claude 脑中的记忆组合**：
1. `/myproject/CLAUDE.md`（祖先，启动时加载）
2. `frontend/CLAUDE.md`（当前目录，启动时加载）
3. `.claude/rules/frontend.md`（路径匹配，自动加载）
4. Auto memory MEMORY.md 前 200 行（启动时加载）
5. 如果调用 code-reviewer agent → 加载其 agent memory

共同构成了 Claude 在这次交互中的完整"认知"。
