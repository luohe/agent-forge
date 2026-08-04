# Claude Code Dynamic Workflows 完整指南

## 一、什么是 Dynamic Workflows

Dynamic Workflows = **可编程的多代理编排系统**。它允许你编写 JavaScript 脚本来控制多个 Agent 的并行执行、流水线串联、循环验证——把单个 Claude 的能力扩展为"代理军团"。

> Workflow 是"导演剧本"——你不再一个个指挥演员（Agent），而是写好剧本让系统自动调度 10-16 个演员并行表演。

| | Dynamic Workflow | Command | 直接调用 Agent |
|---|---|---|---|
| 编排复杂度 | 高（并行/流水线/循环/条件） | 中（顺序步骤） | 低（单次调用） |
| 并行能力 | 最多 16 个 Agent 同时运行 | 通常串行 | 单个 |
| 控制方式 | JavaScript 脚本 | Markdown 指令 | Agent 工具参数 |
| 适用规模 | 大任务（审查/重构/研究） | 中任务（多步流程） | 小任务（单一职责） |
| 交叉验证 | 内置对抗模式 | 需手动安排 | 无 |

---

## 二、Dynamic Workflows 解决的问题

| 问题 | 无 Workflow | 有 Workflow |
|------|-------------|-------------|
| 大任务耗时长 | 一个 Agent 串行处理 | 16 个 Agent 并行，时间 ÷ N |
| 单视角盲点 | 一个 Agent 审查可能遗漏 | 多维度 + 对抗验证 |
| 编排逻辑复杂 | Command 中硬编码步骤 | 脚本级控制流（if/while/map） |
| 结果不可靠 | 一次生成，无验证 | find → verify → synthesize |
| 发现不完整 | 搜到就停 | loop-until-dry，直到找不到新的 |

---

## 三、核心概念详解

### 3.1 Workflow 脚本结构

```javascript
// 必须以 meta 开头（纯字面量，不能有变量/计算）
export const meta = {
  name: 'review-changes',
  description: 'Review changed files across dimensions, verify each finding',
  phases: [
    { title: 'Review', detail: 'Multi-dimension review' },
    { title: 'Verify', detail: 'Adversarial verification' },
  ],
}

// 脚本主体（async 上下文，直接 await）
phase('Review')
const findings = await parallel(DIMENSIONS.map(d => () =>
  agent(d.prompt, { label: `review:${d.key}`, phase: 'Review' })
))

phase('Verify')
const verified = await parallel(findings.map(f => () =>
  agent(`Refute: ${f.title}`, { label: `verify:${f.file}`, phase: 'Verify' })
))

return { verified: verified.filter(Boolean) }
```

### 3.2 四个核心函数

| 函数 | 作用 | 行为 |
|------|------|------|
| **`agent(prompt, opts?)`** | 生成一个子代理执行任务 | 返回 string 或 schema 验证后的 object |
| **`parallel(thunks)`** | 并行执行多个任务，等全部完成 | **barrier**：等所有完成才返回 |
| **`pipeline(items, ...stages)`** | 流水线处理，每个 item 独立穿过所有 stage | **无 barrier**：A 完成 stage1 就进 stage2，不等 B |
| **`phase(title)`** | 标记进度阶段 | 显示在 `/workflows` 进度面板 |

### 3.3 pipeline vs parallel：关键区别

```
parallel（有 barrier）：
  Item A: ──stage1──stage2──┐
  Item B: ──stage1─────────stage2──┐
  Item C: ──stage1──stage2────────┐│
                                  ├─→ 全部完成后才返回
  耗时 = 最慢那个 item 的总时间

pipeline（无 barrier）：
  Item A: ──stage1──stage2──stage3──→ (完成)
  Item B: ──stage1──────stage2──stage3──→ (完成)
  Item C: ──stage1──stage2────stage3──→ (完成)
  每个 item 独立流动，不等其他 item
  耗时 = 最慢单个 item 的链路时间
```

**默认用 pipeline**。只有当 stage N 需要 ALL stage N-1 结果时（去重、总数判断），才用 parallel 做 barrier。

### 3.4 agent() 函数详解

```javascript
const result = await agent(prompt, {
  label: 'review:bugs',        // 进度面板显示名
  phase: 'Review',             // 归属阶段
  schema: FINDINGS_SCHEMA,     // JSON Schema 强制结构化输出
  model: 'sonnet',             // 模型覆盖
  effort: 'high',              // 推理努力覆盖
  isolation: 'worktree',       // 在 git worktree 中运行（文件隔离）
  agentType: 'code-reviewer',  // 使用自定义代理类型
})
```

