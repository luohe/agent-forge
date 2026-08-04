# Claude Code Skills 完整指南

## 一、什么是 Skill

Skill（技能）= **可复用的打包知识/能力单元**。它不是代码库，不是程序，而是一组指令 + 参考资料，教会 Claude 如何完成某个特定领域的操作。

> Skill 是"教材"，不是"员工"。Agent 会读教材然后干活，但教材本身不会自己干活。

| | Skill | Agent | Command |
|---|-------|-------|---------|
| 本质 | 知识包（指令 + 参考） | 执行者（有围栏的 Claude） | 入口点（编排逻辑） |
| 有自己的上下文窗口？ | 否（注入到调用者上下文） | 是（独立窗口） | 否（在主对话中） |
| 主动执行？ | 否（被加载/调用） | 是（可 PROACTIVELY 触发） | 是（用户 `/` 触发） |
| 有工具限制？ | 有（`allowed-tools`） | 有（`allowedTools`） | 有（`allowed-tools`） |
| 有记忆？ | 否 | 有（`memory`） | 否 |

---

## 二、Skill 解决的问题

| 问题 | 无 Skill | 有 Skill |
|------|----------|----------|
| 重复解释 | 每次都要告诉 Claude "用 Open-Meteo 这个 API，坐标是..." | 一次定义，永久复用 |
| 知识散落 | 分布在聊天记录、CLAUDE.md、README 中 | 集中在 `SKILL.md` + 附属文件 |
| 上下文膨胀 | 大量参考资料挤占有限窗口 | 按需加载，不用时不占空间 |
| 不一致 | 每次执行方式微妙不同 | 标准化指令确保一致输出 |
| 权限扩散 | Claude 默认能用所有工具 | `allowed-tools` 限定可用工具范围 |

---

## 三、两种 Skill 模式

### 模式 A：Agent Skill（预加载模式）

```yaml
# Agent 定义中
skills:
  - weather-fetcher    ← 启动时注入到 Agent 上下文
```

- Skill 内容在 Agent **启动时**自动加载到其上下文
- Agent 不需要显式调用 Skill 工具——知识已经"在脑子里了"
- 适合：Agent 每次都需要的基础知识

### 模式 B：Invoked Skill（按需调用模式）

```javascript
// 在执行过程中显式调用
Skill(skill: "weather-svg-creator")
```

- Skill 内容在调用时才加载
- 需要通过 `Skill` 工具显式触发
- 适合：只在特定步骤需要的操作指令

### 两种模式对比

| | Agent Skill（预加载） | Invoked Skill（按需调用） |
|---|---|---|
| 加载时机 | Agent 启动时 | `Skill(...)` 调用时 |
| 定义位置 | Agent 的 `skills:` 字段 | Command/Agent body 中引用 |
| 上下文占用 | 始终占用 Agent 上下文 | 调用时临时注入 |
| 典型用途 | Agent 的基础知识 | 流程中的特定步骤 |
| 示例 | `weather-fetcher` → weather-agent | `weather-svg-creator` → weather-orchestrator |

---

## 四、文件位置与目录结构

```
.claude/skills/
├── weather-fetcher/                ← 最简结构（仅 SKILL.md）
│   └── SKILL.md
├── weather-svg-creator/            ← 带附属文件
│   ├── SKILL.md                   ← 主入口（必需）
│   ├── reference.md               ← 模板/规格参考
│   └── examples.md                ← 输入输出示例
├── time-skill/
│   └── SKILL.md
├── agent-browser/
│   └── SKILL.md
└── presentation/                   ← 嵌套子目录分组
    ├── presentation-structure/
    │   └── SKILL.md
    ├── presentation-styling/
    │   └── SKILL.md
    └── vibe-to-agentic-framework/
        └── SKILL.md
```

**发现规则**：

- 每个 Skill 是一个**目录**，目录内必须有 `SKILL.md` 作为入口
- 目录名 = Skill 默认标识符（除非 frontmatter 中用 `name:` 覆盖）
- 子目录用 `/` 分隔命名空间：`presentation/presentation-structure`
- 附属文件（reference.md、examples.md）通过 SKILL.md 中的相对链接引用

---

## 五、Frontmatter 字段总览

| 字段 | 类型 | 必填 | 作用 |
|------|------|:----:|------|
| **name** | `string` | 否 | Skill 标识符（默认用目录名） |
| **description** | `string` | 推荐 | 何时使用。支持自动发现（Claude 根据描述判断是否加载） |
| **user-invocable** | `boolean` | 否 | `true`（默认）= 出现在 `/` 菜单；`false` = 隐藏，仅内部使用 |
| **allowed-tools** | `string[]` | 否 | Skill 激活时允许使用的工具 |
| **disable-model-invocation** | `boolean` | 否 | `true` = 禁止自动触发，只能手动调用 |
| **argument-hint** | `string` | 否 | 自动补全提示，如 `[url]` |
| **model** | `string` | 否 | Skill 激活时使用的模型 |
| **context** | `string` | 否 | `fork` = 在独立子代理中运行 |
| **agent** | `string` | 否 | `context: fork` 时使用的子代理类型 |
| **hooks** | `object` | 否 | Skill 级别的生命周期钩子 |

---

## 六、Skill Body 结构（SKILL.md）

```markdown
---
(frontmatter)
---

# Skill Name            ← 标题
## 任务                  ← 一句话描述这个 Skill 做什么
## 指令                  ← 分步骤操作说明（核心）
## 规则/要求             ← 约束条件
## 预期输出              ← 输出格式规范
## 附加资源              ← 指向 reference.md / examples.md 的链接
```

---

