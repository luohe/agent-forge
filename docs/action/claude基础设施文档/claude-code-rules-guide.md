# Claude Code Rules 完整指南

## 一、什么是 Rule

Rule（规则）= **路径敏感的条件指令**。它是一种只在 Claude 触碰特定文件/路径时才加载的上下文指令，实现"懒加载"式的知识注入。

> Rule 是"路标"，不是"教材"也不是"员工"。它告诉 Claude"当你走到这条路时，遵守这些交规"。

| | Rule | Skill | Agent | CLAUDE.md |
|---|------|-------|-------|-----------|
| 本质 | 路径级约束/指令 | 知识包 | 执行者 | 全局上下文 |
| 加载时机 | 触碰匹配路径时 | 被调用/预加载时 | 被调用时 | 每次会话启动 |
| 作用范围 | 匹配的文件/目录 | 特定操作 | 独立窗口 | 全项目 |
| 是否有工具限制？ | 否 | 有 | 有 | 否 |
| 是否有 frontmatter？ | 有（`paths:`） | 有（多字段） | 有（多字段） | 否 |

---

## 二、Rule 解决的问题

| 问题 | 无 Rule | 有 Rule |
|------|---------|---------|
| CLAUDE.md 过长 | 所有规则塞进一个文件，超 200 行后遵守率下降 | 分散到多个 Rule 文件，按需加载 |
| 无关指令干扰 | 编辑前端时也加载后端测试规范 | `paths: ["frontend/**"]` 只在编辑前端时生效 |
| 规则不一致 | 同一类文件写法随会话漂移 | Rule 每次触碰该路径时自动注入，确保一致 |
| 新成员学习成本 | 需要读完所有文档才知道约定 | 自动应用，无需手动记忆 |
| 跨领域污染 | 演示文稿规则影响文档编写 | 各领域独立 Rule，互不干扰 |

---

## 三、两种 Rule 模式

### 模式 A：路径作用域 Rule（懒加载）

```yaml
---
paths:
  - "presentation/**"
---
```

- 只有当 Claude **读取、编辑或创建**匹配路径的文件时才加载
- 不匹配时完全不占上下文空间
- 适合：特定目录/文件类型的专属规则

### 模式 B：全局 Rule（无 frontmatter / 无 paths）

```markdown
# 没有 frontmatter 或没有 paths 字段的 Rule
直接写内容...
```

- **每次会话都加载**，行为等同于 CLAUDE.md 的扩展
- 适合：所有文件都应遵守的通用规范（但又不想塞进 CLAUDE.md）

### 两种模式对比

| | 路径作用域 Rule | 全局 Rule |
|---|---|---|
| 加载条件 | 触碰匹配路径时 | 每次会话 |
| frontmatter | 有 `paths:` 字段 | 无 frontmatter 或无 `paths:` |
| 上下文占用 | 按需（不匹配时为零） | 始终占用 |
| 适用场景 | 领域特定规则 | 全项目通用规范 |
| 示例 | `presentation.md`（只影响幻灯片） | 假设的 `code-style.md`（影响所有代码） |

---

## 四、文件位置与发现机制

```
.claude/rules/
├── markdown-docs.md      ← 路径作用域：paths: ["**/*.md"]
└── presentation.md       ← 路径作用域：paths: ["presentation/**"]
```

**发现规则**：

- 所有 `.claude/rules/*.md` 文件会被扫描
- 有 `paths:` frontmatter → 懒加载（仅匹配时注入）
- 无 `paths:` frontmatter → 全局加载（等同 CLAUDE.md 扩展）
- 不支持子目录嵌套（与 agents/commands/skills 不同）
- 文件名是组织约定，不影响功能

---

## 五、Frontmatter 字段

Rule 的 frontmatter 极为简洁，目前只有一个功能性字段：

| 字段 | 类型 | 必填 | 作用 |
|------|------|:----:|------|
| **paths** | `string[]` | 否 | glob 模式数组，匹配时加载该 Rule |

### paths 匹配语法

| 模式 | 含义 | 示例 |
|------|------|------|
| `**/*.md` | 所有目录下的 .md 文件 | 任何 markdown 文件 |
| `presentation/**` | presentation 目录下所有文件 | 幻灯片相关 |
| `src/components/**/*.tsx` | 组件目录下的 TSX 文件 | React 组件规范 |
| `backend/**` | 后端所有文件 | 后端约定 |
| `*.test.ts` | 根目录下测试文件 | 测试规范 |
| `**/*.test.{ts,tsx}` | 所有测试文件 | 测试规范（递归） |

---

## 六、Rule Body 结构