| 参数 | 作用 | 默认 |
|------|------|------|
| `prompt` | 代理的任务指令 | 必填 |
| `label` | 进度面板标签 | 自动生成 |
| `phase` | 归属的进度阶段 | 当前 phase() |
| `schema` | 强制结构化输出 | 无（返回文本） |
| `model` | 模型覆盖 | 继承会话模型 |
| `effort` | 推理努力 | 继承会话 effort |
| `isolation` | `'worktree'` = 文件隔离 | 无（共享文件系统） |
| `agentType` | 自定义代理类型 | 默认 workflow 代理 |

### 3.5 schema 选项（结构化输出）

```javascript
const BUGS_SCHEMA = {
  type: 'object',
  properties: {
    bugs: {
      type: 'array',
      items: {
        type: 'object',
        properties: {
          file: { type: 'string' },
          line: { type: 'number' },
          severity: { type: 'string', enum: ['high', 'medium', 'low'] },
          description: { type: 'string' },
        },
        required: ['file', 'line', 'severity', 'description']
      }
    }
  },
  required: ['bugs']
}

const result = await agent('Find bugs in src/', { schema: BUGS_SCHEMA })
// result.bugs 是验证通过的数组，无需 JSON.parse
```

有 schema 时，代理被强制调用 StructuredOutput 工具返回符合 schema 的 JSON。不符合时自动重试。

---

## 四、触发方式

| 方式 | 使用场景 | 命令 |
|------|----------|------|
| **Workflow 工具** | Claude 主循环中直接调用 | Claude 自动使用 Workflow 工具 |
| **`/workflows`** | 查看运行中的 workflow 进度 | 在对话中输入 |
| **`.claude/workflows/`** | 保存可复用的命名 workflow | 文件系统 |
| **用户请求** | 明确要求多代理编排时 | "use a workflow"、"fan out agents" |

---

## 五、运行限制

| 限制 | 值 | 说明 |
|------|-----|------|
| 并发 Agent 数 | min(16, cpu_cores - 2) | 超出排队等待 |
| 单次 parallel/pipeline | 最多 4096 items | 超出报错 |
| 总 Agent 生命周期上限 | 1000 | 防失控 |
| 单次 write_files | 最多 256 个 | 分批调用 |

---

## 六、常见编排模式

### 模式 1：多维度并行审查 + 对抗验证

```javascript
export const meta = {
  name: 'multi-dimension-review',
  description: 'Review code from multiple angles, then verify findings',
  phases: [{ title: 'Review' }, { title: 'Verify' }],
}

const DIMENSIONS = [
  { key: 'bugs', prompt: 'Find correctness bugs in the diff' },
  { key: 'perf', prompt: 'Find performance issues in the diff' },
  { key: 'security', prompt: 'Find security vulnerabilities' },
]

// Stage 1: 并行多维度审查
phase('Review')
const reviews = await parallel(DIMENSIONS.map(d => () =>
  agent(d.prompt, { label: `review:${d.key}`, schema: FINDINGS_SCHEMA })
))

// Stage 2: 对抗验证每个发现
phase('Verify')
const allFindings = reviews.filter(Boolean).flatMap(r => r.findings)
const verified = await parallel(allFindings.map(f => () =>
  agent(`Try to REFUTE this finding: "${f.description}" in ${f.file}:${f.line}. Default to refuted=true if uncertain.`,
    { label: `verify:${f.file}`, schema: VERDICT_SCHEMA })
))

return { confirmed: allFindings.filter((f, i) => verified[i] && !verified[i].refuted) }
```

### 模式 2：pipeline 流水线（每个 item 独立走完全流程）

```javascript
export const meta = {
  name: 'migrate-files',
  description: 'Migrate each file through transform and verify stages',
  phases: [{ title: 'Transform' }, { title: 'Verify' }],
}

const files = ['a.ts', 'b.ts', 'c.ts', 'd.ts']

const results = await pipeline(
  files,
  // Stage 1: 转换
  (file) => agent(`Migrate ${file} from API v1 to v2`, {
    label: `transform:${file}`, phase: 'Transform', isolation: 'worktree'
  }),
  // Stage 2: 验证（每个文件转换完立即验证，不等其他）
  (transformResult, file) => agent(`Verify migration of ${file} is correct`, {
    label: `verify:${file}`, phase: 'Verify'
  })
)
```