## 七、附属文件系统

Skill 目录可以包含多个文件，实现渐进式上下文加载：

```
weather-svg-creator/
├── SKILL.md         ← 主指令（始终加载）
├── reference.md     ← 模板 + 设计规格（SKILL.md 引用时加载）
└── examples.md      ← 输入输出示例（SKILL.md 引用时加载）
```

| 方式 | 上下文占用 | 适合 |
|------|------------|------|
| 全写在 SKILL.md 里 | 一次性全部加载 | 小型 Skill（< 50 行） |
| 拆分 reference + examples | 按需引用加载 | 大型 Skill，含模板/示例 |

---

## 八、四种典型 Skill 模式

### 模式 1：API 调用型（原子操作）

```yaml
# weather-fetcher
allowed-tools: ["WebFetch(*)"]
user-invocable: false
```

- 职责单一：调用一个 API，返回数据
- 通过 `allowed-tools` 精确控制可用工具
- 隐藏于用户菜单（仅内部使用）
- 附属文件：无（指令足够短）

### 模式 2：生成型（模板 + 输出）

```yaml
# weather-svg-creator
```

- 接收数据 → 按模板生成文件
- 附属文件：`reference.md`（模板规格）+ `examples.md`（样例）
- 明确指定输出路径

### 模式 3：工具型（外部 CLI 封装）

```yaml
# agent-browser
allowed-tools: Bash(agent-browser:*)
```

- 封装外部 CLI 工具的使用方法
- SKILL.md 本身是一份完整使用手册（命令列表、模式、模板）
- `allowed-tools` 限制只能调用该 CLI

### 模式 4：知识型（纯参考，无操作）

```yaml
# presentation/vibe-to-agentic-framework
# presentation/presentation-structure
# presentation/presentation-styling
```

- 不执行任何操作，不调用任何工具
- 纯粹是领域知识注入（"教材"）
- 预加载到 Agent 中，让 Agent 理解领域上下文
- 多个知识型 Skill 组合 = Agent 的完整认知基础

---

## 九、Skill 与三层架构的关系

```
┌─────────────────────────────────────────────────────────────────────┐
│  Command: /weather-orchestrator                                     │
│  ┌───────────────────────────────────────────────────────────────┐  │
│  │  Agent: weather-agent                                         │  │
│  │  ┌─────────────────────────────────────────────────────────┐  │  │
│  │  │  Skill (预加载): weather-fetcher                        │  │  │
│  │  │  → 知识已在 Agent 脑中，Agent 直接执行 API 调用         │  │  │
│  │  └─────────────────────────────────────────────────────────┘  │  │
│  └───────────────────────────────────────────────────────────────┘  │
│  ┌─────────────────────────────────────────────────────────────────┐│
│  │  Skill (按需调用): weather-svg-creator                          ││
│  │  → Command 在 Agent 返回后显式调用，临时加载模板知识              ││
│  └─────────────────────────────────────────────────────────────────┘│
└─────────────────────────────────────────────────────────────────────┘
```

---

## 十、Skill vs CLAUDE.md vs Rules 的选择

| | CLAUDE.md | Rules | Skills |
|---|---|---|---|
| 加载时机 | 每次会话启动 | 触碰匹配路径时 | 被 Agent 预加载 / 被 Skill 工具调用 |
| 作用范围 | 全项目 | 特定路径/文件类型 | 特定操作/领域 |
| 内容类型 | 项目概览、架构、约定 | 路径级规则 | 完整操作指令 + 参考资料 |
| 长度建议 | < 200 行 | 精简聚焦 | 不限（拆分附属文件） |
| 是否可附带文件 | 否 | 否 | 是（reference.md、examples.md） |
| 适合 | "项目是什么" | "这类文件怎么写" | "这件事怎么做" |

**选择决策树**：

```
这个知识是...
├─ 每次会话都需要？ → CLAUDE.md
├─ 只在编辑特定文件时需要？ → Rules (paths:)
├─ 只在执行特定操作时需要？ → Skill
└─ Agent 每次启动都需要？ → Agent Skill (预加载)
```

---

## 十一、Skill 设计最佳实践

| 实践 | 原因 |
|------|------|
| 一个 Skill 做一件事 | 职责单一 = 可组合 |
| `user-invocable: false` 隐藏内部 Skill | 防止用户直接调用不该独立使用的技能 |
| 附属文件放模板/示例 | 减少 SKILL.md 主体长度，按需加载不浪费上下文 |
| `allowed-tools` 最小化 | Skill 只能用它需要的工具，防止越权 |
| 明确指定输出路径和格式 | 可预测的输出 = 可靠的流水线 |
| 知识型 Skill 不给工具 | 纯知识注入不需要执行能力，零工具 = 零风险 |
| 用 examples.md 给 few-shot | Claude 从示例学习比从抽象描述学习更可靠 |

---

## 十二、完整示例：weather-svg-creator 的渐进式加载

```
1. Command 调用 Skill("weather-svg-creator")
   │
   ▼
2. 加载 SKILL.md（14 行指令）
   "创建 SVG，使用 reference.md 中的模板"
   │
   ▼
3. Claude 读取 reference.md（按需）
   - SVG 模板 + 占位符说明
   - 设计规格（颜色、字号、尺寸）
   - 输出路径表
   │
   ▼
4. Claude 读取 examples.md（按需）
   - 摄氏度示例：输入 → SVG 输出 → Markdown 输出
   - 华氏度示例：输入 → SVG 输出 → Markdown 输出
   │
   ▼
5. Claude 替换模板占位符，写入文件
   → orchestration-workflow/weather.svg
   → orchestration-workflow/output.md
```