```markdown
---
paths:
  - "pattern/**"
---

# Rule Name              ← 标题（描述这组规则的领域）
## Section 1             ← 规则分类
- 具体规则条目
- 具体规则条目
## Section 2
- 具体规则条目
```

Rule body 就是纯粹的**指令文本**——没有"任务"、没有"步骤"、没有"预期输出"。它告诉 Claude "遵守什么"，而不是"做什么"。

---

## 七、本仓库 Rule 详解

### Rule 1：markdown-docs.md

```yaml
---
paths:
  - "**/*.md"
---
```

**触发条件**：Claude 触碰任何 `.md` 文件时加载

**规则内容**：

| 类别 | 规则 |
|------|------|
| 文档标准 | 一个文件一个主题、用相对链接、顶部含返回导航 |
| 目录约定 | best-practice/ → 最佳实践、reports/ → 报告、tips/ → 技巧 |
| 格式规范 | 用表格做结构化对比、不跳级标题、用 badge 图片保持视觉一致 |

**效果**：编辑任何 markdown 文件时，Claude 自动遵守文档规范，无需每次提醒。

### Rule 2：presentation.md

```yaml
---
paths:
  - "presentation/**"
---
```

**触发条件**：Claude 触碰 `presentation/` 目录下任何文件时加载

**规则内容**：

| 类别 | 规则 |
|------|------|
| 委派规则 | 不直接编辑幻灯片 HTML，必须路由到对应 Agent |
| 路由表 | vibe-coding → `presentation-vibe-coding` agent |
| | claude-gemini → `presentation-claude-gemini` agent |
| | claude-code → `presentation-claude-code` agent |
| 歧义处理 | 用户未指定哪个演示文稿时，先询问 |

**效果**：防止 Claude 主循环直接编辑复杂的演示文稿 HTML，强制委派给专属 Agent 处理。

---

## 八、Rule vs 其他知识注入机制的定位

```
知识加载时间线：

会话启动
  │
  ├─→ CLAUDE.md (始终加载)           "项目是什么"
  ├─→ 全局 Rule (始终加载)           "所有文件怎么写"
  │
  ▼ Claude 开始工作...
  │
  ├─ 触碰 presentation/index.html
  │   └─→ presentation.md Rule 加载  "幻灯片怎么改"
  │
  ├─ 触碰 docs/guide.md
  │   └─→ markdown-docs.md Rule 加载 "文档怎么写"
  │
  ├─ 调用 Agent(weather-agent)
  │   └─→ weather-fetcher Skill 预加载 "API 怎么调"
  │
  └─ 调用 Skill(weather-svg-creator)
      └─→ Skill 指令加载              "SVG 怎么生成"
```

**关键区别**：

| 维度 | CLAUDE.md | Rule | Skill |
|------|-----------|------|-------|
| 触发方式 | 自动（会话启动） | 自动（路径匹配） | 手动/预加载 |
| 控制粒度 | 项目级 | 路径/文件类型级 | 操作级 |
| 内容风格 | "我们项目的架构是..." | "编辑这类文件时要..." | "执行这个操作的步骤是..." |
| 长度 | < 200 行 | 精简（通常 10-30 行） | 不限 |
| 可附带文件 | 否 | 否 | 是 |

---

## 九、典型 Rule 使用场景

### 场景 1：代码规范（按语言/目录）

```yaml
---
paths:
  - "src/**/*.ts"
  - "src/**/*.tsx"
---

# TypeScript 规范
- 使用 strict mode
- 禁止 any 类型
- 组件使用函数式 + hooks
- 错误边界用 class component
```

### 场景 2：测试规范

```yaml
---
paths:
  - "**/*.test.ts"
  - "**/*.spec.ts"
---

# 测试规范
- 使用 describe/it 结构
- 每个 it 只测一个行为
- mock 外部依赖，不 mock 内部模块
- 命名：should + 动词 + 预期结果
```

### 场景 3：API 路由规范

```yaml
---
paths:
  - "backend/routes/**"
---

# 路由规范
- RESTful 命名，复数资源名
- 统一错误响应格式 { code, message, data }
- 所有路由必须有 input validation
- 日志格式：[METHOD] /path - status - duration
```

### 场景 4：委派规则（如 presentation.md）

```yaml
---
paths:
  - "special-area/**"
---

# 委派规则
不要直接编辑这个目录的文件。
使用 Agent(subagent_type="specialist-agent") 处理。
```

---

## 十、Rule 与 CLAUDE.md 的拆分策略

当 CLAUDE.md 接近 200 行上限时，按以下标准拆分为 Rule：