### 模式 3：Loop-until-dry（循环直到找不到新内容）

```javascript
export const meta = {
  name: 'exhaustive-bug-hunt',
  description: 'Keep finding bugs until no new ones appear',
  phases: [{ title: 'Hunt' }],
}

const seen = new Set()
let dryRounds = 0

while (dryRounds < 2) {
  const result = await agent('Find bugs in src/ that you have not found before', {
    phase: 'Hunt', schema: BUGS_SCHEMA
  })

  const fresh = result.bugs.filter(b => !seen.has(`${b.file}:${b.line}`))

  if (!fresh.length) {
    dryRounds++
    log(`Dry round ${dryRounds}/2`)
    continue
  }

  dryRounds = 0
  fresh.forEach(b => seen.add(`${b.file}:${b.line}`))
  log(`Found ${fresh.length} new bugs (total: ${seen.size})`)
}

return { totalBugs: seen.size }
```

### 模式 4：Judge Panel（多视角独立方案 + 评分）

```javascript
export const meta = {
  name: 'design-panel',
  description: 'Generate multiple designs, judge, synthesize best',
  phases: [{ title: 'Design' }, { title: 'Judge' }, { title: 'Synthesize' }],
}

// 3 个独立设计方案
phase('Design')
const designs = await parallel([
  () => agent('Design auth system prioritizing MVP speed', { label: 'mvp-first' }),
  () => agent('Design auth system prioritizing security', { label: 'security-first' }),
  () => agent('Design auth system prioritizing user experience', { label: 'ux-first' }),
])

// 评分
phase('Judge')
const scores = await parallel(designs.filter(Boolean).map((d, i) => () =>
  agent(`Score this design 1-10 on: security, simplicity, UX. Design: ${d}`,
    { label: `judge:${i}`, schema: SCORE_SCHEMA })
))

// 综合最佳
phase('Synthesize')
const winner = scores.reduce((best, s, i) => s.total > best.score ? { idx: i, score: s.total } : best, { idx: 0, score: 0 })
const final = await agent(`Take the winning design (#${winner.idx + 1}) and incorporate the best ideas from the others. Designs: ${JSON.stringify(designs)}`)

return { finalDesign: final }
```

### 模式 5：Budget-aware（根据 token 预算动态调整）

```javascript
export const meta = {
  name: 'budget-scaled-review',
  description: 'Review depth scales to available budget',
  phases: [{ title: 'Review' }],
}

const bugs = []
while (budget.total && budget.remaining() > 50_000) {
  const result = await agent('Find more bugs in src/', { schema: BUGS_SCHEMA })
  bugs.push(...result.bugs)
  log(`${bugs.length} found, ${Math.round(budget.remaining()/1000)}k remaining`)
}

return { bugs }
```

---

## 七、meta 对象规范

```javascript
export const meta = {
  name: 'my-workflow',           // 必填：标识符
  description: 'What it does',   // 必填：一行描述
  whenToUse: 'Use when...',      // 可选：何时使用
  phases: [                      // 可选：阶段列表
    { title: 'Find', detail: 'Search for issues' },
    { title: 'Verify', detail: 'Adversarial check' },
  ],
}
```

**限制**：meta 必须是纯字面量——不能有变量、函数调用、模板字符串、展开运算符。

---

## 八、辅助函数

| 函数 | 作用 | 示例 |
|------|------|------|
| `log(msg)` | 向用户显示进度消息 | `log('Found 5 bugs')` |
| `phase(title)` | 切换进度阶段 | `phase('Verify')` |
| `args` | 访问外部传入的参数 | `args.targetFiles` |
| `budget.total` | token 目标（null=无限制） | `if (budget.total) ...` |
| `budget.spent()` | 已消耗 token | `budget.spent()` |
| `budget.remaining()` | 剩余 token | `budget.remaining() > 50_000` |
| `workflow(name, args)` | 调用子 workflow | `await workflow('sub-task', {})` |

---

## 九、保存与复用

### 命名 Workflow（可复用）

保存到 `.claude/workflows/` 目录：

```
.claude/workflows/
├── review-pr.js          ← claude 可通过名称调用
├── migrate-api.js
└── exhaustive-audit.js
```

调用方式：
```javascript
// 在另一个 workflow 中
await workflow('review-pr', { targetBranch: 'main' })
```

### 临时 Workflow（一次性）

不保存文件，直接通过 Workflow 工具的 `script` 参数内联执行。

---

## 十、与其他模块的关系

```
┌─────────────────────────────────────────────────────────────┐
│  Dynamic Workflows（编排层）                                  │
│                                                             │
│  ┌─ agent('review bugs', {agentType: 'code-reviewer'}) ──┐ │
│  │         ↓                                              │ │
│  │  Agent: code-reviewer                                  │ │
│  │  skills: [security-patterns]   ← Skill 提供知识        │ │
│  │  memory: project               ← Agent Memory 积累经验 │ │
│  │  allowedTools: [Read, Grep]    ← Settings 控制权限     │ │
│  └────────────────────────────────────────────────────────┘ │
│                                                             │
│  Hooks: SubagentStart/SubagentStop 监控每个 agent           │
│  MCP: agent 内可用 MCP 工具                                  │
│  LSP: agent 内可用语义分析                                   │
│  Budget: budget.remaining() 控制执行深度                     │
└─────────────────────────────────────────────────────────────┘
```

---

## 十一、Workflow vs 其他编排方式

| | Dynamic Workflow | Command | 手动多次 Agent 调用 |
|---|---|---|---|
| 并行执行 | ✓（parallel/pipeline） | ✗（串行） | ✗（逐个调用） |
| 编程控制流 | ✓（if/while/map） | ✗（顺序 Markdown） | ✗ |
| 结构化输出 | ✓（schema 验证） | ✗ | ✗ |
| 进度可视化 | ✓（`/workflows`） | ✗ | ✗ |
| 可保存复用 | ✓（`.claude/workflows/`） | ✓（`.claude/commands/`） | ✗ |
| 预算控制 | ✓（budget API） | ✗ | ✗ |
| 代理数量 | 最多 1000 | 通常 1-3 | 1 |
| 适用规模 | 大 | 中 | 小 |

---

## 十二、质量保证模式

| 模式 | 原理 | 适合 |
|------|------|------|
| **对抗验证** | N 个 skeptic 独立尝试反驳每个发现 | 排除假阳性 |
| **多视角验证** | 每个 verifier 用不同 lens（安全/性能/正确性） | 覆盖多种失败方式 |
| **Judge Panel** | 多人独立方案 → 评分 → 综合 | 设计决策 |
| **Loop-until-dry** | 连续 K 轮无新发现才停 | 未知规模的发现任务 |
| **Multi-modal sweep** | 多种搜索方式并行（按文件/按内容/按时间） | 确保不遗漏 |
| **Completeness critic** | 最后一个 agent 问"还缺什么？" | 补漏 |

---

## 十三、Workflow 设计最佳实践

| 实践 | 原因 |
|------|------|
| 默认用 `pipeline`，不默认 `parallel` | pipeline 无 barrier，wall-clock 更短 |
| 只在需要跨 item 上下文时用 `parallel` barrier | 去重、总数判断才需要等全部完成 |
| `schema` 做结构化输出 | 省去解析、自动重试、类型安全 |
| `isolation: 'worktree'` 用于并行文件修改 | 防止多 agent 写同一文件冲突 |
| `log()` 报告进度 | 长时间运行时用户不焦虑 |
| `budget.remaining()` 做动态深度 | 有预算就多做，没预算就停 |
| agent 的 prompt 说"返回数据，不要解释" | agent 的输出是 return value，不是给人看的 |
| `.filter(Boolean)` 过滤失败的 agent | agent 失败返回 null，不要让 null 污染后续 |
| 覆盖失败场景（错误 + 成功 + 空结果） | Monitor 只 grep 成功标记会漏掉 crash |

---

## 十四、限制与注意事项

| 限制 | 说明 |
|------|------|
| 脚本是 **JavaScript，不是 TypeScript** | 不能用类型注解、interface、generic |
| 无 `Date.now()` / `Math.random()` / `new Date()` | 会破坏 resume 缓存——用 `args` 传时间戳 |
| 无文件系统 / Node.js API | 不能 `fs.readFileSync`，通过 agent 读文件 |
| 无网络 | 不能 `fetch`，通过 agent + MCP 工具访问外部 |
| meta 必须是纯字面量 | 不能 `meta.name = fn()`，不能展开运算符 |
| 单层嵌套 | `workflow()` 调用子 workflow，子 workflow 不能再嵌套 |