| 拆分标准 | 保留在 CLAUDE.md | 拆分为 Rule |
|----------|------------------|-------------|
| 作用范围 | 全项目通用 | 特定目录/文件类型 |
| 使用频率 | 每次会话都需要 | 偶尔编辑该类文件时 |
| 内容性质 | 架构概述、技术栈、团队约定 | 具体编码规范、格式要求 |
| 示例 | "我们用 React + FastAPI" | "React 组件必须用函数式写法" |

**拆分前（全在 CLAUDE.md）**：
```markdown
# CLAUDE.md (250 行 — 太长!)
## 项目概述 ...
## 前端规范 ...      ← 应拆分
## 后端规范 ...      ← 应拆分
## 测试规范 ...      ← 应拆分
## 文档规范 ...      ← 应拆分
## 架构决策 ...
```

**拆分后**：
```
CLAUDE.md (80 行)          ← 只留项目概述 + 架构决策
.claude/rules/
├── frontend.md            ← paths: ["frontend/**"]
├── backend.md             ← paths: ["backend/**"]
├── testing.md             ← paths: ["**/*.test.*"]
└── docs.md                ← paths: ["**/*.md"]
```

---

## 十一、Rule 设计最佳实践

| 实践 | 原因 |
|------|------|
| 每个 Rule 聚焦一个领域 | 单一职责，便于维护和理解 |
| `paths:` 模式尽量精确 | 避免过宽匹配导致无关场景加载 |
| Rule 内容保持精简（10-30 行） | 它是"约束"不是"教程"，太长等于没规则 |
| 用于"怎么写"而非"怎么做" | "做事步骤"放 Skill，"写作规范"放 Rule |
| 委派 Rule 配合 Agent 使用 | 复杂领域不要在 Rule 里详述，委派给专属 Agent |
| 避免与 CLAUDE.md 重复 | Rule 是 CLAUDE.md 的补充，不是复制 |

---

## 十二、Rule 的加载优先级与冲突处理

```
CLAUDE.md 的指令
    +
匹配的 Rule(s) 的指令     ← 可能多个 Rule 同时匹配
    +
当前 Agent/Skill 的指令
    =
Claude 最终遵循的完整指令集
```

**冲突场景**：如果 CLAUDE.md 说"用 tabs 缩进"，但某个 Rule 说"用 spaces 缩进"：

- 无明确优先级定义——Claude 会尝试遵循**更具体的**（Rule 通常比 CLAUDE.md 更具体）
- 最佳实践：**避免冲突**，CLAUDE.md 放通用原则，Rule 放特定领域细则，两者互补不矛盾

---

## 十三、完整示例：两个 Rule 的触发时机

```
用户："帮我改一下 presentation/vibe-coding/index.html 里的第 5 张幻灯片"

Claude 思考流程：
  1. 检测到路径 presentation/vibe-coding/index.html
  2. 匹配 .claude/rules/presentation.md (paths: ["presentation/**"])
  3. Rule 加载 → 看到委派规则
  4. Claude 不直接编辑，而是调用 Agent(presentation-vibe-coding)

─────────────────────────────────────────────────────────

用户："帮我写一下 docs/architecture.md"

Claude 思考流程：
  1. 检测到路径 docs/architecture.md
  2. 匹配 .claude/rules/markdown-docs.md (paths: ["**/*.md"])
  3. Rule 加载 → 看到文档规范
  4. Claude 写文档时自动遵守：
     - 一个文件一个主题
     - 用相对链接
     - 不跳级标题
     - 用表格做结构化对比
```

---

## 十四、Rule 在三层架构中的位置

Rule 不属于 Command → Agent → Skill 的执行链路，而是**横切关注点（Cross-cutting Concern）**：

```
┌─────────────────────────────────────────────────────────┐
│                   上下文注入层                            │
│  ┌──────────┐  ┌──────────┐  ┌──────────┐              │
│  │ CLAUDE.md│  │  Rules   │  │  Skills  │              │
│  │ (始终)   │  │ (路径)   │  │ (按需)   │              │
│  └──────────┘  └──────────┘  └──────────┘              │
├─────────────────────────────────────────────────────────┤
│                   执行链路                               │
│  Command ──→ Agent ──→ Skill                            │
├─────────────────────────────────────────────────────────┤
│                   生命周期层                              │
│  Hooks (PreToolUse, PostToolUse, Stop, ...)             │
└─────────────────────────────────────────────────────────┘
```

Rule 像 AOP（面向切面编程）中的切面——它不参与主流程，但在特定条件下自动注入约束，影响主流程的行为方式。
